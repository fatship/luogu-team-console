"""兴趣组（虚拟班级）服务。

兴趣组是从多个洛谷团队里挑选出的学生集合。本模块负责：
- 维护兴趣组成员（跨团队的学生档案）
- 汇总兴趣组内学生的整体学习状态（做题数、活跃度、难度分布、算法标签、每日趋势、预警）
所有统计都基于学生档案 (Student) 与提交记录 (Submission)，与真实团队解耦。
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    InterestGroup,
    InterestGroupMember,
    Member,
    Student,
    Submission,
    Team,
)
from .clock import china_month_start_utc, to_china
from .profile import build_profile, difficulty_band
from .status import LABELS as STATUS_LABELS, evaluate_practice_status


async def get_group_students(
    session: AsyncSession, group_id: int
) -> list[tuple[Student, Member, Team]]:
    """返回兴趣组内 (学生档案, 成员, 团队) 三元组列表。"""
    rows = await session.execute(
        select(Student, Member, Team)
        .join(InterestGroupMember, InterestGroupMember.student_id == Student.id)
        .join(Member, Student.member_id == Member.id)
        .join(Team, Student.team_id == Team.id)
        .where(
            InterestGroupMember.group_id == group_id,
            Student.left_team.is_(False), Student.graduated.is_(False),
        )
        .order_by(Team.luogu_team_id, Student.class_name, Student.name)
    )
    return [(r[0], r[1], r[2]) for r in rows.all()]


async def get_group_member_ids(session: AsyncSession, group_id: int) -> list[int]:
    rows = await session.execute(
        select(InterestGroupMember.student_id).where(
            InterestGroupMember.group_id == group_id
        )
    )
    student_ids = [r[0] for r in rows.all()]
    if not student_ids:
        return []
    member_rows = await session.execute(
        select(Student.id, Student.member_id).where(
            Student.id.in_(student_ids),
            Student.left_team.is_(False), Student.graduated.is_(False),
        )
    )
    return [r[1] for r in member_rows.all()]


async def replace_group_members(
    session: AsyncSession, group_id: int, student_ids: list[int]
) -> int:
    """用给定的学生档案 id 列表替换兴趣组成员，返回最终成员数。"""
    # 只保留确实存在的学生档案
    valid: list[int] = []
    if student_ids:
        rows = await session.execute(
            select(Student.id).where(Student.id.in_(student_ids))
        )
        valid = [r[0] for r in rows.all()]
    # 去重保序
    seen = set()
    valid = [s for s in valid if not (s in seen or seen.add(s))]  # type: ignore

    existing = (
        await session.scalars(
            select(InterestGroupMember).where(
                InterestGroupMember.group_id == group_id
            )
        )
    ).all()
    existing_ids = {m.student_id for m in existing}
    # 删除不再包含的
    for m in existing:
        if m.student_id not in valid:
            await session.delete(m)
    # 添加新增的
    for sid in valid:
        if sid not in existing_ids:
            session.add(InterestGroupMember(group_id=group_id, student_id=sid))
    await session.flush()
    return len(valid)


async def group_summary(session: AsyncSession, group_id: int, low_days: int = 14) -> dict:
    """兴趣组整体学习状态汇总。"""
    triples = await get_group_students(session, group_id)
    if not triples:
        return {
            "member_count": 0,
            "team_count": 0,
            "total_solved": 0,
            "active_count": 0,
            "idle_count": 0,
            "total_submissions": 0,
            "team_distribution": [],
            "members": [],
            "difficulty": {},
            "tag_summary": {},
            "daily": [],
            "low_active": [],
            "status_distribution": {},
        }

    member_ids = [m.id for _, m, _ in triples]
    now = datetime.utcnow()

    # 每成员已完成题数（去重、AC 或满分）、最后提交时间
    solved_map: dict[int, int] = {}
    month_solved_map: dict[int, int] = {}
    last_map: dict[int, datetime] = {}
    last_problem_map: dict[int, datetime] = {}
    month_start = china_month_start_utc()  # 北京时间自然月，再换算回 UTC 与库内时间比较
    if member_ids:
        sc = await session.execute(
            select(Submission.member_id, func.count(func.distinct(Submission.pid)))
            .where(
                Submission.member_id.in_(member_ids),
                (Submission.score >= 100) | (Submission.status == 12),
                Submission.pid != "",
            )
            .group_by(Submission.member_id)
        )
        solved_map = {r[0]: int(r[1]) for r in sc.all()}

        # 本月（自然月）已完成题数，口径同上
        ms = await session.execute(
            select(Submission.member_id, func.count(func.distinct(Submission.pid)))
            .where(
                Submission.member_id.in_(member_ids),
                Submission.submit_time >= month_start,
                (Submission.score >= 100) | (Submission.status == 12),
                Submission.pid != "",
            )
            .group_by(Submission.member_id)
        )
        month_solved_map = {r[0]: int(r[1]) for r in ms.all()}

        ls = await session.execute(
            select(Submission.member_id, func.max(Submission.submit_time))
            .where(Submission.member_id.in_(member_ids))
            .group_by(Submission.member_id)
        )
        for r in ls.all():
            last = r[1]
            if last:
                last_map[r[0]] = last.replace(tzinfo=None) if last.tzinfo else last

        # 洛谷官方题库最近一次提交：题号不以 U（用户题）/ T（比赛题）开头，
        # 且记录不带所属比赛（洛谷提交记录里的 contest 字段，入库标记为 is_contest）
        lp = await session.execute(
            select(Submission.member_id, func.max(Submission.submit_time))
            .where(
                Submission.member_id.in_(member_ids),
                Submission.pid != "",
                ~Submission.pid.startswith("U"),
                ~Submission.pid.startswith("T"),
                Submission.is_contest.is_(False),
                Submission.contest_id.is_(None),
            )
            .group_by(Submission.member_id)
        )
        for r in lp.all():
            last = r[1]
            if last:
                last_problem_map[r[0]] = last.replace(tzinfo=None) if last.tzinfo else last

    # 成员明细 + 练习状态（只看题库提交，不被比赛 / 私有题库提交干扰）
    members_out = []
    team_counter: Counter = Counter()
    low_active = []
    status_counter: Counter = Counter()
    active_count = 0
    for stu, mem, team in triples:
        last = last_map.get(mem.id)
        idle_days = None
        if last:
            idle_days = (now - last).days
        ps = evaluate_practice_status(last_problem_map.get(mem.id), now)
        status_counter[ps["label"]] += 1
        if ps["status"] == "active":
            active_count += 1
        solved = solved_map.get(mem.id, 0)
        name = stu.name or stu.luogu_name
        team_counter[(team.luogu_team_id, team.name)] += 1
        item = {
            "student_id": stu.id,
            "luogu_uid": stu.luogu_uid,
            "luogu_name": stu.luogu_name,
            "name": name,
            "grade": stu.grade,
            "class_name": stu.class_name,
            "team_id": team.id,
            "luogu_team_id": team.luogu_team_id,
            "team_name": team.name,
            "solved_count": solved,
            "month_solved_count": month_solved_map.get(mem.id, 0),
            "last_submit_at": last.isoformat() if last else None,
            "last_problem_submit_at": (
                last_problem_map[mem.id].isoformat()
                if mem.id in last_problem_map else None
            ),
            "idle_days": idle_days,
            # 兼容旧字段：基于全部提交，界面已改用练习状态
            "active": idle_days is not None and idle_days <= low_days,
            "practice_status": ps["status"],
            "practice_status_label": ps["label"],
            "problem_idle_days": ps["idle_days"],
            "reason_group": ps["reason_group"],
        }
        members_out.append(item)
        # 需关注：消极练习 / 无自主练习（按题库提交判定）
        if ps["status"] in ("passive", "none"):
            low_active.append({**item, "reason": ps["reason"]})

    low_active.sort(
        key=lambda x: (
            -(x["problem_idle_days"] if x["problem_idle_days"] is not None else 9999),
            x["name"],
        )
    )
    status_distribution = {
        label: status_counter.get(label, 0) for label in STATUS_LABELS.values()
    }

    # 难度分布 + 算法标签（复用画像逻辑，但按组成员聚合）
    difficulty: Counter = Counter()
    tag_summary: Counter = Counter()
    for mem in [m for _, m, _ in triples]:
        prof = await build_profile(session, mem)  # 不传 client，不触发网络补全
        difficulty.update(prof.get("difficulty", {}))
        tag_summary.update(prof.get("tags", {}))

    # 每日提交趋势（近90天）
    cutoff = now - timedelta(days=90)
    daily_rows = await session.execute(
        select(Submission.submit_time)
        .where(
            Submission.member_id.in_(member_ids),
            Submission.submit_time >= cutoff,
        )
    )
    daily_cnt: dict[str, int] = {}
    for r in daily_rows.all():
        d = to_china(r[0]) or r[0]  # 按北京时间归属自然日
        key = d.strftime("%Y-%m-%d")
        daily_cnt[key] = daily_cnt.get(key, 0) + 1
    daily = [{"date": k, "count": v} for k, v in sorted(daily_cnt.items())]

    total_sub = await session.scalar(
        select(func.count()).where(Submission.member_id.in_(member_ids))
    )

    team_distribution = [
        {"luogu_team_id": tid, "team_name": tname, "count": cnt}
        for (tid, tname), cnt in sorted(team_counter.items())
    ]

    return {
        "member_count": len(members_out),
        "team_count": len(team_counter),
        "total_solved": sum(solved_map.values()),
        "active_count": active_count,
        "idle_count": len(low_active),
        "status_distribution": status_distribution,
        "total_submissions": int(total_sub or 0),
        "team_distribution": team_distribution,
        "members": members_out,
        "difficulty": dict(difficulty),
        "tag_summary": dict(tag_summary.most_common()),
        "daily": daily,
        "low_active": low_active,
    }
