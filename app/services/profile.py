"""学生练习画像：题目难度分布 + 算法标签统计 + 擅长算法推荐。

数据来源是学生在洛谷题库的全部提交记录（submissions 表，不限团队题单）。
题目标签（算法）需要从题目详情接口补全到 Problem.tags（存标签名 JSON 列表）。
"""

from __future__ import annotations

import asyncio
import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..luogu.client import LuoguClient
from ..models import Member, Problem, Student, Submission, Team
from . import luogu_credentials as credential_service
from .clock import to_china

# 洛谷 difficulty 数值 -> 中文难度档位与展示颜色（官方 0-8 档）
# 0 暂无评定 / 1 入门 / 2 普及- / 3 普及 / 4 普及+/提高- /
# 5 提高 / 6 提高+/省选- / 7 省选/NOI- / 8 NOI/NOI+/CTSC
DIFFICULTY_LEVELS: dict[int, tuple[str, str]] = {
    0: ("暂无评定", "#94a3b8"),
    1: ("入门", "#e74c3c"),
    2: ("普及-", "#f39c12"),
    3: ("普及", "#f1c40f"),
    4: ("普及+/提高-", "#2ecc71"),
    5: ("提高", "#1abc9c"),
    6: ("提高+/省选-", "#3498db"),
    7: ("省选/NOI-", "#9b59b6"),
    8: ("NOI/NOI+/CTSC", "#2c3e7a"),
}


def difficulty_band(d: Optional[int]) -> str:
    if d is None:
        return "未知"
    return DIFFICULTY_LEVELS.get(int(d), DIFFICULTY_LEVELS[0])[0]


def difficulty_color(d: Optional[int]) -> str:
    if d is None:
        return DIFFICULTY_LEVELS[0][1]
    return DIFFICULTY_LEVELS.get(int(d), DIFFICULTY_LEVELS[0])[1]


async def ensure_completed_difficulty(
    session: AsyncSession,
    member_ids: list[int],
    start: datetime,
    end: datetime,
    luogu_uid: int = 0,
) -> dict:
    """补全指定月份内已完成题目的难度（本地缺失时从洛谷题目详情拉取并入库）。

    学生端与家长端共用，避免两处逻辑漂移。返回 total / fetched / missing。
    """
    if not member_ids:
        return {"total": 0, "fetched": 0, "missing": 0}
    pids = [
        r[0]
        for r in (
            await session.execute(
                select(Submission.pid)
                .where(
                    Submission.member_id.in_(member_ids),
                    Submission.submit_time >= start,
                    Submission.submit_time < end,
                    Submission.pid != "",
                    (Submission.score >= 100) | (Submission.status == 12),
                )
                .distinct()
            )
        ).all()
    ]
    if not pids:
        return {"total": 0, "fetched": 0, "missing": 0}

    existing = {
        p.pid: p
        for p in (
            await session.scalars(select(Problem).where(Problem.pid.in_(pids)))
        ).all()
    }
    missing = [
        pid for pid in pids if pid not in existing or existing[pid].difficulty is None
    ]
    fetched = 0
    if missing:
        client = await credential_service.client_for_student(
            session, int(luogu_uid or 0)
        )
        try:
            for pid in missing:
                try:
                    detail = await client.get_problem(pid)
                except Exception:  # noqa: BLE001 单题失败不影响其余题目
                    continue
                difficulty = detail.get("difficulty")
                title = detail.get("title") or detail.get("name") or ""
                problem = existing.get(pid)
                if problem is None:
                    problem = Problem(pid=pid, title=title or pid, difficulty=difficulty)
                    session.add(problem)
                    existing[pid] = problem
                else:
                    if title and not problem.title:
                        problem.title = title
                    if difficulty is not None:
                        problem.difficulty = difficulty
                fetched += 1
                await asyncio.sleep(0.05)
            await session.commit()
        finally:
            await client.close()

    still_missing = sum(
        1 for pid in pids if existing.get(pid) is None or existing[pid].difficulty is None
    )
    return {"total": len(pids), "fetched": fetched, "missing": still_missing}


