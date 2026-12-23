"""家长端接口：家长登录、绑定孩子的洛谷学习情况。

家长使用自己独立的账号密码登录（由学生在学生端开设，最多 2 个），
只能看到绑定学生的数据：做题情况、团队比赛、洛谷官方比赛、兴趣组与组内排名。
"""

from __future__ import annotations

import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import async_session
from ..models import (
    Contest,
    ContestParticipant,
    InterestGroup,
    InterestGroupMember,
    LuoguContestAward,
    Member,
    ParentAccount,
    Problem,
    Submission,
)
from ..services import groups as group_service
from ..services import parents as parent_service
from ..services import profile as profile_service
from ..services import scoring as scoring_service
from ..services import status as status_service
from ..services.clock import CHINA_TZ, to_china

router = APIRouter(prefix="/api/parent", tags=["parent"])

COOKIE_NAME = "parent_session"

_FAILED: dict[str, list[float]] = defaultdict(list)
_MAX_FAILURES = 5
_WINDOW = 300


class ParentLoginIn(BaseModel):
    username: str
    password: str


class ParentPasswordIn(BaseModel):
    old_password: str
    new_password: str = Field(min_length=6, max_length=128)


async def get_session() -> AsyncSession:
    async with async_session() as session:
        yield session


async def current_parent(
    request: Request, session: AsyncSession = Depends(get_session)
) -> ParentAccount:
    parent = await parent_service.get_session_parent(
        session, request.cookies.get(COOKIE_NAME)
    )
    if parent is None:
        raise HTTPException(status_code=401, detail="家长登录已失效，请重新登录")
    return parent


def _fail_key(username: str, request: Request) -> str:
    host = request.client.host if request.client else "unknown"
    return f"{host}:{(username or '').strip().lower()}"


def _check_attempts(key: str) -> None:
    now = time.time()
    recent = [t for t in _FAILED[key] if now - t < _WINDOW]
    _FAILED[key] = recent
    if len(recent) >= _MAX_FAILURES:
        raise HTTPException(status_code=429, detail="尝试次数过多，请 5 分钟后再试")


def _child_payload(ctx: dict) -> dict:
    student = ctx.get("student")
    rep = ctx.get("rep_student") or student
    teams = [t.name for t in ctx.get("teams") or []]
    return {
        "name": (rep.name if rep else None) or ctx.get("luogu_name") or "",
        "grade": (rep.grade if rep else None) or "待确定",
        "class_name": (rep.class_name if rep else None) or "待确定",
        "luogu_name": ctx.get("luogu_name") or "",
        "luogu_uid": ctx.get("luogu_uid") or 0,
        "teams": teams,
    }


@router.post("/login")
async def parent_login(
    payload: ParentLoginIn,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
):
    key = _fail_key(payload.username, request)
    _check_attempts(key)

    parent = await parent_service.authenticate(
        session, payload.username, payload.password
    )
    if parent is None:
        _FAILED[key].append(time.time())
        raise HTTPException(status_code=401, detail="家长账号或密码错误")

    _FAILED.pop(key, None)
    token = await parent_service.create_session(session, parent.id)
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=parent_service.SESSION_HOURS * 3600,
        httponly=True,
        samesite="lax",
        path="/",
    )
    ctx = await parent_service.child_context(session, parent)
    return {
        "ok": True,
        "message": f"欢迎，{parent.display_name or parent.username}",
        "parent": {
            "username": parent.username,
            "display_name": parent.display_name,
            "relation": parent.relation,
        },
        "child": _child_payload(ctx),
    }


@router.post("/logout")
async def parent_logout(
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
):
    await parent_service.delete_session(session, request.cookies.get(COOKIE_NAME))
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"ok": True, "message": "已退出登录"}


@router.get("/me")
async def parent_me(
    parent: ParentAccount = Depends(current_parent),
    session: AsyncSession = Depends(get_session),
):
    ctx = await parent_service.child_context(session, parent)
    return {
        "ok": True,
        "parent": {
            "username": parent.username,
            "display_name": parent.display_name,
            "relation": parent.relation,
        },
        "child": _child_payload(ctx),
    }


@router.post("/change-password")
async def parent_change_password(
    payload: ParentPasswordIn,
    request: Request,
    response: Response,
    parent: ParentAccount = Depends(current_parent),
    session: AsyncSession = Depends(get_session),
):
    from ..services.auth import verify_password

    if not verify_password(payload.old_password, parent.password_hash, parent.salt):
        raise HTTPException(status_code=400, detail="当前密码不正确")
    if payload.old_password == payload.new_password:
        raise HTTPException(status_code=400, detail="新密码不能与当前密码相同")
    await parent_service.reset_parent_password(session, parent, payload.new_password)
    # 当前设备重新发一个会话，避免被自己的重置操作踢下线
    token = await parent_service.create_session(session, parent.id)
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=parent_service.SESSION_HOURS * 3600,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return {"ok": True, "message": "密码已修改，其他设备已退出登录"}


