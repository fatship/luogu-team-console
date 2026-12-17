"""学生端接口：登录、首次设置、信息维护、学习画像、完成题目月历。"""

from __future__ import annotations

import asyncio
import re
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import async_session
from ..luogu.client import LuoguClient
from ..models import Member, Problem, Student, StudentAccount, Submission
from ..services import auth as auth_service
from ..services import profile as profile_service
from ..services.clock import CHINA_TZ, to_china

router = APIRouter(prefix="/api/student", tags=["student"])

COOKIE_NAME = "student_session"

_FAILED: dict[str, list[float]] = defaultdict(list)
_MAX_FAILURES = 5
_WINDOW = 300


class StudentLoginIn(BaseModel):
    username: str
    password: str


class StudentSetupIn(BaseModel):
    old_password: str
    new_password: str = Field(min_length=6, max_length=128)
    name: Optional[str] = None
    grade: str
    class_name: str


class StudentProfileIn(BaseModel):
    name: Optional[str] = None
    grade: Optional[str] = None
    class_name: Optional[str] = None
    notes: Optional[str] = None


class StudentPasswordIn(BaseModel):
    old_password: str
    new_password: str = Field(min_length=6, max_length=128)


async def get_session() -> AsyncSession:
    async with async_session() as session:
        yield session


async def current_account(
    request: Request, session: AsyncSession = Depends(get_session)
) -> StudentAccount:
    account = await auth_service.get_student_session_account(
        session, request.cookies.get(COOKIE_NAME)
    )
    if account is None:
        raise HTTPException(status_code=401, detail="学生登录已失效，请重新登录")
    return account


async def _student_of(session: AsyncSession, account: StudentAccount) -> Student:
    student = await session.scalar(select(Student).where(Student.id == account.student_id))
    if student is None:
        raise HTTPException(status_code=404, detail="学生档案不存在，请联系管理员")
    return student


def _needs_setup(account: StudentAccount) -> bool:
    return account.must_change_password or not account.profile_completed


def _check_attempts(key: str) -> None:
    now = time.time()
    recent = [t for t in _FAILED[key] if now - t < _WINDOW]
    _FAILED[key] = recent
    if len(recent) >= _MAX_FAILURES:
        raise HTTPException(status_code=429, detail="尝试次数过多，请 5 分钟后再试")


@router.post("/login")
async def student_login(
    payload: StudentLoginIn,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
):
    username = payload.username.strip()
    key = f"{request.client.host if request.client else 'unknown'}:{username.lower()}"
    _check_attempts(key)

    if await auth_service.is_admin_username(session, username):
        raise HTTPException(status_code=400, detail="管理员账号请使用管理员登录入口")

    account = await auth_service.ensure_student_account(session, username)
    valid = bool(
        account
        and auth_service.verify_password(
            payload.password, account.password_hash, account.salt
        )
    )
    if not valid:
        _FAILED[key].append(time.time())
        raise HTTPException(status_code=401, detail="账号或密码错误")

    _FAILED.pop(key, None)
    token = await auth_service.create_student_session(session, account.id)
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=auth_service.SESSION_HOURS * 3600,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return {
        "ok": True,
        "username": account.username,
        "needs_setup": _needs_setup(account),
        "message": "登录成功",
    }


@router.post("/logout")
async def student_logout(
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
):
    await auth_service.delete_student_session(
        session, request.cookies.get(COOKIE_NAME)
    )
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"ok": True, "message": "已退出登录"}