async def ensure_tags(
    client: LuoguClient,
    session: AsyncSession,
    pids: set[str],
    batch_size: int = 30,
    pause: float = 0.15,
) -> int:
    """为尚无标签的题目补全 algorithm tags（调题目详情接口，限频）。

    返回本次补全的题目数。已补全的跳过，避免重复请求。
    """
    if not pids:
        return 0
    tag_map = await client.get_tags()  # id -> name

    todo = []
    for pid in pids:
        problem = await session.scalar(select(Problem).where(Problem.pid == pid))
        if problem is not None and problem.tags:  # 已补全（含空列表标记）
            continue
        todo.append((pid, problem))

    filled = 0
    for i in range(0, len(todo), batch_size):
        batch = todo[i : i + batch_size]
        for pid, problem in batch:
            try:
                detail = await client.get_problem(pid)
                raw_tags = detail.get("tags") or []
                # 只保留算法类标签名（用映射过滤掉年份/来源等非算法项）
                names = []
                for t in raw_tags:
                    name = tag_map.get(int(t)) if isinstance(t, (int, str)) and str(t).lstrip("-").isdigit() else None
                    if name:
                        names.append(name)
                if problem is None:
                    problem = Problem(pid=pid, title=detail.get("title") or pid)
                    session.add(problem)
                    await session.flush()
                # 存名字而非 ID，便于直接展示；空数组也写，表示"已查过，无算法标签"
                problem.tags = json.dumps(names, ensure_ascii=False)
                if detail.get("difficulty") is not None:
                    problem.difficulty = detail.get("difficulty")
                if detail.get("title") and not problem.title:
                    problem.title = detail.get("title")
                filled += 1
            except Exception:
                # 单题失败不影响整体，下次同步可重试（tags 仍为空）
                continue
            await asyncio.sleep(pause)
        await session.commit()
    return filled