# ================= 学习情况 =================


async def _child_submissions(
    session: AsyncSession, member_ids: list[int]
) -> list[Submission]:
    if not member_ids:
        return []
    return (
        await session.scalars(
            select(Submission)
            .where(Submission.member_id.in_(member_ids))
            .order_by(Submission.submit_time.desc())
        )
    ).all()


def _is_problem_submission(sub: Submission) -> bool:
    """洛谷官方题库提交（不含 U/T 开头的私有题与比赛提交）。"""
    if not sub.pid:
        return False
    if sub.pid.startswith("U") or sub.pid.startswith("T"):
        return False
    return not sub.is_contest and sub.contest_id is None


@router.get("/overview")
async def parent_overview(
    parent: ParentAccount = Depends(current_parent),
    session: AsyncSession = Depends(get_session),
):
    """孩子学习总览：做题统计、难度分布、算法标签、最近提交与练习状态。"""
    ctx = await parent_service.child_context(session, parent)
    member_ids = ctx["member_ids"]
    uid = ctx["luogu_uid"]
    subs = await _child_submissions(session, member_ids)

    now = datetime.utcnow()
    month_start = (
        datetime.now(CHINA_TZ)
        .replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        .astimezone(timezone.utc)
        .replace(tzinfo=None)
    )

    solved_pids: set[str] = set()
    month_pids: set[str] = set()
    d30_pids: set[str] = set()
    d180_pids: set[str] = set()
    last_submit: Optional[datetime] = None
    last_problem_submit: Optional[datetime] = None
    contest_submissions = 0
    seen_records: set[int] = set()
    daily_counts: dict[str, int] = {}

    for sub in subs:
        if sub.record_id in seen_records:
            continue
        seen_records.add(sub.record_id)
        t = sub.submit_time
        if t is not None:
            if last_submit is None or t > last_submit:
                last_submit = t
            if _is_problem_submission(sub):
                if last_problem_submit is None or t > last_problem_submit:
                    last_problem_submit = t
        if sub.is_contest or sub.contest_id is not None:
            contest_submissions += 1
        if not sub.pid:
            continue
        if not ((sub.score >= 100) or sub.status == 12):
            continue
        solved_pids.add(sub.pid)
        if t is not None:
            if t >= month_start:
                month_pids.add(sub.pid)
            if t >= now - timedelta(days=30):
                d30_pids.add(sub.pid)
            if t >= now - timedelta(days=180):
                d180_pids.add(sub.pid)
        day = to_china(t)
        if day is not None:
            key = day.strftime("%Y-%m-%d")
            daily_counts[key] = daily_counts.get(key, 0) + 1

    official = 0
    if uid:
        official = max(
            (int(m.passed_problem_count or 0) for m in ctx.get("members") or []),
            default=0,
        )

    profile: dict = {}
    rep_member = ctx.get("rep_member")
    if rep_member is not None:
        profile = await profile_service.build_profile(
            session, rep_member, member_ids=member_ids
        )

    practice = status_service.evaluate_practice_status(last_problem_submit, now)

    # 最近提交（题号、标题、得分、时间、是否比赛）
    recent_rows = (
        await session.execute(
            select(Submission, Problem)
            .outerjoin(Problem, Problem.pid == Submission.pid)
            .where(Submission.member_id.in_(member_ids))
            .order_by(Submission.submit_time.desc())
            .limit(20)
        )
    ).all() if member_ids else []

    recent = []
    for sub, problem in recent_rows:
        recent.append({
            "pid": sub.pid,
            "title": problem.title if problem else "",
            "difficulty": problem.difficulty if problem else None,
            "band": profile_service.difficulty_band(problem.difficulty if problem else None),
            "score": sub.score,
            "status_text": sub.status_text or "",
            "language": sub.language or "",
            "submit_time": sub.submit_time.isoformat() if sub.submit_time else None,
            "is_contest": bool(sub.is_contest or sub.contest_id),
        })

    # 近 30 天趋势（北京时间自然日）
    today = (to_china(now) or now).date()
    daily = []
    for offset in range(29, -1, -1):
        day = (today - timedelta(days=offset)).isoformat()
        daily.append({"date": day, "count": daily_counts.get(day, 0)})

    team_contest_count = 0
    official_contest_count = 0
    if uid:
        team_contest_count = int(
            await session.scalar(
                select(func.count(ContestParticipant.id)).where(
                    ContestParticipant.uid == uid
                )
            )
            or 0
        )
        official_contest_count = int(
            await session.scalar(
                select(func.count(LuoguContestAward.id)).where(
                    LuoguContestAward.luogu_uid == uid
                )
            )
            or 0
        )

    return {
        "ok": True,
        "child": _child_payload(ctx),
        "counts": {
            "solved_total": official or len(solved_pids),
            "official_solved": official,
            "local_solved": len(solved_pids),
            "solved_month": len(month_pids),
            "solved_30d": len(d30_pids),
            "solved_180d": len(d180_pids),
            "submissions_total": len(seen_records),
            "contest_submissions": contest_submissions,
            "team_contests": team_contest_count,
            "official_contests": official_contest_count,
        },
        "last_submit_at": last_submit.isoformat() if last_submit else None,
        "last_problem_submit_at": (
            last_problem_submit.isoformat() if last_problem_submit else None
        ),
        "practice": practice,
        "difficulty_detail": profile.get("difficulty_detail", []),
        "tags": profile.get("tags", {}),
        "strong_algorithms": profile.get("strong_algorithms", []),
        "recommend_algorithms": profile.get("recommend_algorithms", []),
        "daily": daily,
        "recent": recent,
    }


