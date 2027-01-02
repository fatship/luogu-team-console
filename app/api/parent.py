"""家长端接口：家长登录、绑定孩子的洛谷学习情况。

家长使用自己独立的账号密码登录（由学生在学生端开设，最多 2 个），
只能看到绑定学生的数据：做题情况、团队比赛、洛谷官方比赛、兴趣组与组内排名。
"""

from __future__ import annotations

import re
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
    GroupRankSnapshot,
    InterestGroup,
    InterestGroupMember,
    LuoguContestAward,
    Member,
    ParentAccount,
    Problem,
    ProblemArchive,
    ProblemArchiveCode,
    ProblemCategory,
    ProblemCategoryLink,
    Submission,
)
from ..services import auth as auth_service
from ..services import groups as group_service
from ..services import luogu_credentials as credential_service
from ..services import parents as parent_service
from ..services import profile as profile_service
from ..services import scoring as scoring_service
from ..services import status as status_service
from ..services import sync as sync_service
from ..services.clock import CHINA_TZ, to_china
from .student import _LAST_NOTES_SYNC, _NOTES_SYNC_COOLDOWN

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
    if await auth_service.is_parent_login_suspended(session, parent):
        raise HTTPException(status_code=403, detail=auth_service.SUSPENDED_LOGIN_MESSAGE)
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


@router.post("/completed/difficulty")
async def parent_completed_difficulty(
    month: str = "",
    parent: ParentAccount = Depends(current_parent),
    session: AsyncSession = Depends(get_session),
):
    """补全孩子当月完成题目的难度（与学生端同一逻辑）。"""
    month, start, end = _month_range(month)
    ctx = await parent_service.child_context(session, parent)
    res = await profile_service.ensure_completed_difficulty(
        session, ctx["member_ids"], start, end, int(ctx.get("luogu_uid") or 0)
    )
    return {"ok": True, "month": month, **res}