async def build_profile(
    session: AsyncSession,
    member: Member,
    client: LuoguClient | None = None,
    member_ids: list[int] | None = None,
) -> dict:
    """统计一个学生的练习画像。

    只统计"已完成"的题目（score>=100 或 status==12 AC），按题目去重取最好成绩。
    若传入 client，则对该生缺失标签的已完成题目做按需补全（通常几道到几十道，很快）。

    member_ids：同一洛谷 uid 在多个团队的成员行。跨团队合并时传入全部行，
    提交按 pid / record_id 去重，同一个人不会被重复计数。不传则只看 member.id。
    """
    ids = member_ids or [member.id]
    subs = (
        await session.scalars(
            select(Submission).where(
                Submission.member_id.in_(ids),
                (Submission.score >= 100) | (Submission.status == 12),
            )
        )
    ).all()

    # 题目 -> 最好成绩，关联难度与标签
    best: dict[str, int] = {}
    for s in subs:
        if s.pid:
            best[s.pid] = max(best.get(s.pid, 0), s.score)

    pid_list = list(best.keys())

    # 按需补全标签：仅当传入 client 且该生有已完成题目缺标签时
    if client and pid_list:
        need = set()
        existing = {
            p.pid: p
            for p in (
                await session.scalars(select(Problem).where(Problem.pid.in_(pid_list)))
            ).all()
        }
        for pid in pid_list:
            p = existing.get(pid)
            if p is None or not p.tags:
                need.add(pid)
        if need:
            await ensure_tags(client, session, need)

    problems: dict[str, Problem] = {}
    if pid_list:
        rows = await session.scalars(select(Problem).where(Problem.pid.in_(pid_list)))
        problems = {p.pid: p for p in rows}

    diff_counter: Counter = Counter()
    diff_levels: Counter = Counter()
    tag_counter: Counter = Counter()
    # 记录每个算法标签下完成的题目，用于"擅长算法"判断
    tag_pids: dict[str, set[str]] = defaultdict(set)
    # 近 30 天每日完成题目（日期 + 题目去重）
    day_pids: dict[str, set[str]] = defaultdict(set)

    for s in subs:
        if not s.pid:
            continue
        day = to_china(s.submit_time)
        if day is not None:
            day_pids[day.strftime("%Y-%m-%d")].add(s.pid)

    for pid in pid_list:
        p = problems.get(pid)
        level = p.difficulty if p else None
        diff_counter[difficulty_band(level)] += 1
        if level is not None:
            diff_levels[int(level)] += 1
        if p and p.tags:
            try:
                names = json.loads(p.tags)
            except (ValueError, TypeError):
                names = []
            for name in names:
                tag_counter[name] += 1
                tag_pids[name].add(pid)

    # 难度明细（官方 0-8 档 + 颜色），供前端画彩色色块
    difficulty_detail = []
    for level in range(0, 9):
        count = diff_levels.get(level, 0)
        if not count:
            continue
        band, color = DIFFICULTY_LEVELS[level]
        difficulty_detail.append(
            {"level": level, "band": band, "color": color, "count": count}
        )
    unknown_count = diff_counter.get("未知", 0)
    if unknown_count:
        difficulty_detail.append(
            {"level": None, "band": "未知", "color": DIFFICULTY_LEVELS[0][1], "count": unknown_count}
        )

    # 近 30 天每日完成数（北京时间自然日，含零提交的天，方便画趋势）
    today = (to_china(datetime.utcnow()) or datetime.utcnow()).date()
    daily = []
    for offset in range(29, -1, -1):
        day = (today - timedelta(days=offset)).isoformat()
        daily.append({"date": day, "count": len(day_pids.get(day, ()))})

    # 擅长算法：完成题目数 >=2 的标签，按数量降序
    strong = sorted(
        [(name, count) for name, count in tag_counter.items() if count >= 2],
        key=lambda x: -x[1],
    )
    # 推荐方向：暂以"有一定基础（完成1题）但未精通"的标签为主，供日后练习
    candidates = sorted(tag_counter.items(), key=lambda x: -x[1])
    recommend = [name for name, _ in candidates if tag_counter[name] < 2][:5]

    # 累计通过题数：优先采用洛谷官方 user.passedProblemCount（members 表保存）。
    # 同一 uid 跨团队可能有多条 member 行，取其中最大的官方值。
    # 本地去重提交数只覆盖系统抓到的提交，作为官方值为 0 时的兜底。
    # 难度 / 标签 / 趋势等明细仍基于本地提交，因为官方接口不提供单个学生的难度分布。
    official_solved = 0
    if getattr(member, "luogu_uid", None):
        official_rows = (
            await session.scalars(
                select(Member.passed_problem_count).where(
                    Member.luogu_uid == member.luogu_uid,
                    Member.passed_problem_count > 0,
                )
            )
        ).all()
        official_solved = max((int(v or 0) for v in official_rows), default=0)

    return {
        "solved_count": official_solved or len(pid_list),
        "official_solved_count": official_solved,
        "local_solved_count": len(pid_list),
        "difficulty": dict(diff_counter),
        "difficulty_detail": difficulty_detail,
        "daily": daily,
        "tags": dict(tag_counter.most_common()),
        "strong_algorithms": [name for name, _ in strong[:10]],
        "recommend_algorithms": recommend,
        "recent_solved": [pid for pid in pid_list[:20]],
    }


async def build_team_profiles(session: AsyncSession, team: Team) -> dict[int, dict]:
    """构建团队所有学生的画像，key 为 member_id。"""
    members = (
        await session.scalars(select(Member).where(Member.team_id == team.id, Member.left_team.is_(False), Member.graduated.is_(False)))
    ).all()
    result = {}
    for m in members:
        result[m.id] = await build_profile(session, m)
    return result


