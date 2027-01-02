"""学生端接口：登录、首次设置、信息维护、学习画像、完成题目月历、竞赛奖项。"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import time
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import async_session
from ..models import (
    Award,
    LuoguBankProblem,
    LuoguBankProblemTag,
    LuoguBankTag,
    LuoguContestAward,
    Member,
    Problem,
    ProblemArchive,
    ProblemArchiveCode,
    ProblemCategory,
    ProblemCategoryLink,
    ParentAccount,
    Student,
    StudentAccount,
    Submission,
)
from ..services import algorithm_tree as algorithm_tree_service
from ..services import awards as award_service
from ..services import auth as auth_service
from ..services import content_score as content_score_service
from ..services import grade as grade_service
from ..services import luogu_credentials as credential_service
from ..services import luogu_contests as luogu_contest_service
from ..services import parents as parent_service
from ..services import profile as profile_service
from ..services import sync as sync_service
from ..services.clock import CHINA_TZ, to_china

router = APIRouter(prefix="/api/student", tags=["student"])

COOKIE_NAME = "student_session"

_FAILED: dict[str, list[float]] = defaultdict(list)
_MAX_FAILURES = 5
_WINDOW = 300

# 题目分类预置模板：学生可一键启用，之后改名/改色/删除均可。
UNCATEGORIZED_NAME = "未分类"

CATEGORY_TEMPLATES = [
    # 语法类（参考洛谷题单 #100 ~ #105）
    {"name": "顺序结构", "icon": "➡️", "color": "#64748b", "group": "语法类"},
    {"name": "分支结构", "icon": "🌿", "color": "#16a34a", "group": "语法类"},
    {"name": "循环结构", "icon": "🔄", "color": "#9333ea", "group": "语法类"},
    {"name": "数组", "icon": "▦", "color": "#0284c7", "group": "语法类"},
    {"name": "多维数组", "icon": "🔲", "color": "#0369a1", "group": "语法类"},
    {"name": "字符串", "icon": "🔤", "color": "#ec4899", "group": "语法类"},
    {"name": "函数", "icon": "🧩", "color": "#0ea5e9", "group": "语法类"},
    {"name": "结构体", "icon": "🏗️", "color": "#0284c7", "group": "语法类"},
    # 基础算法类（参考洛谷题单 #106 ~ #117、#200 ~ #225）
    {"name": "模拟算法", "icon": "🧮", "color": "#ea580c", "group": "基础算法类"},
    {"name": "高精度算法", "icon": "🔢", "color": "#dc2626", "group": "基础算法类"},
    {"name": "排序", "icon": "🔀", "color": "#0891b2", "group": "基础算法类"},
    {"name": "暴力枚举", "icon": "💥", "color": "#f97316", "group": "基础算法类"},
    {"name": "递推算法", "icon": "🔁", "color": "#3b82f6", "group": "基础算法类"},
    {"name": "递归算法", "icon": "↩️", "color": "#4f46e5", "group": "基础算法类"},
    {"name": "贪心", "icon": "🎯", "color": "#059669", "group": "基础算法类"},
    {"name": "二分查找与二分答案", "icon": "✂️", "color": "#0d9488", "group": "基础算法类"},
    {"name": "搜索", "icon": "🔍", "color": "#4f46e5", "group": "基础算法类"},
    {"name": "深度优先搜索", "icon": "🧭", "color": "#4f46e5", "group": "基础算法类"},
    {"name": "广度优先搜索", "icon": "🌊", "color": "#0891b2", "group": "基础算法类"},
    {"name": "搜索与回溯", "icon": "↩️", "color": "#7c3aed", "group": "基础算法类"},
    {"name": "线性表", "icon": "📋", "color": "#64748b", "group": "基础数据结构类"},
    {"name": "动态数组", "icon": "🔄", "color": "#0ea5e9", "group": "基础数据结构类"},
    {"name": "栈", "icon": "📚", "color": "#dc2626", "group": "基础数据结构类"},
    {"name": "队列", "icon": "🚶", "color": "#0891b2", "group": "基础数据结构类"},
    {"name": "优先队列", "icon": "⭐", "color": "#d97706", "group": "基础数据结构类"},
    {"name": "二叉树", "icon": "🌳", "color": "#15803d", "group": "基础数据结构类"},
    {"name": "集合", "icon": "🧺", "color": "#ca8a04", "group": "基础数据结构类"},
    {"name": "基础图结构", "icon": "🕸️", "color": "#7c3aed", "group": "基础数据结构类"},
    {"name": "基础数学问题", "icon": "🔢", "color": "#d97706", "group": "基础算法类"},
    {"name": "前缀和", "icon": "➕", "color": "#2563eb", "group": "基础数据结构类"},
    {"name": "差分", "icon": "➖", "color": "#0891b2", "group": "基础数据结构类"},
    {"name": "离散化", "icon": "🔀", "color": "#6366f1", "group": "基础算法类"},
    {"name": "常见优化技巧", "icon": "⚡", "color": "#eab308", "group": "基础算法类"},
    {"name": "分治算法", "icon": "✂️", "color": "#6366f1", "group": "基础算法类"},
    {"name": "倍增算法", "icon": "⚡", "color": "#7c3aed", "group": "基础数据结构类"},
    {"name": "高级字符串算法", "icon": "🔤", "color": "#db2777", "group": "基础算法类"},
    {"name": "进阶搜索", "icon": "🔎", "color": "#4338ca", "group": "基础算法类"},
    {"name": "二叉堆", "icon": "🌲", "color": "#0f766e", "group": "基础数据结构类"},
    {"name": "树状数组", "icon": "📊", "color": "#0d9488", "group": "基础数据结构类"},
    {"name": "线段树", "icon": "📈", "color": "#0d9488", "group": "基础数据结构类"},
    {"name": "基础树形结构", "icon": "🌳", "color": "#166534", "group": "基础数据结构类"},
    {"name": "最短路", "icon": "🛣️", "color": "#2563eb", "group": "基础算法类"},
    {"name": "最小生成树", "icon": "🌐", "color": "#7c3aed", "group": "基础算法类"},
    {"name": "连通性问题", "icon": "🔗", "color": "#9333ea", "group": "基础算法类"},
    {"name": "基础动态规划", "icon": "🧠", "color": "#3b82f6", "group": "基础算法类"},
    {"name": "线性状态动态规划", "icon": "🧠", "color": "#2563eb", "group": "基础算法类"},
    {"name": "区间与环形动态规划", "icon": "🔄", "color": "#4f46e5", "group": "基础算法类"},
    {"name": "树与图上的动态规划", "icon": "🌳", "color": "#15803d", "group": "基础算法类"},
    {"name": "状态压缩动态规划", "icon": "🗜️", "color": "#7c3aed", "group": "基础算法类"},
    {"name": "进阶数论", "icon": "➗", "color": "#d97706", "group": "基础算法类"},
    {"name": "组合数学与计数", "icon": "🔢", "color": "#ca8a04", "group": "基础算法类"},
    {"name": "概率与统计", "icon": "🎲", "color": "#eab308", "group": "基础算法类"},
    {"name": "基础线性代数", "icon": "➗", "color": "#64748b", "group": "基础算法类"},
    {"name": "线段树的进阶用法", "icon": "📈", "color": "#0f766e", "group": "基础算法类"},
    {"name": "动态规划的设计与优化", "icon": "🧠", "color": "#1d4ed8", "group": "基础算法类"},
    # 来源分类：GESP 1~8 级
    {"name": "GESP 一级", "icon": "🎓", "color": "#94a3b8", "group": "来源分类"},
    {"name": "GESP 二级", "icon": "🎓", "color": "#38bdf8", "group": "来源分类"},
    {"name": "GESP 三级", "icon": "🎓", "color": "#0ea5e9", "group": "来源分类"},
    {"name": "GESP 四级", "icon": "🎓", "color": "#0284c7", "group": "来源分类"},
    {"name": "GESP 五级", "icon": "🎓", "color": "#2563eb", "group": "来源分类"},
    {"name": "GESP 六级", "icon": "🎓", "color": "#4f46e5", "group": "来源分类"},
    {"name": "GESP 七级", "icon": "🎓", "color": "#7c3aed", "group": "来源分类"},
    {"name": "GESP 八级", "icon": "🎓", "color": "#9333ea", "group": "来源分类"},
    # 来源分类：竞赛与平台
    {"name": "NOIP提高组", "icon": "🏆", "color": "#dc2626", "group": "来源分类"},
    {"name": "NOIP普及组", "icon": "🥇", "color": "#ea580c", "group": "来源分类"},
    {"name": "NOIP", "icon": "🏅", "color": "#d97706", "group": "来源分类"},
    {"name": "省选", "icon": "🎖️", "color": "#b91c1c", "group": "来源分类"},
    {"name": "CSP-J", "icon": "🥉", "color": "#0891b2", "group": "来源分类"},
    {"name": "CSP-S", "icon": "🥈", "color": "#0369a1", "group": "来源分类"},
    {"name": "APIO", "icon": "🌏", "color": "#7c3aed", "group": "来源分类"},
    {"name": "AtCoder", "icon": "🔴", "color": "#ef4444", "group": "来源分类"},
    {"name": "CodeForce", "icon": "🔵", "color": "#2563eb", "group": "来源分类"},
    {"name": "USACO", "icon": "🐮", "color": "#059669", "group": "来源分类"},
]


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


async def _uid_of(session: AsyncSession, account: StudentAccount) -> int:
    """学生账号的唯一身份是洛谷 uid，兼容尚未迁移的旧账号。"""
    uid = int(getattr(account, "luogu_uid", 0) or 0)
    if uid:
        return uid
    student = await session.get(Student, account.student_id)
    return int(student.luogu_uid or 0) if student else 0


async def _student_of(session: AsyncSession, account: StudentAccount) -> Student:
    """取该 uid 的代表档案（展示用）；成果类数据一律按 uid 查询。"""
    uid = await _uid_of(session, account)
    if uid:
        rows = (
            await session.scalars(
                select(Student).where(
                    Student.luogu_uid == uid,
                    Student.left_team.is_(False),
                    Student.graduated.is_(False),
                )
            )
        ).all()
        if rows:
            return min(rows, key=lambda s: s.id)
    student = await session.scalar(select(Student).where(Student.id == account.student_id))
    if student is None:
        raise HTTPException(status_code=404, detail="学生档案不存在，请联系管理员")
    return student


def _needs_setup(account: StudentAccount) -> bool:
    return account.must_change_password or not account.profile_completed


# ---------- 学生展示照片 ----------
PHOTO_DIR = Path(__file__).resolve().parent.parent / "static" / "uploads" / "photos"
PHOTO_URL_PREFIX = "/assets/"
PHOTO_REL_PREFIX = "uploads/photos/"
_ALLOWED_PHOTO_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
_MAX_PHOTO_BYTES = 5 * 1024 * 1024


def _photo_url(relative: str) -> str:
    """把库内相对路径转成静态访问 URL，非法路径直接忽略。"""
    if relative and relative.startswith(PHOTO_REL_PREFIX):
        return PHOTO_URL_PREFIX + relative
    return ""


def _remove_photo(relative: str) -> None:
    if not relative or not relative.startswith(PHOTO_REL_PREFIX):
        return
    name = Path(relative).name
    if not name or Path(relative).parent != Path(PHOTO_REL_PREFIX.rstrip("/")):
        return
    try:
        (PHOTO_DIR / name).unlink(missing_ok=True)
    except OSError:
        pass


async def _save_photo(upload: UploadFile) -> str:
    if not upload.filename:
        raise HTTPException(status_code=400, detail="请选择照片文件")
    ext = Path(upload.filename).suffix.lower()
    if ext not in _ALLOWED_PHOTO_EXT:
        raise HTTPException(status_code=400, detail="照片仅支持 jpg / png / webp / gif")
    data = await upload.read()
    if not data:
        raise HTTPException(status_code=400, detail="照片文件为空")
    if len(data) > _MAX_PHOTO_BYTES:
        raise HTTPException(status_code=400, detail="照片不能超过 5MB")
    PHOTO_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}{ext}"
    (PHOTO_DIR / name).write_bytes(data)
    return f"{PHOTO_REL_PREFIX}{name}"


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
    if await auth_service.is_student_login_suspended(session, account):
        raise HTTPException(status_code=403, detail=auth_service.SUSPENDED_LOGIN_MESSAGE)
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


# ---------- 学生 / 家长统一登录 ----------
user_router = APIRouter(prefix="/api/user", tags=["user"])


@user_router.post("/login")
async def unified_user_login(
    payload: StudentLoginIn,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
):
    """统一登录：先匹配学生账号，再匹配家长账号，最后校验密码。

    账号注册时已保证学生账号与家长账号互不重名；两类账号均不存在时提示「账号不存在」。
    失败次数限制与错误提示沿用原学生 / 家长登录逻辑。
    """
    from .parent import COOKIE_NAME as PARENT_COOKIE

    username = payload.username.strip()
    key = f"{request.client.host if request.client else 'unknown'}:{username.lower()}"
    _check_attempts(key)

    if await auth_service.is_admin_username(session, username):
        raise HTTPException(status_code=400, detail="管理员账号请使用管理员登录入口")

    # 1) 学生账号（首次用洛谷用户名登录可自动建号；与家长账号重名时不自动建号）
    account = await auth_service.get_student_account(session, username)
    if account is None:
        account = await auth_service.ensure_student_account(session, username)
    if account is not None:
        if not auth_service.verify_password(
            payload.password, account.password_hash, account.salt
        ):
            _FAILED[key].append(time.time())
            raise HTTPException(status_code=401, detail="账号或密码错误")
        _FAILED.pop(key, None)
        if await auth_service.is_student_login_suspended(session, account):
            raise HTTPException(
                status_code=403, detail=auth_service.SUSPENDED_LOGIN_MESSAGE
            )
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
            "role": "student",
            "username": account.username,
            "needs_setup": _needs_setup(account),
            "message": "登录成功",
        }

    # 2) 家长账号
    parent = await parent_service.get_parent_by_username(session, username)
    if parent is not None:
        if auth_service.verify_password(
            payload.password, parent.password_hash, parent.salt
        ):
            _FAILED.pop(key, None)
            if await auth_service.is_parent_login_suspended(session, parent):
                raise HTTPException(
                    status_code=403, detail=auth_service.SUSPENDED_LOGIN_MESSAGE
                )
            token = await parent_service.create_session(session, parent.id)
            response.set_cookie(
                PARENT_COOKIE,
                token,
                max_age=parent_service.SESSION_HOURS * 3600,
                httponly=True,
                samesite="lax",
                path="/",
            )
            return {
                "ok": True,
                "role": "parent",
                "username": parent.username,
                "needs_setup": False,
                "message": f"欢迎，{parent.display_name or parent.username}",
            }
        _FAILED[key].append(time.time())
        raise HTTPException(status_code=401, detail="家长账号或密码错误")

    # 3) 两类账号均不存在
    _FAILED[key].append(time.time())
    raise HTTPException(status_code=401, detail="账号不存在")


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
            "photo": _photo_url(student.photo),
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
    uid = await _uid_of(session, account)
    name = (payload.name or "").strip() or student.name
    class_name = grade_service.canonical_class(cls if cls.endswith("班") else cls + "班")
    # 姓名/年级/班级属于"人"，同一 uid 的所有团队档案同步更新。
    students = (
        (await session.scalars(select(Student).where(Student.luogu_uid == uid))).all()
        if uid else [student]
    )
    for s in students:
        s.name = name
        s.grade = grade
        s.class_name = class_name
        s.manual_edited = True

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
            "photo": _photo_url(student.photo),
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
    uid = await _uid_of(session, account)
    students = (
        (await session.scalars(select(Student).where(Student.luogu_uid == uid))).all()
        if uid else [student]
    )
    for s in students:
        if payload.name is not None:
            s.name = payload.name.strip() or s.name
        if payload.grade is not None:
            s.grade = payload.grade
        if payload.class_name is not None:
            cls = payload.class_name.strip()
            s.class_name = grade_service.canonical_class(
                "待确定" if not cls or cls == "待确定"
                else (cls if cls.endswith("班") else cls + "班")
            )
        if payload.notes is not None:
            s.notes = payload.notes
        s.manual_edited = True
    await session.commit()
    return {"ok": True, "message": "个人信息已更新"}


@router.post("/photo")
async def upload_student_photo(
    photo: UploadFile = File(...),
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    """上传学生展示照片，按洛谷 uid 同步到该生所有团队档案。"""
    student = await _student_of(session, account)
    uid = await _uid_of(session, account)
    students = (
        (await session.scalars(select(Student).where(Student.luogu_uid == uid))).all()
        if uid else [student]
    )
    old_photos = {s.photo for s in students if s.photo}
    relative = await _save_photo(photo)
    for s in students:
        s.photo = relative
    await session.commit()
    for old in old_photos:
        if old != relative:
            _remove_photo(old)
    return {"ok": True, "message": "展示照片已更新", "photo": _photo_url(relative)}


@router.delete("/photo")
async def delete_student_photo(
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    """移除学生展示照片。"""
    student = await _student_of(session, account)
    uid = await _uid_of(session, account)
    students = (
        (await session.scalars(select(Student).where(Student.luogu_uid == uid))).all()
        if uid else [student]
    )
    old_photos = {s.photo for s in students if s.photo}
    for s in students:
        s.photo = ""
    await session.commit()
    for old in old_photos:
        _remove_photo(old)
    return {"ok": True, "message": "展示照片已移除", "photo": ""}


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
    res = await profile_service.ensure_completed_difficulty(
        session, [student.member_id], start, end, int(student.luogu_uid or 0)
    )
    return {"ok": True, "month": month, **res}


# ---------- 竞赛奖项 ----------
CERT_DIR = Path(__file__).resolve().parent.parent / "static" / "uploads" / "certificates"
# 库内 certificate 存的是相对路径 uploads/certificates/<name>，
# 静态目录挂在 /assets，因此这里只需拼 /assets/，避免路径重复导致 404。
CERT_URL_PREFIX = "/assets/"
_ALLOWED_CERT_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
_MAX_CERT_BYTES = 5 * 1024 * 1024


def _award_dict(a: Award) -> dict:
    return {
        "id": a.id,
        "student_id": a.student_id,
        "title": a.title,
        "activity": a.activity,
        "award_key": a.award_key,
        "custom_name": a.custom_name,
        "custom_award": a.custom_award,
        "award_label": a.award_label,
        # v0.19.0：荣誉证书画廊共用的分类与评级展示字段
        "activity_label": (
            a.custom_name
            if a.activity == award_service.OTHER_KEY and a.custom_name
            else award_service.activity_label(a.activity)
        ),
        "category_key": award_service.certificate_category(
            activity=a.activity, level=a.level
        )[0],
        "category_label": award_service.certificate_category(
            activity=a.activity, level=a.level
        )[1],
        "rating_label": award_service.rating_label(a.level, a.stars),
        "level": a.level,
        "stars": a.stars,
        "claimed_level": a.claimed_level,
        "award_date": a.award_date,
        "certificate": (CERT_URL_PREFIX + a.certificate) if a.certificate else "",
        "certificate_original": a.certificate_original or "",
        "second_round_confirmed": bool(a.second_round_confirmed),
        "second_round_verified": bool(a.second_round_verified),
        "first_round_hints": award_service.first_round_hints(
            a.activity, a.note, a.certificate_original
        ),
        "note": a.note,
        "status": a.status,
        "review_note": a.review_note,
        "reviewed_by": a.reviewed_by,
        "reviewed_at": a.reviewed_at.isoformat() if a.reviewed_at else None,
        "created_at": a.created_at.isoformat() if a.created_at else None,
    }


def _check_level(level: str) -> str:
    level = (level or "").strip()
    if level not in Award.LEVEL_ORDER:
        raise HTTPException(status_code=400, detail="奖项等级无效")
    return level


def _check_award_date(value: str) -> str:
    value = (value or "").strip()
    if value and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise HTTPException(status_code=400, detail="获奖日期格式应为 YYYY-MM-DD")
    return value


async def _save_certificate(upload: UploadFile | None) -> tuple[str, str]:
    """保存证书图片，返回（库内相对路径, 上传原文件名）。"""
    if not upload or not upload.filename:
        return "", ""
    original = Path(upload.filename).name[:200]
    ext = Path(upload.filename).suffix.lower()
    if ext not in _ALLOWED_CERT_EXT:
        raise HTTPException(status_code=400, detail="证书图片仅支持 jpg / png / webp / gif")
    data = await upload.read()
    if not data:
        return "", ""
    if len(data) > _MAX_CERT_BYTES:
        raise HTTPException(status_code=400, detail="证书图片不能超过 5MB")
    CERT_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}{ext}"
    (CERT_DIR / name).write_bytes(data)
    return f"uploads/certificates/{name}", original


def _remove_certificate(relative: str) -> None:
    if not relative:
        return
    path = Path(__file__).resolve().parent.parent / "static" / relative
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


@router.get("/awards/options")
async def award_options():
    """竞赛活动与奖项下拉选项（官方活动自动评级，其他竞赛由管理员定级）。"""
    return {
        "ok": True,
        "competitions": award_service.COMPETITIONS,
        "other_key": award_service.OTHER_KEY,
        "other_awards": award_service.OTHER_AWARD_OPTIONS,
        "levels": [
            {"key": lv, "label": award_service.LEVEL_LABEL[lv], "stars": [1, 2, 3]}
            for lv in award_service.LEVELS
        ],
    }


@router.get("/awards")
async def list_my_awards(
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    uid = await _uid_of(session, account)
    rows = (
        await session.scalars(
            select(Award)
            .where(Award.luogu_uid == uid)
            .order_by(Award.award_date.desc(), Award.id.desc())
        )
    ).all() if uid else []
    approved = [a for a in rows if a.status == Award.STATUS_APPROVED]
    best = None
    if approved:
        # 按「奖牌档位 × 3 + 星级」取最强，兼容早期没有星级的数据
        best = max(approved, key=lambda a: award_service.level_rank(a.level, a.stars))
    return {
        "ok": True,
        "items": [_award_dict(a) for a in rows],
        "summary": {
            "approved_count": len(approved),
            "pending_count": sum(1 for a in rows if a.status == Award.STATUS_PENDING),
            "rejected_count": sum(1 for a in rows if a.status == Award.STATUS_REJECTED),
            "highest_level": best.level if best else "",
        },
    }


def _resolve_award_fields(
    activity: str,
    award_key: str,
    custom_name: str,
    custom_award: str,
) -> dict:
    """官方活动按活动+奖项自动定级；其他竞赛由管理员审批时定级。"""
    activity = (activity or "").strip()
    custom_name = (custom_name or "").strip()
    custom_award = (custom_award or "").strip()
    if not activity:
        raise HTTPException(status_code=400, detail="请选择竞赛活动")
    if activity == award_service.OTHER_KEY:
        if not custom_name:
            raise HTTPException(status_code=400, detail="请填写竞赛名称")
        if not custom_award:
            raise HTTPException(status_code=400, detail="请填写奖项名称")
        return {
            "activity": activity,
            "award_key": "",
            "custom_name": custom_name,
            "custom_award": custom_award,
            "title": custom_name,
            "award_label": custom_award,
            "level": "",  # 待管理员定级
            "stars": 0,
        }
    comp = award_service.COMPETITION_MAP.get(activity)
    if comp is None:
        raise HTTPException(status_code=400, detail="竞赛活动无效")
    level, stars = award_service.lookup_rating(activity, award_key)
    if not level:
        raise HTTPException(status_code=400, detail="请选择有效的奖项")
    label = f"{comp['label']} {award_service.award_label(activity, award_key)}"
    return {
        "activity": activity,
        "award_key": award_key,
        "custom_name": "",
        "custom_award": "",
        "title": comp["label"],
        "award_label": label,
        "level": level,
        "stars": stars,
    }


async def _apply_award_fields(award: Award, fields: dict) -> None:
    award.activity = fields["activity"]
    award.award_key = fields["award_key"]
    award.custom_name = fields["custom_name"]
    award.custom_award = fields["custom_award"]
    award.title = fields["title"]
    award.award_label = fields["award_label"]
    award.level = fields["level"]
    award.stars = fields["stars"]
    award.claimed_level = fields["level"] or "bronze"


@router.post("/awards")
async def create_my_award(
    activity: str = Form(""),
    award_key: str = Form(""),
    custom_name: str = Form(""),
    custom_award: str = Form(""),
    award_date: str = Form(""),
    note: str = Form(""),
    certificate: UploadFile | None = File(None),
    second_round_confirmed: str = Form(""),
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    student = await _student_of(session, account)
    uid = await _uid_of(session, account)
    fields = _resolve_award_fields(activity, award_key, custom_name, custom_award)
    confirmed = str(second_round_confirmed or "").lower() in ("1", "true", "on", "yes")
    if award_service.is_csp_round_activity(fields["activity"]) and not confirmed:
        raise HTTPException(
            status_code=400,
            detail="CSP-J / CSP-S 只认可第二轮（上机认证）成绩，请勾选确认证书为第二轮成绩",
        )
    cert, cert_original = await _save_certificate(certificate)
    if not cert:
        raise HTTPException(status_code=400, detail="请上传证书图片")
    award = Award(
        student_id=student.id,
        luogu_uid=uid,
        award_date=_check_award_date(award_date),
        note=(note or "").strip(),
        certificate=cert,
        certificate_original=cert_original,
        second_round_confirmed=confirmed,
        status=Award.STATUS_PENDING,
    )
    await _apply_award_fields(award, fields)
    session.add(award)
    await session.commit()
    return {"ok": True, "message": "奖项已提交，请等待管理员审批"}


@router.put("/awards/{award_id}")
async def update_my_award(
    award_id: int,
    activity: str = Form(""),
    award_key: str = Form(""),
    custom_name: str = Form(""),
    custom_award: str = Form(""),
    award_date: str = Form(""),
    note: str = Form(""),
    certificate: UploadFile | None = File(None),
    second_round_confirmed: str = Form(""),
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    uid = await _uid_of(session, account)
    award = await session.scalar(
        select(Award).where(Award.id == award_id, Award.luogu_uid == uid)
    )
    if award is None:
        raise HTTPException(status_code=404, detail="奖项不存在")
    if award.status == Award.STATUS_APPROVED:
        raise HTTPException(status_code=400, detail="已通过的奖项不能自行修改，请联系管理员")
    fields = _resolve_award_fields(activity, award_key, custom_name, custom_award)
    confirmed = str(second_round_confirmed or "").lower() in ("1", "true", "on", "yes")
    if award_service.is_csp_round_activity(fields["activity"]) and not confirmed:
        raise HTTPException(
            status_code=400,
            detail="CSP-J / CSP-S 只认可第二轮（上机认证）成绩，请勾选确认证书为第二轮成绩",
        )
    new_cert, new_cert_original = await _save_certificate(certificate)
    if not new_cert and not award.certificate:
        raise HTTPException(status_code=400, detail="请上传证书图片")
    if new_cert:
        _remove_certificate(award.certificate)
        award.certificate = new_cert
        award.certificate_original = new_cert_original
    award.second_round_confirmed = confirmed
    award.second_round_verified = False
    await _apply_award_fields(award, fields)
    award.award_date = _check_award_date(award_date)
    award.note = (note or "").strip()
    award.status = Award.STATUS_PENDING  # 修改后重新进入审批
    award.review_note = ""
    await session.commit()
    return {"ok": True, "message": "已保存，重新提交审批"}


@router.delete("/awards/{award_id}")
async def delete_my_award(
    award_id: int,
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    uid = await _uid_of(session, account)
    award = await session.scalar(
        select(Award).where(Award.id == award_id, Award.luogu_uid == uid)
    )
    if award is None:
        raise HTTPException(status_code=404, detail="奖项不存在")
    if award.status == Award.STATUS_APPROVED:
        raise HTTPException(status_code=400, detail="已通过的奖项不能自行删除，请联系管理员")
    cert = award.certificate
    await session.delete(award)
    await session.commit()
    _remove_certificate(cert)
    return {"ok": True, "message": "奖项已删除"}


# ---------- 内容评分与洛谷公开赛 ----------

_LUOGU_SYNC_COOLDOWN = 600  # 同一学生 10 分钟内只允许手动刷新一次
_LAST_LUOGU_SYNC: dict[int, float] = {}


@router.get("/content-score")
async def get_content_score(
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    """内容评分总分、分项与明细（证书 / 组内比赛 / 洛谷公开赛）。"""
    student = await _student_of(session, account)
    return {"ok": True, **await content_score_service.student_content_score(session, student)}


@router.get("/luogu-contests")
async def list_luogu_contests(
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    """洛谷官方公开赛自动记录，无需审批。"""
    uid = await _uid_of(session, account)
    rows = (
        await session.scalars(
            select(LuoguContestAward)
            .where(LuoguContestAward.luogu_uid == uid)
            .order_by(LuoguContestAward.contest_date.desc(), LuoguContestAward.id.desc())
        )
    ).all() if uid else []
    return {
        "ok": True,
        "items": [
            {
                "id": a.id,
                "contest_id": a.contest_id,
                "contest_name": a.contest_name,
                "division": a.division,
                "rank": a.rank,
                "participant_count": a.participant_count,
                "score": a.score,
                "contest_date": a.contest_date,
                "level": a.level,
                "stars": a.stars,
                "content_score": a.content_score,
            }
            for a in rows
        ],
    }


@router.post("/luogu-contests/sync")
async def sync_luogu_contests(
    months: int = 0,
    scope: str = "",
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    """刷新我的洛谷公开赛成绩（低频，10 分钟冷却）。

    默认 scope=incremental（近 30 天增量，已有名次自动跳过）；
    也保留 month/quarter/year/3years 与 months=1/3/12/36 供历史回补。
    """
    student = await _student_of(session, account)
    uid = await _uid_of(session, account)
    now = time.time()
    last = _LAST_LUOGU_SYNC.get(uid, 0)
    if now - last < _LUOGU_SYNC_COOLDOWN:
        wait = int(_LUOGU_SYNC_COOLDOWN - (now - last))
        raise HTTPException(status_code=429, detail=f"请 {wait} 秒后再刷新")
    _LAST_LUOGU_SYNC[uid] = now
    months = max(0, min(36, months))
    scope = scope if scope in luogu_contest_service.SCOPE_LABEL else "incremental"
    client = await credential_service.client_for_student(session, uid)
    try:
        result = await luogu_contest_service.sync_student_luogu_contests(
            client, session, student, months=months, scope=scope
        )
    finally:
        await client.close()
    return {"ok": True, **result}


# ================================================================
# 题目分类（学生个人题目知识库）
# ================================================================

_NOTES_SYNC_COOLDOWN = 30  # 同一学生 30 秒内只允许手动更新一次完成题目
_LAST_NOTES_SYNC: dict[int, float] = {}


class CategoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    icon: str = "📁"
    color: str = "#3b82f6"
    sort_order: int = 0


class TemplateAddIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class TemplateGroupIn(BaseModel):
    group: str = Field(min_length=1, max_length=50)


class ArchiveIn(BaseModel):
    pid: str = Field(min_length=1, max_length=30)
    category_ids: list[int] = []
    note: str = ""
    code: str = ""
    code_language: str = "cpp"
    code_label: str = ""


class ArchiveUpdateIn(BaseModel):
    """编辑归档：题目不可改，只更新分类与感受。"""
    category_ids: list[int] = []
    note: str = ""


class ArchiveCodeIn(BaseModel):
    """新增或修改归档代码版本。"""
    label: str = ""
    language: str = "cpp"
    code: str = ""


async def _codes_by_archive(
    session: AsyncSession, archive_ids: list[int]
) -> dict[int, list[dict]]:
    """批量取归档的代码版本，按版本号倒序（最新版本在前）。"""
    if not archive_ids:
        return {}
    rows = (
        await session.scalars(
            select(ProblemArchiveCode)
            .where(ProblemArchiveCode.archive_id.in_(archive_ids))
            .order_by(ProblemArchiveCode.version_no.desc(), ProblemArchiveCode.id.desc())
        )
    ).all()
    by_archive: dict[int, list[dict]] = defaultdict(list)
    for c in rows:
        by_archive[int(c.archive_id)].append({
            "id": c.id,
            "archive_id": c.archive_id,
            "version_no": c.version_no,
            "label": c.label or "",
            "language": c.language or "cpp",
            "code": c.code or "",
            "created_at": c.created_at.isoformat() if c.created_at else None,
            "updated_at": c.updated_at.isoformat() if c.updated_at else None,
        })
    return by_archive


async def _available_problems(
    session: AsyncSession, uid: int, student: Student
) -> list[dict]:
    """该 uid 全部档案里已完成的题（按 pid 去重），按最近提交时间倒序，附洛谷官方分类标签。"""
    all_members = (
        await session.scalars(
            select(Member.id).where(
                Member.luogu_uid == uid,
                Member.left_team.is_(False),
                Member.graduated.is_(False),
            )
        )
    ).all()
    mids = list(all_members) or [student.member_id]
    sub_rows = (
        await session.execute(
            select(Submission.pid, Submission.submit_time)
            .where(
                Submission.member_id.in_(mids),
                Submission.pid != "",
                (Submission.score >= 100) | (Submission.status == 12),
            )
        )
    ).all()
    # 按每道题最近一次提交时间排序：新提交的排在前面（选题弹窗默认顺序）
    latest_time: dict[str, datetime] = {}
    for pid, t in sub_rows:
        if t and (pid not in latest_time or t > latest_time[pid]):
            latest_time[pid] = t
    problems = {}
    if latest_time:
        problems = {
            p.pid: p
            for p in (
                await session.scalars(select(Problem).where(Problem.pid.in_(list(latest_time))))
            ).all()
        }
    # 洛谷官方题库分类标签（算法标签 type=2 优先）；本地题目详情抓到的 tags 作为回退
    bank_tags: dict[str, list[tuple[int, str]]] = {}
    if latest_time:
        bank_rows = (
            await session.execute(
                select(LuoguBankProblem.pid, LuoguBankTag.name, LuoguBankTag.type)
                .join(
                    LuoguBankProblemTag,
                    LuoguBankProblemTag.problem_id == LuoguBankProblem.id,
                )
                .join(LuoguBankTag, LuoguBankTag.id == LuoguBankProblemTag.tag_id)
                .where(LuoguBankProblem.pid.in_(list(latest_time)))
            )
        ).all()
        for bpid, name, tag_type in bank_rows:
            bank_tags.setdefault(bpid, []).append((int(tag_type), str(name)))

    out = []
    for pid, t in sorted(
        latest_time.items(),
        key=lambda kv: (-(kv[1].timestamp() if kv[1] else 0), kv[0]),
    ):
        p = problems.get(pid)
        d = p.difficulty if p else None
        prefix = pid[0].upper() if pid else "?"
        tags = [
            name
            for _, name in sorted(
                bank_tags.get(pid, []), key=lambda x: (0 if x[0] == 2 else 1, x[1])
            )
        ]
        if not tags and p and p.tags:
            try:
                parsed = json.loads(p.tags)
                if isinstance(parsed, list):
                    tags = [str(x) for x in parsed if x]
            except Exception:  # noqa: BLE001 - 标签脏数据忽略
                pass
        out.append({
            "pid": pid,
            "prefix": prefix,
            "title": p.title if p else "",
            "difficulty": d,
            "band": profile_service.difficulty_band(d),
            "color": profile_service.difficulty_color(d),
            "tags": tags,
            "solved_at": t.isoformat() if t else None,
        })
    return out


def _prefix_group(prefix: str) -> str:
    """题目前缀分组：P=标准题库, B=入门题库, 其余归 other。"""
    if prefix == "P":
        return "P"
    if prefix == "B":
        return "B"
    return "other"


async def _archives_with_categories(
    session: AsyncSession, uid: int
) -> list[dict]:
    """取该 uid 的全部归档，附带各自分类 id 列表，按更新时间倒序。"""
    rows = (
        await session.scalars(
            select(ProblemArchive)
            .where(ProblemArchive.luogu_uid == uid)
            .order_by(ProblemArchive.updated_at.desc(), ProblemArchive.id.desc())
        )
    ).all()
    links = (
        await session.execute(
            select(ProblemCategoryLink.archive_id, ProblemCategoryLink.category_id)
            .where(
                ProblemCategoryLink.archive_id.in_([a.id for a in rows])
            )
        )
    ).all() if rows else []
    by_archive: dict[int, list[int]] = defaultdict(list)
    for aid, cid in links:
        by_archive[aid].append(cid)
    codes_by_archive = await _codes_by_archive(session, [a.id for a in rows])
    return [
        {
            "id": a.id,
            "pid": a.pid,
            "title": a.title,
            "difficulty": a.difficulty,
            "band": profile_service.difficulty_band(a.difficulty),
            "color": profile_service.difficulty_color(a.difficulty),
            "note": a.note,
            "category_ids": by_archive.get(a.id, []),
            "codes": codes_by_archive.get(a.id, []),
            "solved_at": a.solved_at.isoformat() if a.solved_at else None,
            "updated_at": a.updated_at.isoformat() if a.updated_at else None,
        }
        for a in rows
    ]


@router.get("/question-notes/available")
async def question_available(
    prefix: str = "P",
    page: int = 1,
    page_size: int = 30,
    keyword: str = "",
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    """可做归档的题目列表：按题目前缀分组、分页（每页最多 30）、可搜索。

    prefix=P 标准题库 / B 入门题库 / other 其他(U/T/A/C)；page 从 1 起。
    """
    uid = await _uid_of(session, account)
    if not uid:
        return {"ok": True, "items": [], "total": 0, "page": 1, "total_pages": 0, "prefix": prefix}
    student = await _student_of(session, account)
    all_items = await _available_problems(session, uid, student)
    group = _prefix_group(prefix)
    items = [x for x in all_items if _prefix_group(x.get("prefix", "?")) == group]
    kw = (keyword or "").strip().lower()
    if kw:
        items = [x for x in items if kw in x["pid"].lower() or kw in (x["title"] or "").lower()]
    # 各组数量（供 Tab 显示）
    group_counts = {
        "P": sum(1 for x in all_items if _prefix_group(x.get("prefix", "?")) == "P"),
        "B": sum(1 for x in all_items if _prefix_group(x.get("prefix", "?")) == "B"),
        "other": sum(1 for x in all_items if _prefix_group(x.get("prefix", "?")) == "other"),
    }
    page = max(1, page)
    page_size = max(1, min(30, page_size))  # 硬上限 30
    total = len(items)
    total_pages = (total + page_size - 1) // page_size
    page = min(page, total_pages) if total_pages else 1
    start = (page - 1) * page_size
    return {
        "ok": True,
        "items": items[start:start + page_size],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "prefix": prefix,
        "group_counts": group_counts,
    }


@router.get("/question-notes/algorithm-tree")
async def question_algorithm_tree(
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    """洛谷官方算法分类树（两级）+ 该生已加入的分类名。

    前端据此展示分类图：学生勾选节点加入自己的分类；已加入的节点会标记。
    """
    uid = await _uid_of(session, account)
    existing = []
    if uid:
        existing = (await session.scalars(
            select(ProblemCategory.name).where(ProblemCategory.luogu_uid == uid)
        )).all()
    return {
        "ok": True,
        "tree": algorithm_tree_service.algorithm_tree(),
        "existing": existing,
    }


class BatchCategoriesIn(BaseModel):
    names: list[str] = Field(default_factory=list)
    icon: str = "📁"
    color: str = "#3b82f6"


@router.post("/question-notes/categories/batch")
async def batch_create_categories(
    payload: BatchCategoriesIn,
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    """从算法分类图批量加入分类：已存在的跳过，返回新增数量。"""
    uid = await _uid_of(session, account)
    if not uid:
        raise HTTPException(status_code=400, detail="账号未绑定洛谷 uid")
    names = [n.strip() for n in payload.names if n and n.strip()]
    if not names:
        return {"ok": True, "added": 0}
    existing = set((await session.scalars(
        select(ProblemCategory.name).where(
            ProblemCategory.luogu_uid == uid,
            ProblemCategory.name.in_(names),
        )
    )).all())
    added = 0
    for name in dict.fromkeys(names):  # 去重保序
        if name in existing:
            continue
        session.add(ProblemCategory(
            luogu_uid=uid, name=name, icon=payload.icon or "📁",
            color=payload.color or "#3b82f6", sort_order=100 + added,
            is_template=False,
        ))
        existing.add(name)
        added += 1
    await session.commit()
    return {"ok": True, "added": added}


async def _ensure_uncategorized(session: AsyncSession, uid: int) -> ProblemCategory:
    """确保每个学生都有一个默认「未分类」，用于承接被删分类下的题目。"""
    c = await session.scalar(
        select(ProblemCategory).where(
            ProblemCategory.luogu_uid == uid,
            ProblemCategory.name == UNCATEGORIZED_NAME,
        )
    )
    if c:
        return c
    c = ProblemCategory(
        luogu_uid=uid, name=UNCATEGORIZED_NAME, icon="📥",
        color="#94a3b8", sort_order=-1, is_template=False,
    )
    session.add(c)
    await session.flush()
    return c


async def _normalize_archive_links(
    session: AsyncSession, uid: int, fallback: ProblemCategory
) -> None:
    """自愈归档标签：无算法标签时自动「未分类」，有算法标签时移除「未分类」。"""
    archive_ids = list((await session.scalars(
        select(ProblemArchive.id).where(ProblemArchive.luogu_uid == uid)
    )).all())
    if not archive_ids:
        return
    links = (await session.scalars(
        select(ProblemCategoryLink).where(
            ProblemCategoryLink.archive_id.in_(archive_ids)
        )
    )).all()
    by_archive: dict[int, list[ProblemCategoryLink]] = {}
    for l in links:
        by_archive.setdefault(l.archive_id, []).append(l)
    for aid in archive_ids:
        ls = by_archive.get(aid, [])
        fallback_links = [l for l in ls if l.category_id == fallback.id]
        other_links = [l for l in ls if l.category_id != fallback.id]
        if other_links:
            for l in fallback_links:
                await session.delete(l)
        else:
            if not fallback_links:
                session.add(ProblemCategoryLink(archive_id=aid, category_id=fallback.id))
            elif len(fallback_links) > 1:
                for l in fallback_links[1:]:
                    await session.delete(l)
    await session.flush()


@router.post("/question-notes/sync")
async def sync_question_notes(
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    """增量更新「我的完成题目」：按洛谷 uid 拉取近期提交，仅写入新增 record。

    与管理员端同步共用增量策略：预载已有 record_id，按时间倒序翻页，
    某一页全是旧记录即停止；同一 uid 在多个团队的有效档案共享一次拉取结果。
    """
    uid = await _uid_of(session, account)
    if not uid:
        raise HTTPException(status_code=400, detail="账号未绑定洛谷 uid")
    now = time.time()
    last = _LAST_NOTES_SYNC.get(uid, 0)
    if now - last < _NOTES_SYNC_COOLDOWN:
        wait = int(_NOTES_SYNC_COOLDOWN - (now - last)) + 1
        raise HTTPException(status_code=429, detail=f"请 {wait} 秒后再更新")
    _LAST_NOTES_SYNC[uid] = now

    members = (
        await session.scalars(
            select(Member).where(
                Member.luogu_uid == uid,
                Member.left_team.is_(False),
                Member.graduated.is_(False),
            )
        )
    ).all()
    if not members:
        return {
            "ok": True, "fetched": 0, "added": 0, "pages": 0,
            "message": "未找到有效的团队成员档案，无法同步",
        }

    client = await credential_service.client_for_student(session, uid)
    try:
        result = await sync_service.sync_uid_submissions(
            client, session, uid, list(members)
        )
    finally:
        await client.close()

    if result.get("error"):
        raise HTTPException(status_code=502, detail="洛谷提交记录暂时无法获取，请稍后重试")
    fetched, added = result["fetched"], result["added"]
    message = (
        f"已增量检查 {fetched} 条提交，新增 {added} 条记录"
        if added else f"已增量检查 {fetched} 条提交，暂无新记录"
    )
    return {"ok": True, "fetched": fetched, "added": added, "pages": result["pages"], "message": message}


@router.get("/question-notes")
async def question_notes(
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    """题目分类全量数据：分类、归档题目、可做归档的已完成题目。"""
    uid = await _uid_of(session, account)
    if not uid:
        return {"ok": True, "categories": [], "archives": [], "available": [], "templates": CATEGORY_TEMPLATES}

    fallback = await _ensure_uncategorized(session, uid)
    await _normalize_archive_links(session, uid, fallback)
    await session.commit()

    cats = (
        await session.scalars(
            select(ProblemCategory)
            .where(ProblemCategory.luogu_uid == uid)
            .order_by(ProblemCategory.sort_order, ProblemCategory.id)
        )
    ).all()
    category_out = [
        {
            "id": c.id,
            "name": c.name,
            "icon": c.icon,
            "color": c.color,
            "sort_order": c.sort_order,
            "is_template": c.is_template,
        }
        for c in cats
    ]
    archives = await _archives_with_categories(session, uid)

    # 可做归档的题目：该 uid 全部档案里已完成的题（按 pid 去重），关联标题/难度
    student = await _student_of(session, account)
    available = await _available_problems(session, uid, student)

    enabled = {c["name"] for c in category_out}
    templates = [
        {**t, "enabled": t["name"] in enabled} for t in CATEGORY_TEMPLATES
    ]
    return {
        "ok": True,
        "categories": category_out,
        "archives": archives,
        "available": available,
        "templates": templates,
    }


@router.post("/question-notes/categories/init")
async def init_category_templates(
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    """一键启用尚未添加的预置模板分类。"""
    uid = await _uid_of(session, account)
    if not uid:
        raise HTTPException(status_code=400, detail="账号未绑定洛谷 uid")
    await _ensure_uncategorized(session, uid)
    existing = set(
        (await session.scalars(
            select(ProblemCategory.name).where(ProblemCategory.luogu_uid == uid)
        )).all()
    )
    added = 0
    for i, t in enumerate(CATEGORY_TEMPLATES):
        if t["name"] in existing:
            continue
        session.add(ProblemCategory(
            luogu_uid=uid, name=t["name"], icon=t["icon"], color=t["color"],
            sort_order=i, is_template=True,
        ))
        added += 1
    await session.commit()
    return {"ok": True, "added": added}


@router.post("/question-notes/categories/template")
async def add_template_category(
    payload: TemplateAddIn,
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    """点击预设标签时，添加单个预设分类到当前学生。"""
    uid = await _uid_of(session, account)
    if not uid:
        raise HTTPException(status_code=400, detail="账号未绑定洛谷 uid")
    name = payload.name.strip()
    tpl = next((x for x in CATEGORY_TEMPLATES if x["name"] == name), None)
    if not tpl:
        raise HTTPException(status_code=404, detail="预设分类不存在")
    dup = await session.scalar(
        select(ProblemCategory).where(
            ProblemCategory.luogu_uid == uid, ProblemCategory.name == name
        )
    )
    if dup:
        return {"ok": True, "added": 0, "id": dup.id}
    order = next(
        (i for i, x in enumerate(CATEGORY_TEMPLATES) if x["name"] == name), 0
    )
    c = ProblemCategory(
        luogu_uid=uid, name=tpl["name"], icon=tpl["icon"], color=tpl["color"],
        sort_order=order, is_template=True,
    )
    session.add(c)
    await session.commit()
    return {"ok": True, "added": 1, "id": c.id}


@router.post("/question-notes/categories/init-group")
async def init_category_group(
    payload: TemplateGroupIn,
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    """一键启用某个预设分组下的全部分类（保留各自的图标与颜色）。"""
    uid = await _uid_of(session, account)
    if not uid:
        raise HTTPException(status_code=400, detail="账号未绑定洛谷 uid")
    group = payload.group.strip()
    templates = [(i, t) for i, t in enumerate(CATEGORY_TEMPLATES) if t.get("group") == group]
    if not templates:
        raise HTTPException(status_code=404, detail="预设分组不存在")
    existing = set(
        (await session.scalars(
            select(ProblemCategory.name).where(
                ProblemCategory.luogu_uid == uid,
                ProblemCategory.name.in_([t["name"] for _, t in templates]),
            )
        )).all()
    )
    added = 0
    for i, t in templates:
        if t["name"] in existing:
            continue
        session.add(ProblemCategory(
            luogu_uid=uid, name=t["name"], icon=t["icon"], color=t["color"],
            sort_order=i, is_template=True,
        ))
        added += 1
    await session.commit()
    return {"ok": True, "added": added, "group": group}


@router.post("/question-notes/categories")
async def create_category(
    payload: CategoryIn,
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    uid = await _uid_of(session, account)
    if not uid:
        raise HTTPException(status_code=400, detail="账号未绑定洛谷 uid")
    name = payload.name.strip()
    dup = await session.scalar(
        select(ProblemCategory).where(
            ProblemCategory.luogu_uid == uid, ProblemCategory.name == name
        )
    )
    if dup:
        raise HTTPException(status_code=400, detail="分类名已存在")
    c = ProblemCategory(
        luogu_uid=uid, name=name, icon=payload.icon.strip() or "📁",
        color=payload.color.strip() or "#3b82f6", sort_order=payload.sort_order,
        is_template=False,
    )
    session.add(c)
    await session.commit()
    return {"ok": True, "id": c.id}


@router.put("/question-notes/categories/{cid}")
async def update_category(
    cid: int,
    payload: CategoryIn,
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    uid = await _uid_of(session, account)
    c = await session.scalar(
        select(ProblemCategory).where(
            ProblemCategory.id == cid, ProblemCategory.luogu_uid == uid
        )
    )
    if not c:
        raise HTTPException(status_code=404, detail="分类不存在")
    if c.name == UNCATEGORIZED_NAME and payload.name.strip() != UNCATEGORIZED_NAME:
        raise HTTPException(status_code=400, detail="默认分类「未分类」不能改名")
    name = payload.name.strip()
    dup = await session.scalar(
        select(ProblemCategory).where(
            ProblemCategory.luogu_uid == uid,
            ProblemCategory.name == name,
            ProblemCategory.id != cid,
        )
    )
    if dup:
        raise HTTPException(status_code=400, detail="分类名已存在")
    c.name = name
    c.icon = payload.icon.strip() or c.icon
    c.color = payload.color.strip() or c.color
    c.sort_order = payload.sort_order
    c.is_template = False  # 改过即视为自定义
    await session.commit()
    return {"ok": True}


async def _move_category_to_fallback(
    session: AsyncSession, category: ProblemCategory, fallback: ProblemCategory
) -> int:
    """把某分类下的归档关联迁到默认分类，返回迁移条数。"""
    links = (await session.scalars(
        select(ProblemCategoryLink).where(
            ProblemCategoryLink.category_id == category.id
        )
    )).all()
    moved = 0
    for l in links:
        dup = await session.scalar(
            select(ProblemCategoryLink).where(
                ProblemCategoryLink.archive_id == l.archive_id,
                ProblemCategoryLink.category_id == fallback.id,
            )
        )
        if dup:
            await session.delete(l)
            continue
        l.category_id = fallback.id
        moved += 1
    return moved


@router.delete("/question-notes/categories/{cid}")
async def delete_category(
    cid: int,
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    uid = await _uid_of(session, account)
    c = await session.scalar(
        select(ProblemCategory).where(
            ProblemCategory.id == cid, ProblemCategory.luogu_uid == uid
        )
    )
    if not c:
        raise HTTPException(status_code=404, detail="分类不存在")
    if c.name == UNCATEGORIZED_NAME:
        raise HTTPException(status_code=400, detail="默认分类「未分类」不能删除")
    fallback = await _ensure_uncategorized(session, uid)
    moved = await _move_category_to_fallback(session, c, fallback)
    await session.delete(c)
    await session.commit()
    return {"ok": True, "moved": moved, "fallback": fallback.name}


@router.post("/question-notes/categories/delete-all")
async def delete_all_categories(
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    """一键删除除默认「未分类」外的所有分类，归档题目与感受全部保留。"""
    uid = await _uid_of(session, account)
    fallback = await _ensure_uncategorized(session, uid)
    cats = (await session.scalars(
        select(ProblemCategory).where(
            ProblemCategory.luogu_uid == uid,
            ProblemCategory.name != UNCATEGORIZED_NAME,
        )
    )).all()
    cat_ids = [c.id for c in cats]
    all_links = []
    if cat_ids:
        all_links = (await session.scalars(
            select(ProblemCategoryLink).where(
                ProblemCategoryLink.category_id.in_(cat_ids)
            )
        )).all()

    # 按归档题目汇总：同一题若属于多个待删分类，只在「未分类」保留一条关联。
    by_archive: dict[int, list[ProblemCategoryLink]] = {}
    for l in all_links:
        by_archive.setdefault(l.archive_id, []).append(l)
    already_in_fallback = set((await session.scalars(
        select(ProblemCategoryLink.archive_id).where(
            ProblemCategoryLink.category_id == fallback.id
        )
    )).all())

    moved = 0
    for archive_id, links in by_archive.items():
        if archive_id in already_in_fallback:
            for l in links:
                await session.delete(l)
            continue
        first = links[0]
        if first.category_id != fallback.id:
            first.category_id = fallback.id
            moved += 1
        for l in links[1:]:
            await session.delete(l)

    for c in cats:
        await session.delete(c)
    await session.commit()
    return {
        "ok": True,
        "deleted": len(cats),
        "moved": moved,
        "fallback": fallback.name,
    }


async def _sync_archive_links(
    session: AsyncSession, archive_id: int, uid: int, category_ids: list[int]
) -> None:
    """校验分类归属并重建归档标签；「未分类」由系统自动维护。"""
    fallback = await _ensure_uncategorized(session, uid)
    valid = set()
    if category_ids:
        rows = (await session.scalars(
            select(ProblemCategory.id).where(
                ProblemCategory.id.in_(category_ids),
                ProblemCategory.luogu_uid == uid,
            )
        )).all()
        valid = set(rows)
    valid.discard(fallback.id)  # 未分类不与其他标签共存
    final_ids = valid if valid else {fallback.id}
    old = (await session.scalars(
        select(ProblemCategoryLink).where(ProblemCategoryLink.archive_id == archive_id)
    )).all()
    for l in old:
        await session.delete(l)
    # 先 flush 删除，避免同一 flush 里 DELETE 与 INSERT 顺序导致唯一约束冲突
    if old:
        await session.flush()
    for cid in final_ids:
        session.add(ProblemCategoryLink(archive_id=archive_id, category_id=cid))


@router.post("/question-notes/archives")
async def create_archive(
    payload: ArchiveIn,
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    """归档一道题：记录做题感受并挂到若干分类。题目须为该生已完成的题。"""
    uid = await _uid_of(session, account)
    if not uid:
        raise HTTPException(status_code=400, detail="账号未绑定洛谷 uid")
    pid = payload.pid.strip()
    exists = await session.scalar(
        select(ProblemArchive).where(
            ProblemArchive.luogu_uid == uid, ProblemArchive.pid == pid
        )
    )
    if exists:
        raise HTTPException(status_code=400, detail="这道题已归档，请直接编辑")
    # 校验是否为已完成的题
    student = await _student_of(session, account)
    mids = list((await session.scalars(
        select(Member.id).where(
            Member.luogu_uid == uid,
            Member.left_team.is_(False),
            Member.graduated.is_(False),
        )
    )).all()) or [student.member_id]
    sub = await session.scalar(
        select(Submission).where(
            Submission.member_id.in_(mids),
            Submission.pid == pid,
            (Submission.score >= 100) | (Submission.status == 12),
        ).order_by(Submission.submit_time)
    )
    if not sub:
        raise HTTPException(status_code=400, detail="只能归档你已经做过的题目")
    p = await session.scalar(select(Problem).where(Problem.pid == pid))
    a = ProblemArchive(
        luogu_uid=uid, pid=pid,
        title=p.title if p else "",
        difficulty=p.difficulty if p else None,
        note=payload.note.strip(),
        solved_at=sub.submit_time,
    )
    session.add(a)
    await session.flush()
    await _sync_archive_links(session, a.id, uid, payload.category_ids)
    code_text = (payload.code or "").strip()
    if code_text:
        session.add(ProblemArchiveCode(
            archive_id=a.id,
            luogu_uid=uid,
            version_no=1,
            label=(payload.code_label or "").strip()[:60],
            language=(payload.code_language or "cpp").strip()[:20],
            code=code_text,
        ))
    await session.commit()
    return {"ok": True, "id": a.id}


@router.put("/question-notes/archives/{aid}")
async def update_archive(
    aid: int,
    payload: ArchiveUpdateIn,
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    uid = await _uid_of(session, account)
    a = await session.scalar(
        select(ProblemArchive).where(
            ProblemArchive.id == aid, ProblemArchive.luogu_uid == uid
        )
    )
    if not a:
        raise HTTPException(status_code=404, detail="归档不存在")
    a.note = payload.note.strip()
    await _sync_archive_links(session, a.id, uid, payload.category_ids)
    await session.commit()
    return {"ok": True}


@router.delete("/question-notes/archives/{aid}")
async def delete_archive(
    aid: int,
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    uid = await _uid_of(session, account)
    a = await session.scalar(
        select(ProblemArchive).where(
            ProblemArchive.id == aid, ProblemArchive.luogu_uid == uid
        )
    )
    if not a:
        raise HTTPException(status_code=404, detail="归档不存在")
    links = (await session.scalars(
        select(ProblemCategoryLink).where(ProblemCategoryLink.archive_id == aid)
    )).all()
    for l in links:
        await session.delete(l)
    codes = (await session.scalars(
        select(ProblemArchiveCode).where(ProblemArchiveCode.archive_id == aid)
    )).all()
    for c in codes:
        await session.delete(c)
    await session.delete(a)
    await session.commit()
    return {"ok": True}


async def _my_archive(session: AsyncSession, aid: int, uid: int) -> ProblemArchive:
    a = await session.scalar(
        select(ProblemArchive).where(
            ProblemArchive.id == aid, ProblemArchive.luogu_uid == uid
        )
    )
    if a is None:
        raise HTTPException(status_code=404, detail="归档不存在")
    return a


@router.get("/question-notes/archives/{aid}/codes")
async def list_archive_codes(
    aid: int,
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    """列出某归档题目的全部代码版本（最新版本在前）。"""
    uid = await _uid_of(session, account)
    await _my_archive(session, aid, uid)
    items = (await _codes_by_archive(session, [aid])).get(aid, [])
    return {"ok": True, "items": items}


@router.post("/question-notes/archives/{aid}/codes")
async def add_archive_code(
    aid: int,
    payload: ArchiveCodeIn,
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    """为该归档题目新增一个代码版本，版本号自动递增。"""
    uid = await _uid_of(session, account)
    await _my_archive(session, aid, uid)
    code_text = (payload.code or "").strip()
    if not code_text:
        raise HTTPException(status_code=400, detail="代码不能为空")
    if len(code_text) > 200000:
        raise HTTPException(status_code=400, detail="代码过长（最多 20 万字符）")
    max_no = await session.scalar(
        select(func.max(ProblemArchiveCode.version_no)).where(
            ProblemArchiveCode.archive_id == aid
        )
    ) or 0
    row = ProblemArchiveCode(
        archive_id=aid,
        luogu_uid=uid,
        version_no=int(max_no) + 1,
        label=(payload.label or "").strip()[:60],
        language=(payload.language or "cpp").strip()[:20],
        code=code_text,
    )
    session.add(row)
    await session.commit()
    return {"ok": True, "id": row.id, "version_no": row.version_no}


@router.put("/question-notes/archives/{aid}/codes/{cid}")
async def update_archive_code(
    aid: int,
    cid: int,
    payload: ArchiveCodeIn,
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    """修改某个代码版本的备注、语言或代码内容。"""
    uid = await _uid_of(session, account)
    await _my_archive(session, aid, uid)
    row = await session.scalar(
        select(ProblemArchiveCode).where(
            ProblemArchiveCode.id == cid, ProblemArchiveCode.archive_id == aid
        )
    )
    if row is None:
        raise HTTPException(status_code=404, detail="代码版本不存在")
    code_text = (payload.code or "").strip()
    if not code_text:
        raise HTTPException(status_code=400, detail="代码不能为空")
    if len(code_text) > 200000:
        raise HTTPException(status_code=400, detail="代码过长（最多 20 万字符）")
    row.label = (payload.label or "").strip()[:60]
    row.language = (payload.language or "cpp").strip()[:20]
    row.code = code_text
    await session.commit()
    return {"ok": True}


@router.delete("/question-notes/archives/{aid}/codes/{cid}")
async def delete_archive_code(
    aid: int,
    cid: int,
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    """删除某个代码版本（版本号不重排，保留历史编号）。"""
    uid = await _uid_of(session, account)
    await _my_archive(session, aid, uid)
    row = await session.scalar(
        select(ProblemArchiveCode).where(
            ProblemArchiveCode.id == cid, ProblemArchiveCode.archive_id == aid
        )
    )
    if row is None:
        raise HTTPException(status_code=404, detail="代码版本不存在")
    await session.delete(row)
    await session.commit()
    return {"ok": True}


# 洛谷语言编号 -> 简化的代码版本语言选项（不确定时归入 other，用户可自行调整）
LUOGU_LANG_FAMILY = {
    0: "c", 1: "cpp", 2: "pascal", 3: "cpp", 4: "python", 5: "python",
    6: "java", 7: "java", 8: "python", 10: "python", 17: "cpp", 18: "cpp",
    19: "cpp", 20: "cpp", 24: "python", 27: "cpp", 28: "cpp", 30: "cpp",
    33: "cpp", 34: "python",
}


def _luogu_lang_family(code) -> str:
    try:
        return LUOGU_LANG_FAMILY.get(int(code), "other")
    except (TypeError, ValueError):
        return "other"


@router.get("/question-notes/luogu-submissions")
async def student_luogu_submissions(
    pid: str = "",
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    """列出该生某道题在洛谷的有效提交（AC/满分），供代码版本直接选取。"""
    pid = pid.strip()
    if not pid:
        raise HTTPException(status_code=400, detail="缺少题号")
    uid = await _uid_of(session, account)
    student = await _student_of(session, account)
    mids = list((await session.scalars(
        select(Member.id).where(
            Member.luogu_uid == uid,
            Member.left_team.is_(False),
            Member.graduated.is_(False),
        )
    )).all()) or [student.member_id]
    rows = (await session.execute(
        select(
            Submission.record_id, Submission.submit_time, Submission.score,
            Submission.status, Submission.status_text, Submission.language,
        )
        .where(
            Submission.member_id.in_(mids),
            Submission.pid == pid,
            (Submission.score >= 100) | (Submission.status == 12),
        )
        .order_by(Submission.submit_time.desc(), Submission.record_id.desc())
    )).all()
    seen: set[int] = set()
    items: list[dict] = []
    for rid, t, score, status, status_text, lang in rows:
        if rid in seen:
            continue
        seen.add(rid)
        items.append({
            "record_id": rid,
            "submit_time": t.isoformat() if t else None,
            "score": score,
            "status": status,
            "status_text": status_text or "通过",
            "luogu_language": lang or "",
            "language": _luogu_lang_family(lang),
        })
        if len(items) >= 20:
            break
    return {"ok": True, "items": items}


@router.get("/question-notes/luogu-submissions/{record_id}/code")
async def student_luogu_submission_code(
    record_id: int,
    pid: str = "",
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    """读取自己某条有效洛谷提交的源码，用于直接保存为代码版本。"""
    uid = await _uid_of(session, account)
    student = await _student_of(session, account)
    mids = list((await session.scalars(
        select(Member.id).where(
            Member.luogu_uid == uid,
            Member.left_team.is_(False),
            Member.graduated.is_(False),
        )
    )).all()) or [student.member_id]
    sub = await session.scalar(
        select(Submission).where(
            Submission.member_id.in_(mids),
            Submission.record_id == int(record_id),
            Submission.pid == pid.strip(),
            (Submission.score >= 100) | (Submission.status == 12),
        )
    )
    if sub is None:
        raise HTTPException(status_code=404, detail="未找到该题目的有效洛谷提交")
    client = await credential_service.client_for_student(session, uid)
    try:
        detail = await client.get_record_detail(int(record_id))
    except Exception as exc:
        raise HTTPException(status_code=502, detail="洛谷提交详情获取失败，请稍后重试") from exc
    finally:
        await client.close()
    if not detail.get("canViewCode", True):
        raise HTTPException(status_code=403, detail="该提交在洛谷不开放查看源码")
    record = detail.get("record") or {}
    code = str(record.get("sourceCode") or "")
    if not code.strip():
        raise HTTPException(status_code=404, detail="洛谷未返回该提交的源码")
    if len(code) > 200000:
        raise HTTPException(status_code=400, detail="源码过长（最多 20 万字符）")
    return {
        "ok": True,
        "record_id": int(record_id),
        "code": code,
        "language": _luogu_lang_family(record.get("language", sub.language)),
        "luogu_language": record.get("language", sub.language),
    }


# ================= 家长账号 =================


class ParentCreateIn(BaseModel):
    username: str = Field(min_length=2, max_length=30)
    password: str = Field(min_length=6, max_length=128)
    display_name: str = Field(default="", max_length=50)
    relation: str = Field(default="家长", max_length=20)


class ParentResetIn(BaseModel):
    new_password: str = Field(min_length=6, max_length=128)


def _parent_dict(p) -> dict:
    return {
        "id": p.id,
        "username": p.username,
        "display_name": p.display_name,
        "relation": p.relation,
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "last_login_at": p.last_login_at.isoformat() if p.last_login_at else None,
    }


@router.get("/parents")
async def list_my_parents(
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    """列出我开设的家长账号（最多 2 个）。"""
    parents = await parent_service.list_parents(session, account.id)
    used = len(parents)
    return {
        "ok": True,
        "max": parent_service.MAX_PARENTS_PER_STUDENT,
        "used": used,
        "can_create": used < parent_service.MAX_PARENTS_PER_STUDENT,
        "parents": [_parent_dict(p) for p in parents],
    }


@router.post("/parents")
async def create_my_parent(
    payload: ParentCreateIn,
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    """为我自己开设一个家长账号。"""
    try:
        parent = await parent_service.create_parent(
            session,
            account,
            payload.username,
            payload.password,
            payload.display_name,
            payload.relation,
        )
    except parent_service.ParentError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return {
        "ok": True,
        "message": f"家长账号 {parent.username} 已创建，请把账号密码告诉家长",
        "parent": _parent_dict(parent),
    }


@router.delete("/parents/{parent_id}")
async def delete_my_parent(
    parent_id: int,
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    """撤销我开设的家长账号。"""
    try:
        parent = await parent_service.delete_parent(session, parent_id, account.id)
    except parent_service.ParentError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return {"ok": True, "message": f"家长账号 {parent.username} 已撤销"}


@router.post("/parents/{parent_id}/reset-password")
async def reset_my_parent_password(
    parent_id: int,
    payload: ParentResetIn,
    account: StudentAccount = Depends(current_account),
    session: AsyncSession = Depends(get_session),
):
    """家长忘记密码时，由学生重置（该家长其他设备的会话立即失效）。"""
    parent = await session.get(ParentAccount, parent_id)
    if parent is None or parent.student_account_id != account.id:
        raise HTTPException(status_code=404, detail="家长账号不存在")
    try:
        await parent_service.reset_parent_password(session, parent, payload.new_password)
    except parent_service.ParentError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return {"ok": True, "message": f"家长账号 {parent.username} 的密码已重置"}