@router.post("/completed/sync")
async def parent_completed_sync(
    parent: ParentAccount = Depends(current_parent),
    session: AsyncSession = Depends(get_session),
):
    """家长代孩子增量同步洛谷提交（与学生端「同步练习状态」共用逻辑与冷却）。"""
    ctx = await parent_service.child_context(session, parent)
    uid = int(ctx.get("luogu_uid") or 0)
    if not uid:
        raise HTTPException(status_code=400, detail="孩子账号未绑定洛谷 uid")
    now = time.time()
    last = _LAST_NOTES_SYNC.get(uid, 0)
    if now - last < _NOTES_SYNC_COOLDOWN:
        wait = int(_NOTES_SYNC_COOLDOWN - (now - last)) + 1
        raise HTTPException(status_code=429, detail=f"请 {wait} 秒后再更新")
    _LAST_NOTES_SYNC[uid] = now
    members = ctx["members"]
    if not members:
        return {
            "ok": True, "fetched": 0, "added": 0, "pages": 0,
            "message": "未找到有效的团队成员档案，无法同步",
        }
    client = await credential_service.client_for_student(session, uid)
    try:
        result = await sync_service.sync_uid_submissions(client, session, uid, members)
    finally:
        await client.close()
    if result.get("error"):
        raise HTTPException(status_code=502, detail="洛谷提交记录暂时无法获取，请稍后重试")
    fetched, added = result["fetched"], result["added"]
    message = (
        f"已增量检查 {fetched} 条提交，新增 {added} 条记录"
        if added else f"已增量检查 {fetched} 条提交，暂无新记录"
    )
    return {
        "ok": True, "fetched": fetched, "added": added,
        "pages": result["pages"], "message": message,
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


# ================= 已完成题目 + 整理反思评价 =================

UNCATEGORIZED_NAME = "未分类"
_QUALITY_LABELS = {
    "good": "认真细致",
    "note_only": "有反思 · 待补分类",
    "category_only": "仅分类 · 缺反思",
    "minimal": "待补充整理",
}


def _is_substantive_note(note: str) -> bool:
    """判断是否包含有价值的题目特点/解题思路/反思描述。

    只做轻量文本判断（中文实词长度），用于给家长一个可解释的参考信号，
    不替代家长查看具体内容。纯符号、乱码或一两句口号不会计入「认真细致」。
    """
    text = (note or "").strip()
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    if cjk >= 10:
        return True
    # 允许以英文书写的反思：至少 4 个独立英文单词
    words = re.findall(r"[A-Za-z]{2,}", text)
    return len(words) >= 8


def _quality_of(note: str, category_names: list[str]) -> tuple[str, str]:
    has_note = _is_substantive_note(note)
    has_cat = any(c != UNCATEGORIZED_NAME for c in category_names)
    if has_note and has_cat:
        return "good", "既描述了题目特点或解题思路，又做了适度分类"
    if has_note:
        return "note_only", "有反思内容，但还没归入具体分类"
    if has_cat:
        return "category_only", "只做了分类，缺少对题目特点与思维过程的描述"
    return "minimal", "仅有归档记录，建议补充反思与分类"


def _build_evaluation(stats: dict) -> dict:
    completed = stats["completed_total"]
    archived = stats["archived_total"]
    good = stats["good_notes"]
    cat_only = stats["category_only"]
    recent_pending = stats["recent_30d_unarchived"]

    if completed == 0:
        return {
            "level": "none",
            "title": "暂无可评价记录",
            "summary": "系统还没有抓到孩子完成的题目，可能与同步时间有关。",
            "advice": "建议先同步洛谷提交数据，再来查看整理与反思情况。",
            "parent_action": "",
        }

    if archived == 0:
        return {
            "level": "urgent",
            "title": "尚未开始整理反思",
            "summary": (
                f"孩子已完成 {completed} 道题，但目前一道都还没有归档。"
                "做题之后的整理与反思，是把零散经验沉淀为思维方法的关键一步。"
            ),
            "advice": (
                "请家长督促孩子先挑最近完成的 3~5 道题，写下「题目特点 / 卡点 / 收获」，"
                "并各选 1~2 个合适的分类。"
            ),
            "parent_action": (
                f"近 30 天完成 {stats['recent_30d_completed']} 题，"
                f"其中 {recent_pending} 题尚未整理，建议本周内先补齐。"
                if recent_pending else "建议从最近完成的题目开始，建立整理习惯。"
            ),
        }

    good_ratio = good / archived
    if good >= 2 and good_ratio >= 0.6 and cat_only <= good * 0.5:
        return {
            "level": "excellent",
            "title": "认真细致",
            "summary": (
                f"已整理 {archived} 道题，其中 {good} 道写了具体的题目特点或解题反思，"
                "并做了适度分类。这样的整理能真正帮助复盘思路、沉淀方法。"
            ),
            "advice": "整理质量扎实，建议继续保持「做完即复盘」的节奏，并定期回看错题与薄弱分类。",
            "parent_action": (
                f"近 30 天还有 {recent_pending} 道题未归档，"
                "可提醒孩子按同样标准及时补齐，避免堆积。"
                if recent_pending else "近期题目已全部归档，值得表扬。"
            ),
        }

    if cat_only >= max(1, good) and good_ratio < 0.5:
        return {
            "level": "needs_work",
            "title": "整理状态一般",
            "summary": (
                f"已归档 {archived} 道题，其中 {cat_only} 道只做了分类、缺少对题目特点"
                "与解题思路的描述。仅仅分类只是把题目放进文件夹，不见得能更好地促成"
                "自己思维意识的形成。"
            ),
            "advice": (
                "建议督促孩子补写三句话：这道题考了什么、我当时卡在哪里、"
                "下次如何更快想到；分类保持 1~2 个即可，不必堆砌。"
            ),
            "parent_action": (
                f"近 30 天完成 {stats['recent_30d_completed']} 题，"
                f"还有 {recent_pending} 题未整理，请抓紧督促完成归档与反思。"
                if recent_pending else "请优先给已归档但缺少反思的题目补写内容。"
            ),
        }

    if stats["archive_rate"] < 35 and recent_pending >= 5:
        return {
            "level": "urgent",
            "title": "整理进度偏慢",
            "summary": (
                f"已完成 {completed} 道题，仅归档 {archived} 道（{stats['archive_rate']}%），"
                f"近 30 天有 {recent_pending} 道题尚未整理。题目做完不复盘，"
                "同类错误容易反复出现。"
            ),
            "advice": "建议固定每周一个整理时段，把当周完成题目逐题补上反思与分类。",
            "parent_action": f"请督促孩子优先处理下方「待整理」清单中的近期题目。",
        }

    return {
        "level": "good",
        "title": "逐步形成习惯",
        "summary": (
            f"已整理 {archived} 道题（占完成题目的 {stats['archive_rate']}%），"
            f"其中 {good} 道有较完整的特点描述与分类，正在形成复盘意识。"
        ),
        "advice": (
            "鼓励孩子把反思写得更具体一些：不仅要写「怎么做」，更要写「怎么想到」，"
            "并注意分类适度、准确。"
        ),
        "parent_action": (
            f"近 30 天还有 {recent_pending} 道题未归档，建议督促及时整理。"
            if recent_pending else "近期题目已整理完毕，可继续保持。"
        ),
    }


@router.get("/study-notes")
async def parent_study_notes(
    parent: ParentAccount = Depends(current_parent),
    session: AsyncSession = Depends(get_session),
):
    """孩子已完成题目列表、整理统计、整理质量评价与近期未整理督促清单。

    口径与学生端「题目分类知识库」完全一致：按洛谷 uid 跨团队汇总已完成题目，
    归档记录以 (luogu_uid, pid) 唯一，因此同一学生多团队不会重复计数。
    """
    ctx = await parent_service.child_context(session, parent)
    uid = ctx["luogu_uid"]
    member_ids = ctx["member_ids"]
    now = datetime.utcnow()
    d30_ago = now - timedelta(days=30)

    if not uid or not member_ids:
        empty_stats = {
            "completed_total": 0, "archived_total": 0, "unarchived_total": 0,
            "archive_rate": 0, "recent_30d_completed": 0, "recent_30d_archived": 0,
            "recent_30d_unarchived": 0, "good_notes": 0, "category_only": 0,
            "note_only": 0, "minimal": 0, "categories_used": 0,
        }
        return {
            "ok": True, "stats": empty_stats,
            "evaluation": _build_evaluation(empty_stats),
            "reminders": {"recent_unarchived_count": 0, "recent_unarchived": []},
            "items": [], "category_stats": [],
        }

    # 1) 已完成题目：按 pid 去重，取首次完成时间（与学生端 _available_problems 一致）
    sub_rows = (
        await session.execute(
            select(Submission.pid, Submission.submit_time)
            .where(
                Submission.member_id.in_(member_ids),
                Submission.pid != "",
                (Submission.score >= 100) | (Submission.status == 12),
            )
        )
    ).all()
    first_solved: dict[str, datetime] = {}
    for pid, t in sub_rows:
        if t and (pid not in first_solved or t < first_solved[pid]):
            first_solved[pid] = t
    for pid, _ in sub_rows:
        first_solved.setdefault(pid, now)

    problems = {
        p.pid: p
        for p in (
            await session.scalars(
                select(Problem).where(Problem.pid.in_(list(first_solved)))
            )
        ).all()
    } if first_solved else {}

    # 2) 归档与分类
    archives = (
        await session.scalars(
            select(ProblemArchive).where(ProblemArchive.luogu_uid == uid)
        )
    ).all()
    archive_by_pid = {a.pid: a for a in archives}

    categories = {
        c.id: c
        for c in (
            await session.scalars(
                select(ProblemCategory).where(ProblemCategory.luogu_uid == uid)
            )
        ).all()
    }
    links = (
        await session.execute(
            select(ProblemCategoryLink.archive_id, ProblemCategoryLink.category_id)
            .where(ProblemCategoryLink.archive_id.in_([a.id for a in archives]))
        )
    ).all() if archives else []
    cats_by_archive: dict[int, list[ProblemCategory]] = defaultdict(list)
    for aid, cid in links:
        c = categories.get(cid)
        if c is not None:
            cats_by_archive[aid].append(c)

    # 3) 代码版本（只读，最新版本在前）
    codes_by_archive: dict[int, list[dict]] = defaultdict(list)
    if archives:
        code_rows = (
            await session.scalars(
                select(ProblemArchiveCode)
                .where(ProblemArchiveCode.archive_id.in_([a.id for a in archives]))
                .order_by(
                    ProblemArchiveCode.version_no.desc(), ProblemArchiveCode.id.desc()
                )
            )
        ).all()
        for c in code_rows:
            codes_by_archive[int(c.archive_id)].append({
                "id": c.id,
                "version_no": c.version_no,
                "label": c.label or "",
                "language": c.language or "cpp",
                "code": c.code or "",
                "created_at": c.created_at.isoformat() if c.created_at else None,
            })

    items: list[dict] = []
    quality_counts: dict[str, int] = defaultdict(int)
    category_usage: dict[int, int] = defaultdict(int)
    recent_pending: list[dict] = []

    for pid, solved_at in sorted(first_solved.items(), key=lambda kv: -kv[1].timestamp()):
        p = problems.get(pid)
        a = archive_by_pid.get(pid)
        cat_objs = cats_by_archive.get(a.id, []) if a else []
        cat_names = [c.name for c in cat_objs]
        note = (a.note or "").strip() if a else ""
        if a:
            quality, quality_hint = _quality_of(note, cat_names)
            quality_counts[quality] += 1
            for c in cat_objs:
                category_usage[c.id] += 1
        else:
            quality = "unarchived"
            quality_hint = "尚未整理归档"

        d = p.difficulty if p else (a.difficulty if a else None)
        item = {
            "pid": pid,
            "title": (p.title if p else "") or (a.title if a else ""),
            "difficulty": d,
            "band": profile_service.difficulty_band(d),
            "color": profile_service.difficulty_color(d),
            "solved_at": solved_at.isoformat() if solved_at else None,
            "archived": bool(a),
            "archived_at": a.updated_at.isoformat() if a else None,
            "note": note,
            "categories": cat_names,
            "codes": codes_by_archive.get(a.id, []) if a else [],
            "quality": quality,
            "quality_label": _QUALITY_LABELS.get(quality, "待整理"),
            "quality_hint": quality_hint,
        }
        items.append(item)
        if not a and solved_at >= d30_ago:
            recent_pending.append({
                "pid": pid,
                "title": item["title"],
                "band": item["band"],
                "color": item["color"],
                "solved_at": item["solved_at"],
            })

    completed_total = len(items)
    archived_total = sum(1 for x in items if x["archived"])
    recent_items = [x for x in items if x["solved_at"] and x["solved_at"] >= d30_ago.isoformat()]
    recent_archived = sum(1 for x in recent_items if x["archived"])

    stats = {
        "completed_total": completed_total,
        "archived_total": archived_total,
        "unarchived_total": completed_total - archived_total,
        "archive_rate": round(archived_total * 100 / completed_total, 1) if completed_total else 0,
        "recent_30d_completed": len(recent_items),
        "recent_30d_archived": recent_archived,
        "recent_30d_unarchived": len(recent_pending),
        "good_notes": quality_counts.get("good", 0),
        "category_only": quality_counts.get("category_only", 0),
        "note_only": quality_counts.get("note_only", 0),
        "minimal": quality_counts.get("minimal", 0),
        "categories_used": len({c for x in items for c in x["categories"] if c != UNCATEGORIZED_NAME}),
    }

    category_stats = [
        {
            "id": cid,
            "name": c.name,
            "color": c.color,
            "icon": c.icon,
            "count": cnt,
        }
        for cid, cnt in sorted(category_usage.items(), key=lambda kv: -kv[1])
        for c in [categories.get(cid)]
        if c is not None
    ]

    return {
        "ok": True,
        "stats": stats,
        "evaluation": _build_evaluation(stats),
        "reminders": {
            "recent_unarchived_count": len(recent_pending),
            "recent_unarchived": recent_pending[:30],
        },
        "items": items[:500],
        "items_truncated": len(items) > 500,
        "category_stats": category_stats,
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

    today = datetime.now(CHINA_TZ).strftime("%Y-%m-%d")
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
        ranks = {
            "solved": solved_rank,
            "solved_month": month_rank,
            "content_score": score_rank,
            "contest_points": contest_rank,
        }

        # 写入当日排名快照（同一天多次查看只更新当日记录，不重复堆积）
        snap = await session.scalar(
            select(GroupRankSnapshot).where(
                GroupRankSnapshot.group_id == group.id,
                GroupRankSnapshot.luogu_uid == uid,
                GroupRankSnapshot.snapshot_date == today,
            )
        )
        if snap is None:
            session.add(GroupRankSnapshot(
                group_id=group.id, luogu_uid=uid, snapshot_date=today,
                solved_rank=solved_rank, month_rank=month_rank,
                content_rank=score_rank, contest_rank=contest_rank,
                member_count=total,
            ))
        else:
            snap.solved_rank = solved_rank
            snap.month_rank = month_rank
            snap.content_rank = score_rank
            snap.contest_rank = contest_rank
            snap.member_count = total
        await session.flush()

        snaps = (
            await session.scalars(
                select(GroupRankSnapshot)
                .where(
                    GroupRankSnapshot.group_id == group.id,
                    GroupRankSnapshot.luogu_uid == uid,
                )
                .order_by(GroupRankSnapshot.snapshot_date)
                .limit(60)
            )
        ).all()
        history = [
            {
                "date": s.snapshot_date,
                "solved": s.solved_rank,
                "solved_month": s.month_rank,
                "content_score": s.content_rank,
                "contest_points": s.contest_rank,
                "member_count": s.member_count,
            }
            for s in snaps
        ]
        changes = {k: None for k in ranks}
        if len(history) >= 2:
            prev, cur = history[-2], history[-1]
            for k in ranks:
                if prev[k] > 0 and cur[k] > 0:
                    changes[k] = prev[k] - cur[k]  # 正数 = 名次前进

        result.append({
            "id": group.id,
            "name": group.name,
            "description": group.description,
            "color": group.color,
            "member_count": total,
            "active_count": summary.get("active_count", 0),
            "team_count": summary.get("team_count", 0),
            "ranks": ranks,
            "changes": changes,
            "history": history,
            "snapshot_date": today,
            "my": {
                "solved_count": (self_row or {}).get("solved_count", 0),
                "month_solved_count": (self_row or {}).get("month_solved_count", 0),
                "content_score": (self_row or {}).get("content_score", 0),
                "contest_points": contest_points,
                "last_submit_at": (self_row or {}).get("last_submit_at"),
                "practice_status_label": (self_row or {}).get("practice_status_label", ""),
            },
        })

    await session.commit()
    return {"ok": True, "groups": result}