async def sync_profiles(
    client: LuoguClient, session: AsyncSession, team: Team
) -> dict:
    """同步入口：补全学生已完成题目的标签，然后返回团队画像汇总。

    返回 {"filled_problems": n, "profiles": {member_id: profile}, "tag_summary": {...}}
    """
    # 收集所有学生的已完成题目 pid（不限团队题单）
    members = (
        await session.scalars(select(Member).where(Member.team_id == team.id, Member.left_team.is_(False), Member.graduated.is_(False)))
    ).all()
    member_ids = [m.id for m in members]
    completed_pids: set[str] = set()
    if member_ids:
        rows = await session.scalars(
            select(Submission.pid).where(
                Submission.member_id.in_(member_ids),
                (Submission.score >= 100) | (Submission.status == 12),
                Submission.pid != "",
            )
        )
        completed_pids = {pid for pid in rows if pid}

    filled = await ensure_tags(client, session, completed_pids)
    profiles = await build_team_profiles(session, team)

    # 团队整体算法标签热度
    total_tags: Counter = Counter()
    for p in profiles.values():
        total_tags.update(p["tags"])

    return {
        "filled_problems": filled,
        "profiles": profiles,
        "tag_summary": dict(total_tags.most_common()),
    }


async def home_notices(
    session: AsyncSession, team: Team, low_days: int = 7, min_solved: int = 3
) -> dict:
    """首页提示数据：

    1) 新加入团队的学生（班级仍为"待确定"，提示教练确认班级）
    2) 低练习状态学生（近 N 天无提交 或 累计完成题目数 < 阈值）
    """
    students = (
        await session.scalars(select(Student).where(Student.team_id == team.id, Student.left_team.is_(False), Student.graduated.is_(False)))
    ).all()

    need_class = []
    low_active = []
    # 用 naive UTC 与 SQLite 读出的 naive datetime 比较（避免 offset-naive/aware 混用报错）
    now = datetime.utcnow()

    for s in students:
        row = (
            await session.execute(
                select(Member).where(Member.id == s.member_id)
            )
        ).scalar_one_or_none()
        last_submit = row.last_submit_at if row else None

        # 累计通过题数：优先用洛谷官方值（同一 uid 取最大值），本地去重兜底。
        official_solved = 0
        if s.luogu_uid:
            official_rows = (
                await session.scalars(
                    select(Member.passed_problem_count).where(
                        Member.luogu_uid == s.luogu_uid,
                        Member.passed_problem_count > 0,
                    )
                )
            ).all()
            official_solved = max((int(v or 0) for v in official_rows), default=0)
        if official_solved:
            solved = official_solved
        else:
            solved = int(
                await session.scalar(
                    select(func.count(Submission.id.distinct())).where(
                        Submission.member_id == s.member_id,
                        (Submission.score >= 100) | (Submission.status == 12),
                    )
                ) or 0
            )

        item = {
            "student_id": s.id,
            "name": s.name or s.luogu_name,
            "luogu_name": s.luogu_name,
            "luogu_uid": s.luogu_uid,
            "class_name": s.class_name,
            "solved_count": solved,
            "last_submit_at": last_submit.isoformat() if last_submit else None,
        }

        # 新加入 / 待确认班级
        if s.class_name == Student.UNKNOWN_CLASS:
            need_class.append(item)

        # 低练习状态
        idle_days = None
        if last_submit:
            cmp = last_submit
            if cmp.tzinfo is not None:  # 保险：统一转 naive UTC
                cmp = cmp.astimezone(timezone.utc).replace(tzinfo=None)
            idle_days = (now - cmp).days
        if (idle_days is None or idle_days >= low_days) or solved < min_solved:
            reason = []
            if idle_days is None:
                reason.append("从未提交")
            elif idle_days >= low_days:
                reason.append(f"{idle_days}天未练习")
            if solved < min_solved:
                reason.append(f"仅完成{solved}题")
            item["reason"] = "、".join(reason)
            low_active.append(item)

    low_active.sort(key=lambda x: (-x["solved_count"], x["name"]))
    return {
        "need_class": need_class,
        "low_active": low_active,
        "counts": {
            "need_class": len(need_class),
            "low_active": len(low_active),
        },
    }