def _month_range(month: str) -> tuple[str, datetime, datetime]:
    if not month:
        month = datetime.now(CHINA_TZ).strftime("%Y-%m")
    try:
        year, mon = int(month[:4]), int(month[5:7])
    except (ValueError, IndexError):
        raise HTTPException(status_code=400, detail="月份格式应为 YYYY-MM")
    if mon < 1 or mon > 12:
        raise HTTPException(status_code=400, detail="月份格式应为 YYYY-MM")
    start_bj = datetime(year, mon, 1, tzinfo=CHINA_TZ)
    end_bj = (
        datetime(year + 1, 1, 1, tzinfo=CHINA_TZ)
        if mon == 12
        else datetime(year, mon + 1, 1, tzinfo=CHINA_TZ)
    )
    start = start_bj.astimezone(timezone.utc).replace(tzinfo=None)
    end = end_bj.astimezone(timezone.utc).replace(tzinfo=None)
    return month, start, end


@router.get("/completed")
async def parent_completed(
    month: str = "",
    parent: ParentAccount = Depends(current_parent),
    session: AsyncSession = Depends(get_session),
):
    """按月返回孩子完成题目的月历（题号、标题、难度）。"""
    month, start, end = _month_range(month)
    ctx = await parent_service.child_context(session, parent)
    member_ids = ctx["member_ids"]
    if not member_ids:
        return {"ok": True, "month": month, "days": {}, "total": 0, "active_days": 0}

    rows = (
        await session.execute(
            select(Submission, Problem)
            .outerjoin(Problem, Problem.pid == Submission.pid)
            .where(
                Submission.member_id.in_(member_ids),
                Submission.submit_time >= start,
                Submission.submit_time < end,
                Submission.pid != "",
                (Submission.score >= 100) | (Submission.status == 12),
            )
            .order_by(Submission.submit_time)
        )
    ).all()

    days: dict[str, dict[str, dict]] = defaultdict(dict)
    for sub, problem in rows:
        day = to_china(sub.submit_time).strftime("%Y-%m-%d")
        item = days[day].get(sub.pid)
        if item is None or sub.score > item["score"]:
            days[day][sub.pid] = {
                "pid": sub.pid,
                "title": problem.title if problem else "",
                "difficulty": problem.difficulty if problem else None,
                "band": profile_service.difficulty_band(
                    problem.difficulty if problem else None
                ),
                "color": profile_service.difficulty_color(
                    problem.difficulty if problem else None
                ),
                "score": sub.score,
            }

    result = {
        day: sorted(
            items.values(),
            key=lambda x: (
                -(x["difficulty"] if x["difficulty"] is not None else -1),
                x["pid"],
            ),
        )
        for day, items in days.items()
    }
    return {
        "ok": True,
        "month": month,
        "days": result,
        "total": sum(len(v) for v in result.values()),
        "active_days": len(result),
    }