@router.get("/me")
async def student_me(
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    student = await _student_of(session, account)
    return {
        "ok": True,
        "username": account.username,
        "needs_setup": _needs_setup(account),
        "student": {
            "id": student.id,
            "name": student.name,
            "grade": student.grade,
            "class_name": student.class_name,
            "luogu_name": student.luogu_name,
            "notes": student.notes,
        },
    }


@router.post("/setup")
async def student_setup(
    payload: StudentSetupIn,
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    """首次登录：修改密码 + 确认班级状态。"""
    if not auth_service.verify_password(
        payload.old_password, account.password_hash, account.salt
    ):
        raise HTTPException(status_code=400, detail="当前密码不正确")
    if payload.old_password == payload.new_password:
        raise HTTPException(status_code=400, detail="新密码不能与当前密码相同")
    grade = (payload.grade or "").strip()
    cls = (payload.class_name or "").strip()
    if not grade or grade == "待确定":
        raise HTTPException(status_code=400, detail="请选择年级")
    if not cls or cls == "待确定":
        raise HTTPException(status_code=400, detail="请填写班级")

    student = await _student_of(session, account)
    student.name = (payload.name or "").strip() or student.name
    student.grade = grade
    student.class_name = cls if cls.endswith("班") else cls + "班"
    student.manual_edited = True

    await auth_service.change_student_password(session, account, payload.new_password)
    account.must_change_password = False
    account.profile_completed = True
    await session.commit()
    return {"ok": True, "message": "设置完成，欢迎使用学生中心"}


@router.get("/profile")
async def student_profile(
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    student = await _student_of(session, account)
    member = await session.scalar(select(Member).where(Member.id == student.member_id))
    profile = await profile_service.build_profile(session, member) if member else {}

    now = datetime.utcnow()
    month_start = datetime.now(CHINA_TZ).replace(
        day=1, hour=0, minute=0, second=0, microsecond=0
    ).astimezone(timezone.utc).replace(tzinfo=None)
    from sqlalchemy import func

    counts = {}
    for label, since in (
        ("solved_month", month_start),
        ("solved_30d", now - timedelta(days=30)),
        ("solved_180d", now - timedelta(days=180)),
    ):
        counts[label] = int(
            await session.scalar(
                select(func.count(func.distinct(Submission.pid))).where(
                    Submission.member_id == student.member_id,
                    Submission.submit_time >= since,
                    Submission.pid != "",
                    (Submission.score >= 100) | (Submission.status == 12),
                )
            )
            or 0
        )

    return {
        "ok": True,
        "student": {
            "id": student.id,
            "name": student.name,
            "grade": student.grade,
            "class_name": student.class_name,
            "luogu_name": student.luogu_name,
            "notes": student.notes,
        },
        "profile": profile,
        "counts": counts,
    }


@router.put("/profile")
async def update_student_profile(
    payload: StudentProfileIn,
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    student = await _student_of(session, account)
    if payload.name is not None:
        student.name = payload.name.strip() or student.name
    if payload.grade is not None:
        student.grade = payload.grade
    if payload.class_name is not None:
        cls = payload.class_name.strip()
        if not cls or cls == "待确定":
            student.class_name = "待确定"
        else:
            student.class_name = cls if cls.endswith("班") else cls + "班"
    if payload.notes is not None:
        student.notes = payload.notes
    student.manual_edited = True
    await session.commit()
    return {"ok": True, "message": "个人信息已更新"}


@router.post("/change-password")
async def student_change_password(
    payload: StudentPasswordIn,
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    if not auth_service.verify_password(
        payload.old_password, account.password_hash, account.salt
    ):
        raise HTTPException(status_code=400, detail="当前密码不正确")
    if payload.old_password == payload.new_password:
        raise HTTPException(status_code=400, detail="新密码不能与当前密码相同")
    await auth_service.change_student_password(session, account, payload.new_password)
    return {"ok": True, "message": "密码已修改"}


def _month_range(month: str) -> tuple[str, datetime, datetime]:
    """把 YYYY-MM 转成北京时间自然月对应的 UTC 起止时间。"""
    if not month:
        month = datetime.now(CHINA_TZ).strftime("%Y-%m")
    if not re.fullmatch(r"\d{4}-\d{2}", month) or not 1 <= int(month[5:]) <= 12:
        raise HTTPException(status_code=400, detail="月份格式应为 YYYY-MM")
    year, mon = int(month[:4]), int(month[5:])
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
async def student_completed(
    month: str = "",
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    """按月返回完成题目月历：每天的题目编号、难度、标题。"""
    month, start, end = _month_range(month)

    student = await _student_of(session, account)
    rows = (
        await session.execute(
            select(Submission, Problem)
            # 用题号关联：部分历史提交没有写入 problem_id 外键
            .outerjoin(Problem, Problem.pid == Submission.pid)
            .where(
                Submission.member_id == student.member_id,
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
        difficulty = problem.difficulty if problem else None
        item = days[day].get(sub.pid)
        if item is None or sub.score > item["score"]:
            days[day][sub.pid] = {
                "pid": sub.pid,
                "title": problem.title if problem else "",
                "difficulty": difficulty,
                "band": profile_service.difficulty_band(difficulty),
                "color": profile_service.difficulty_color(difficulty),
                "score": sub.score,
            }

    result = {
        day: sorted(
            items.values(),
            key=lambda x: (-(x["difficulty"] if x["difficulty"] is not None else -1), x["pid"]),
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
async def fetch_completed_difficulty(
    month: str = "",
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    """补全当月完成题目的难度：本地缺失时从洛谷题目详情接口拉取并入库。"""
    month, start, end = _month_range(month)
    student = await _student_of(session, account)
    pids = [
        r[0]
        for r in (
            await session.execute(
                select(Submission.pid)
                .where(
                    Submission.member_id == student.member_id,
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
        return {"ok": True, "month": month, "total": 0, "fetched": 0, "missing": 0}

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
        client = LuoguClient()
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
    return {
        "ok": True,
        "month": month,
        "total": len(pids),
        "fetched": fetched,
        "missing": still_missing,
    }