async def activity_stats(
    session: AsyncSession,
    team: Team,
    days: int = 90,
    class_name: str | None = None,
    uid: int | None = None,
    active_days: int | None = None,
) -> dict:
    """做题时间统计：按日期的提交趋势、星期分布、时段分布、成员排行。

    days: 统计最近 N 天；class_name: 按班级筛选；uid: 按单个成员筛选；
    active_days: 只统计最近 N 天有提交的活跃成员（全局活跃度过滤）。
    """
    from datetime import timedelta

    # 先确定要统计的成员
    member_q = select(Member).where(Member.team_id == team.id, Member.left_team.is_(False), Member.graduated.is_(False))
    if uid:
        member_q = member_q.where(Member.luogu_uid == uid)
    members = (await session.scalars(member_q)).all()

    # 全局活跃度过滤：只保留最近 active_days 天有提交的成员
    if active_days:
        now = datetime.utcnow()
        kept = []
        for m in members:
            last = m.last_submit_at
            if last is None:
                continue
            cmp = last.replace(tzinfo=None) if last.tzinfo else last
            if (now - cmp).days <= active_days:
                kept.append(m)
        members = kept

    member_ids = [m.id for m in members]
    if not member_ids:
        return {"daily": [], "weekday": [], "hourly": [], "ranking": [], "total": 0}

    # 姓名与班级映射
    student_map: dict[int, dict] = {}
    for s in (await session.scalars(select(Student).where(Student.team_id == team.id, Student.left_team.is_(False), Student.graduated.is_(False)))).all():
        student_map[s.member_id] = {"name": s.name or s.luogu_name, "class": s.class_name}

    cutoff = datetime.utcnow() - timedelta(days=days)

    q = select(Submission).where(
        Submission.member_id.in_(member_ids),
        Submission.submit_time >= cutoff,
    )
    subs = (await session.scalars(q)).all()

    # 按班级筛选：先构造 member_id -> class
    if class_name:
        ids_in_class = {
            mid for mid, info in student_map.items() if info["class"] == class_name
        }
        subs = [s for s in subs if s.member_id in ids_in_class]

    # 1) 每日提交数（含 AC 数）
    daily_cnt: dict[str, list[int]] = {}
    weekday_cnt = [0] * 7      # 0=周一 ... 6=周日
    hour_cnt = [0] * 24
    member_cnt: dict[int, list[int]] = {}
    member_ac: dict[int, int] = {}

    for s in subs:
        # 库内为 UTC，按北京时间归属自然日 / 星期 / 时段
        d = to_china(s.submit_time) or s.submit_time
        day = d.strftime("%Y-%m-%d")
        slot = daily_cnt.setdefault(day, [0, 0])
        slot[0] += 1
        done = s.score >= 100 or s.status == 12
        if done:
            slot[1] += 1
        weekday_cnt[d.weekday()] += 1
        hour_cnt[d.hour] += 1
        mc = member_cnt.setdefault(s.member_id, [0, 0])
        mc[0] += 1
        if done:
            mc[1] += 1

    daily = [
        {"date": day, "count": v[0], "ac": v[1]}
        for day, v in sorted(daily_cnt.items())
    ]

    weekday_names = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    weekday = [
        {"label": weekday_names[i], "count": weekday_cnt[i]} for i in range(7)
    ]
    hourly = [{"hour": h, "count": hour_cnt[h]} for h in range(24)]

    # 2) 成员排行（按提交数）
    ranking = []
    for mid, (cnt, ac) in member_cnt.items():
        m = next((x for x in members if x.id == mid), None)
        if not m:
            continue
        info = student_map.get(mid, {})
        ranking.append({
            "uid": m.luogu_uid,
            "name": info.get("name") or m.luogu_name,
            "class": info.get("class") or "待确定",
            "count": cnt,
            "ac": ac,
        })
    ranking.sort(key=lambda x: -x["count"])

    return {
        "daily": daily,
        "weekday": weekday,
        "hourly": hourly,
        "ranking": ranking,
        "total": len(subs),
        "days": days,
    }
