"""兴趣组（虚拟班级）服务。

兴趣组是从多个洛谷团队里挑选出的学生集合。本模块负责：
- 维护兴趣组成员（跨团队的学生档案）
- 汇总兴趣组内学生的整体学习状态（做题数、活跃度、难度分布、算法标签、每日趋势、预警）
所有统计都基于学生档案 (Student) 与提交记录 (Submission)，与真实团队解耦。

同一个洛谷账号（luogu_uid）在两个团队会各有一条学生档案 / 成员行，
兴趣组按 uid 归并为"一个人"：列表只出现一次，统计聚合该 uid 的全部
成员行，并用 pid / record_id 去重，避免同一份提交被重复计数。
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    InterestGroup,
    InterestGroupMember,
    LuoguContestAward,
    Member,
    Student,
    Submission,
    Team,
)
from .clock import china_month_start_utc, to_china
from .content_score import team_content_scores
from .profile import build_profile, difficulty_band
from .status import LABELS as STATUS_LABELS, evaluate_practice_status


def _student_rank(student: Student) -> tuple:
    """代表档案优先级：手动修正过 > 年级/班级已确认 > 有姓名 > id 小。"""
    return (
        bool(student.manual_edited),
        student.grade != Student.UNKNOWN_GRADE,
        student.class_name != Student.UNKNOWN_CLASS,
        bool(student.name),
        -student.id,
    )


def _best_student(students: list[Student]) -> Student:
    return max(students, key=_student_rank)


async def _active_uid_members(
    session: AsyncSession, uids: list[int]
) -> dict[int, list[tuple[Member, Team]]]:
    """取这些 uid 在所有团队的活动成员行（同一账号 = 同一个人）。"""
    if not uids:
        return {}
    rows = await session.execute(
        select(Member, Team)
        .join(Team, Member.team_id == Team.id)
        .where(
            Member.luogu_uid.in_(uids),
            Member.left_team.is_(False),
            Member.graduated.is_(False),
        )
    )
    out: dict[int, list[tuple[Member, Team]]] = defaultdict(list)
    for mem, team in rows.all():
        out[mem.luogu_uid].append((mem, team))
    return out


async def _all_students_for_uids(
    session: AsyncSession, uids: list[int]
) -> dict[int, list[Student]]:
    """同一洛谷 uid 在所有团队的学生档案（未退队/未毕业）。

    兴趣组只挂了其中一个档案，但提交、内容评分、官方比赛记录可能落在
    另一个团队的同名档案上。统计与同步必须按 uid 汇总全部档案。
    """
    if not uids:
        return {}
    rows = (
        await session.scalars(
            select(Student).where(
                Student.luogu_uid.in_(uids),
                Student.left_team.is_(False),
                Student.graduated.is_(False),
            )
        )
    ).all()
    out: dict[int, list[Student]] = defaultdict(list)
    for s in rows:
        out[s.luogu_uid].append(s)
    return out


async def get_group_students(session: AsyncSession, group_id: int) -> list[dict]:
    """兴趣组成员：按洛谷 uid 归并，每个 uid 一条。

    返回项含代表档案 student/member/team、组内挂载的 student_ids
    （供编辑成员使用）、以及 all_student_ids/students（同一 uid 在
    所有团队的学生档案，供统计与同步使用）、活动 member_ids 与 teams。
    """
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
    by_uid: dict[int, list[tuple[Student, Member, Team]]] = defaultdict(list)
    for stu, mem, team in rows.all():
        by_uid[stu.luogu_uid].append((stu, mem, team))
    if not by_uid:
        return []

    uid_members = await _active_uid_members(session, list(by_uid))
    all_students = await _all_students_for_uids(session, list(by_uid))
    result: list[dict] = []
    for uid, entries in by_uid.items():
        rep = _best_student([s for s, _, _ in entries])
        rep_member = next(m for s, m, _ in entries if s.id == rep.id)
        rep_team = next(t for s, _, t in entries if s.id == rep.id)
        active = uid_members.get(uid) or [(rep_member, rep_team)]
        students = all_students.get(uid) or [s for s, _, _ in entries]
        result.append({
            "uid": uid,
            "student": rep,
            "member": rep_member,
            "team": rep_team,
            "member_ids": sorted({m.id for m, _ in active}),
            # 组内实际挂载的档案（编辑成员用），保持不变，避免保存时改代表档案
            "student_ids": [s.id for s, _, _ in entries],
            # 同一 uid 在所有团队的全部档案（统计/同步用）
            "all_student_ids": sorted({s.id for s in students}),
            "students": students,
            "teams": [(m, t) for m, t in active],
        })
    return result


async def get_group_member_ids(session: AsyncSession, group_id: int) -> list[int]:
    """组内所有学生的成员行 id（按 uid 归并后展开全部团队），兼容旧调用。"""
    people = await get_group_students(session, group_id)
    ids: set[int] = set()
    for p in people:
        ids.update(p["member_ids"])
    return sorted(ids)


async def replace_group_members(
    session: AsyncSession, group_id: int, student_ids: list[int]
) -> int:
    """用给定的学生档案 id 列表替换兴趣组成员，返回最终人数（按 uid 去重）。

    同一洛谷账号如果在多个团队各有档案，只保留一个，避免重复列人。
    """
    valid: list[Student] = []
    if student_ids:
        students = (
            await session.scalars(select(Student).where(Student.id.in_(student_ids)))
        ).all()
        by_uid: dict[int, Student] = {}
        for s in students:
            cur = by_uid.get(s.luogu_uid)
            if cur is None or _student_rank(s) > _student_rank(cur):
                by_uid[s.luogu_uid] = s
        valid = sorted(by_uid.values(), key=lambda s: s.id)

    existing = (
        await session.scalars(
            select(InterestGroupMember).where(
                InterestGroupMember.group_id == group_id
            )
        )
    ).all()
    keep_ids = {s.id for s in valid}
    for m in existing:
        if m.student_id not in keep_ids:
            await session.delete(m)
    existing_ids = {m.student_id for m in existing}
    for s in valid:
        if s.id not in existing_ids:
            session.add(
                InterestGroupMember(
                    group_id=group_id,
                    student_id=s.id,
                    luogu_uid=int(s.luogu_uid or 0),
                )
            )
    await session.flush()
    return len(valid)


async def group_summary(session: AsyncSession, group_id: int, low_days: int = 14) -> dict:
    """兴趣组整体学习状态汇总（同一洛谷账号只算一个人）。"""
    people = await get_group_students(session, group_id)
    if not people:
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

    all_member_ids = sorted({mid for p in people for mid in p["member_ids"]})
    now = datetime.utcnow()
    month_start = china_month_start_utc()

    # 内容评分（证书 / 组内比赛 / 洛谷公开赛统一折算）
    # 同一 uid 的多个档案都参与计算，取分数最高的档案作为该人的汇总。
    all_students = [s for p in people for s in (p.get("students") or [p["student"]])]
    score_rows = await team_content_scores(session, all_students)
    score_by_uid: dict[int, dict] = {}
    for r in score_rows:
        cur = score_by_uid.get(r["uid"])
        if cur is None or r["total"] > cur["total"]:
            score_by_uid[r["uid"]] = r

    # uid -> 该人全部提交（跨团队），下面按 pid / record_id 去重
    subs_by_uid: dict[int, list] = defaultdict(list)
    if all_member_ids:
        mid_to_uid = {p["uid"]: p for p in people}
        member_uid: dict[int, int] = {}
        for p in people:
            for mid in p["member_ids"]:
                member_uid[mid] = p["uid"]
        sub_rows = (
            await session.scalars(
                select(Submission).where(Submission.member_id.in_(all_member_ids))
            )
        ).all()
        for s in sub_rows:
            uid = member_uid.get(s.member_id)
            if uid is not None:
                subs_by_uid[uid].append(s)

    # 官方累计通过题数：优先使用洛谷用户主页 passedProblemCount。
    # 同一 uid 可能有多个团队的 member 行，取其中最大的官方值。
    # 本地提交去重只覆盖系统抓到的提交，作为官方值为 0 时的兜底。
    official_solved_map: dict[int, int] = {}
    for p in people:
        vals = [
            int(m.passed_problem_count or 0)
            for m, _ in p["teams"]
            if getattr(m, "passed_problem_count", 0)
        ]
        official_solved_map[p["uid"]] = max(vals) if vals else 0

    solved_map: dict[int, int] = {}
    month_solved_map: dict[int, int] = {}
    last_map: dict[int, datetime] = {}
    last_problem_map: dict[int, datetime] = {}
    for uid, subs in subs_by_uid.items():
        solved_pids = {
            s.pid for s in subs
            if s.pid and ((s.score >= 100) or (s.status == 12))
        }
        solved_map[uid] = len(solved_pids)
        month_solved_map[uid] = len({
            s.pid for s in subs
            if s.pid and s.submit_time >= month_start
            and ((s.score >= 100) or (s.status == 12))
        })
        for s in subs:
            t = s.submit_time.replace(tzinfo=None) if s.submit_time and s.submit_time.tzinfo else s.submit_time
            if t is None:
                continue
            if uid not in last_map or t > last_map[uid]:
                last_map[uid] = t
            if (
                s.pid and not s.pid.startswith("U") and not s.pid.startswith("T")
                and s.is_contest is False and s.contest_id is None
                and (uid not in last_problem_map or t > last_problem_map[uid])
            ):
                last_problem_map[uid] = t

    # 成员明细 + 练习状态（只看题库提交）
    members_out = []
    team_counter: Counter = Counter()
    low_active = []
    status_counter: Counter = Counter()
    active_count = 0
    for p in people:
        uid = p["uid"]
        stu, mem = p["student"], p["member"]
        team_names = [t.name for _, t in p["teams"]]
        team_ids = [t.id for _, t in p["teams"]]
        luogu_team_ids = [t.luogu_team_id for _, t in p["teams"]]
        for _, t in p["teams"]:
            team_counter[(t.luogu_team_id, t.name)] += 1

        last = last_map.get(uid)
        idle_days = (now - last).days if last else None
        ps = evaluate_practice_status(last_problem_map.get(uid), now)
        status_counter[ps["label"]] += 1
        if ps["status"] == "active":
            active_count += 1
        name = stu.name or stu.luogu_name
        item = {
            "student_id": stu.id,
            "student_ids": p["student_ids"],
            "luogu_uid": uid,
            "luogu_name": stu.luogu_name,
            "name": name,
            "grade": stu.grade,
            "class_name": stu.class_name,
            "team_id": mem.team_id,
            "luogu_team_id": p["team"].luogu_team_id,
            "team_name": "、".join(team_names),
            "team_names": team_names,
            "team_ids": team_ids,
            "luogu_team_ids": luogu_team_ids,
            "solved_count": official_solved_map.get(uid, 0) or solved_map.get(uid, 0),
            # 官方通过的累计数（可能来自其他团队的 member 行），供前端标注口径。
            "official_solved_count": official_solved_map.get(uid, 0),
            "month_solved_count": month_solved_map.get(uid, 0),
            "content_score": score_by_uid.get(uid, {}).get("total", 0),
            "last_submit_at": last.isoformat() if last else None,
            "last_problem_submit_at": (
                last_problem_map[uid].isoformat() if uid in last_problem_map else None
            ),
            "idle_days": idle_days,
            "active": idle_days is not None and idle_days <= low_days,
            "practice_status": ps["status"],
            "practice_status_label": ps["label"],
            "problem_idle_days": ps["idle_days"],
            "reason_group": ps["reason_group"],
        }
        members_out.append(item)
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

    # 难度分布 + 算法标签：同一 uid 的多个成员行合并，build_profile 内部按 pid 去重
    difficulty: Counter = Counter()
    tag_summary: Counter = Counter()
    for p in people:
        prof = await build_profile(
            session, p["member"], member_ids=p["member_ids"]
        )
        difficulty.update(prof.get("difficulty", {}))
        tag_summary.update(prof.get("tags", {}))

    # 每日提交趋势（近90天）：同一条提交在两个团队各存一份，按 record_id 去重
    cutoff = now - timedelta(days=90)
    seen_records: set[int] = set()
    daily_cnt: dict[str, int] = {}
    total_submissions = 0
    for uid, subs in subs_by_uid.items():
        for s in subs:
            if s.record_id in seen_records:
                continue
            seen_records.add(s.record_id)
            total_submissions += 1
            if s.submit_time and s.submit_time >= cutoff:
                d = to_china(s.submit_time) or s.submit_time
                key = d.strftime("%Y-%m-%d")
                daily_cnt[key] = daily_cnt.get(key, 0) + 1
    daily = [{"date": k, "count": v} for k, v in sorted(daily_cnt.items())]

    team_distribution = [
        {"luogu_team_id": tid, "team_name": tname, "count": cnt}
        for (tid, tname), cnt in sorted(team_counter.items())
    ]

    return {
        "member_count": len(members_out),
        "team_count": len(team_counter),
        "total_solved": sum(
            official_solved_map.get(p["uid"], 0) or solved_map.get(p["uid"], 0)
            for p in people
        ),
        "active_count": active_count,
        "idle_count": len(low_active),
        "status_distribution": status_distribution,
        "total_submissions": total_submissions,
        "team_distribution": team_distribution,
        "members": members_out,
        "difficulty": dict(difficulty),
        "tag_summary": dict(tag_summary.most_common()),
        "daily": daily,
        "low_active": low_active,
    }


async def group_official_contests(session: AsyncSession, group_id: int) -> dict:
    """兴趣组学生参加洛谷官方 Rated 公开赛的情况（按 uid 归并）。

    返回三个视角：逐条记录、按学生汇总、按比赛汇总。
    """
    people = await get_group_students(session, group_id)
    empty = {
        "summary": {
            "student_count": 0,
            "participants": 0,
            "contest_count": 0,
            "record_count": 0,
            "bronze_count": 0,
            "iron_count": 0,
            "best_rank": None,
        },
        "students": [],
        "contests": [],
        "records": [],
    }
    if not people:
        return empty

    uid_info = {p["uid"]: p for p in people}
    # 统计必须覆盖同一 uid 在所有团队的学生档案，不能只看兴趣组挂载的那一份。
    student_ids = sorted({
        sid for p in people for sid in (p.get("all_student_ids") or p["student_ids"])
    })
    rows = (
        await session.scalars(
            select(LuoguContestAward).where(
                LuoguContestAward.student_id.in_(student_ids)
            )
        )
    ).all()

    # 同一 uid 可能有多份学生档案；同一场比赛按最好名次保留一条。
    # rank=0 / 0 分是旧版"未上榜"占位记录，不算有效参赛成果，直接排除。
    best_by_uid: dict[int, dict[int, LuoguContestAward]] = defaultdict(dict)
    for a in rows:
        uid = a.luogu_uid
        if uid not in uid_info:
            continue
        if int(a.rank or 0) <= 0 or int(a.score or 0) <= 0:
            continue
        cur = best_by_uid[uid].get(a.contest_id)
        if cur is None or (a.rank > 0 and (cur.rank == 0 or a.rank < cur.rank)):
            best_by_uid[uid][a.contest_id] = a

    records: list[dict] = []
    for uid, by_cid in best_by_uid.items():
        p = uid_info[uid]
        stu = p["student"]
        name = stu.name or stu.luogu_name
        for a in by_cid.values():
            records.append(
                {
                    "student_id": stu.id,
                    "luogu_uid": uid,
                    "name": name,
                    "grade": stu.grade,
                    "class_name": stu.class_name,
                    "team_name": "、".join(t.name for _, t in p["teams"]),
                    "contest_id": a.contest_id,
                    "contest_name": a.contest_name,
                    "division": a.division,
                    "rank": a.rank,
                    "participant_count": a.participant_count,
                    "score": a.score,
                    "contest_date": a.contest_date,
                    "level": a.level,
                    "stars": a.stars,
                    "points": a.content_score,
                }
            )
    records.sort(
        key=lambda r: (
            r["contest_date"] or "",
            -(r["rank"] or 0),
            r["name"],
        ),
        reverse=True,
    )

    students: list[dict] = []
    for uid, by_cid in best_by_uid.items():
        if not by_cid:
            continue
        p = uid_info[uid]
        stu = p["student"]
        mine = list(by_cid.values())
        ranked = [a.rank for a in mine if a.rank > 0]
        students.append(
            {
                "luogu_uid": uid,
                "name": stu.name or stu.luogu_name,
                "grade": stu.grade,
                "class_name": stu.class_name,
                "team_name": "、".join(t.name for _, t in p["teams"]),
                "contest_count": len(mine),
                "best_rank": min(ranked) if ranked else None,
                "bronze_count": sum(1 for a in mine if a.level == "bronze"),
                "iron_count": sum(1 for a in mine if a.level == "iron"),
                "total_points": sum(a.content_score for a in mine),
            }
        )
    students.sort(key=lambda s: (-s["total_points"], s["best_rank"] or 99999, s["name"]))

    contests_map: dict[int, dict] = {}
    for r in records:
        c = contests_map.setdefault(
            r["contest_id"],
            {
                "contest_id": r["contest_id"],
                "contest_name": r["contest_name"],
                "division": r["division"],
                "contest_date": r["contest_date"],
                "participant_count": r["participant_count"],
                "participants": [],
            },
        )
        c["participants"].append(
            {
                "name": r["name"],
                "luogu_uid": r["luogu_uid"],
                "rank": r["rank"],
                "score": r["score"],
                "level": r["level"],
                "stars": r["stars"],
            }
        )
    contests = sorted(
        contests_map.values(),
        key=lambda c: (c["contest_date"] or "", c["contest_id"]),
        reverse=True,
    )
    for c in contests:
        c["participants"].sort(
            key=lambda p: (p["rank"] or 99999, p["name"])
        )
        c["group_count"] = len(c["participants"])

    all_ranks = [r["rank"] for r in records if r["rank"] > 0]
    return {
        "summary": {
            "student_count": sum(1 for uid, by in best_by_uid.items() if by),
            "participants": len(uid_info),
            "contest_count": len(contests),
            "record_count": len(records),
            "bronze_count": sum(1 for r in records if r["level"] == "bronze"),
            "iron_count": sum(1 for r in records if r["level"] == "iron"),
            "best_rank": min(all_ranks) if all_ranks else None,
        },
        "students": students,
        "contests": contests,
        "records": records,
    }