@router.get("/contests")
async def parent_contests(
    parent: ParentAccount = Depends(current_parent),
    session: AsyncSession = Depends(get_session),
):
    """孩子参加团队比赛与洛谷官方比赛的情况。"""
    ctx = await parent_service.child_context(session, parent)
    uid = ctx["luogu_uid"]
    if not uid:
        return {"ok": True, "team_contests": [], "official_contests": [], "summary": {}}

    parts = (
        await session.scalars(
            select(ContestParticipant)
            .where(ContestParticipant.uid == uid)
            .order_by(ContestParticipant.synced_at.desc())
        )
    ).all()

    contest_ids = {p.contest_id for p in parts}
    contests = (
        (
            await session.scalars(
                select(Contest).where(Contest.luogu_contest_id.in_(contest_ids))
            )
        ).all()
        if contest_ids
        else []
    )
    meta = {c.luogu_contest_id: c for c in contests}
    team_names = {c.team_id: c.name for c in contests}

    team_contests = []
    for p in parts:
        contest = meta.get(p.contest_id)
        team_contests.append({
            "contest_id": p.contest_id,
            "contest_name": (contest.name if contest else f"比赛{p.contest_id}"),
            "contest_date": (
                contest.start_time.strftime("%Y-%m-%d")
                if contest and contest.start_time
                else ""
            ),
            "team_name": team_names.get(p.team_id, ""),
            "rank": p.rank,
            "participant_count": p.participant_count,
            "score": p.score,
            "points": scoring_service.points_for_rank(p.rank),
        })

    awards = (
        await session.scalars(
            select(LuoguContestAward)
            .where(LuoguContestAward.luogu_uid == uid)
            .order_by(LuoguContestAward.contest_date.desc())
        )
    ).all()
    official_contests = [
        {
            "contest_id": a.contest_id,
            "contest_name": a.contest_name,
            "contest_date": a.contest_date,
            "division": a.division,
            "rank": a.rank,
            "participant_count": a.participant_count,
            "score": a.score,
            "level": a.level,
            "stars": a.stars,
            "content_score": a.content_score,
        }
        for a in awards
    ]

    return {
        "ok": True,
        "team_contests": team_contests,
        "official_contests": official_contests,
        "summary": {
            "team_count": len(team_contests),
            "official_count": len(official_contests),
            "total_points": sum(c["points"] for c in team_contests),
            "best_rank": min(
                (c["rank"] for c in team_contests if c["rank"] > 0),
                default=0,
            ),
        },
    }


def _rank_of(members: list[dict], uid: int, key: str) -> tuple[int, int, dict | None]:
    """按指定指标算出某 uid 在组内的名次（1 起）与总数。"""
    ordered = sorted(members, key=lambda m: (-(m.get(key) or 0), m.get("name") or ""))
    total = len(ordered)
    for idx, m in enumerate(ordered, start=1):
        if m.get("luogu_uid") == uid:
            return idx, total, m
    return 0, total, None


@router.get("/groups")
async def parent_groups(
    parent: ParentAccount = Depends(current_parent),
    session: AsyncSession = Depends(get_session),
):
    """孩子所在的兴趣组，以及他在组内的排名。"""
    ctx = await parent_service.child_context(session, parent)
    uid = ctx["luogu_uid"]
    if not uid:
        return {"ok": True, "groups": []}

    group_ids = (
        await session.scalars(
            select(InterestGroupMember.group_id).where(
                InterestGroupMember.luogu_uid == uid
            )
        )
    ).all()
    group_ids = list(dict.fromkeys(group_ids))
    if not group_ids:
        return {"ok": True, "groups": []}

    groups = (
        (
            await session.scalars(
                select(InterestGroup).where(InterestGroup.id.in_(group_ids))
            )
        )
    ).all()

    result = []
    for group in groups:
        summary = await group_service.group_summary(session, group.id)
        members = summary.get("members") or []
        contest_stats = await scoring_service.group_contest_stats(session, group.id)
        ranking = contest_stats.get("ranking") or []
        contest_points = 0
        contest_rank = 0
        for idx, row in enumerate(ranking, start=1):
            if row.get("luogu_uid") == uid:
                contest_points = row.get("total_points") or 0
                contest_rank = idx
                break

        solved_rank, total, self_row = _rank_of(members, uid, "solved_count")
        month_rank, _, _ = _rank_of(members, uid, "month_solved_count")
        score_rank, _, _ = _rank_of(members, uid, "content_score")

        result.append({
            "id": group.id,
            "name": group.name,
            "description": group.description,
            "color": group.color,
            "member_count": total,
            "active_count": summary.get("active_count", 0),
            "team_count": summary.get("team_count", 0),
            "ranks": {
                "solved": solved_rank,
                "solved_month": month_rank,
                "content_score": score_rank,
                "contest_points": contest_rank,
            },
            "my": {
                "solved_count": (self_row or {}).get("solved_count", 0),
                "month_solved_count": (self_row or {}).get("month_solved_count", 0),
                "content_score": (self_row or {}).get("content_score", 0),
                "contest_points": contest_points,
                "last_submit_at": (self_row or {}).get("last_submit_at"),
                "practice_status_label": (self_row or {}).get("practice_status_label", ""),
            },
        })

    return {"ok": True, "groups": result}
