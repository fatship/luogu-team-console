"""管理员认证接口：登录 / 登出 / 当前管理员 / 修改密码。

本工作台是管理员专用页面，除登录接口外所有页面与 API 均由 main.py 的
认证中间件统一拦截。这里只处理会话本身，不接触洛谷业务数据。
"""

from __future__ import annotations

import time
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import async_session
from ..models import Admin
from ..services import auth as auth_service

router = APIRouter(prefix="/api/auth", tags=["auth"])

COOKIE_NAME = "coach_session"

# 极简的暴力破解防护：同一 IP + 账号 5 分钟内最多 5 次失败尝试。
_FAILED: dict[str, list[float]] = defaultdict(list)
_MAX_FAILURES = 5
_FAILURE_WINDOW = 300


class LoginIn(BaseModel):
    username: str
    password: str


class ChangePasswordIn(BaseModel):
    old_password: str
    new_password: str = Field(min_length=6, max_length=128)


async def get_session() -> AsyncSession:
    async with async_session() as session:
        yield session


async def current_admin(
    request: Request, session: AsyncSession = Depends(get_session)
) -> Admin:
    """FastAPI 依赖版鉴权，供认证接口自身使用。"""
    admin = await auth_service.get_session_admin(
        session, request.cookies.get(COOKIE_NAME)
    )
    if admin is None:
        raise HTTPException(status_code=401, detail="未登录或会话已过期")
    return admin


def _fail_key(username: str, request: Request) -> str:
    return f"{request.client.host if request.client else 'unknown'}:{username.lower()}"


def _check_attempts(key: str) -> None:
    now = time.time()
    recent = [t for t in _FAILED[key] if now - t < _FAILURE_WINDOW]
    _FAILED[key] = recent
    if len(recent) >= _MAX_FAILURES:
        raise HTTPException(status_code=429, detail="尝试次数过多，请 5 分钟后再试")


@router.post("/login")
async def login(
    payload: LoginIn,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
):
    username = payload.username.strip().lower()
    key = _fail_key(username, request)
    _check_attempts(key)

    admin = await auth_service.get_admin(session, username)
    valid = bool(
        admin
        and auth_service.verify_password(
            payload.password, admin.password_hash, admin.salt
        )
    )
    if not valid:
        _FAILED[key].append(time.time())
        raise HTTPException(status_code=401, detail="账号或密码错误")

    _FAILED.pop(key, None)
    token = await auth_service.create_session(session, admin.id)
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
        "username": admin.username,
        "message": f"欢迎回来，{admin.username}",
    }


@router.post("/logout")
async def logout(
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_session),
):
    token = request.cookies.get(COOKIE_NAME)
    await auth_service.delete_session(session, token)
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"ok": True, "message": "已退出登录"}


@router.get("/me")
async def me(admin: Admin = Depends(current_admin)):
    return {
        "ok": True,
        "username": admin.username,
        "role": admin.role or "teacher",
        "role_label": auth_service.role_label(admin),
        "is_sysadmin": auth_service.is_sysadmin(admin),
        "password_changed_at": admin.password_changed_at,
    }


@router.post("/change-password")
async def change_password(
    payload: ChangePasswordIn,
    request: Request,
    admin: Admin = Depends(current_admin),
    session: AsyncSession = Depends(get_session),
):
    if not auth_service.verify_password(
        payload.old_password, admin.password_hash, admin.salt
    ):
        raise HTTPException(status_code=400, detail="当前密码不正确")
    if payload.old_password == payload.new_password:
        raise HTTPException(status_code=400, detail="新密码不能与当前密码相同")

    token = request.cookies.get(COOKIE_NAME)
    await auth_service.change_password(session, admin, payload.new_password)
    await auth_service.delete_other_sessions(session, admin.id, keep_token=token)
    return {"ok": True, "message": "密码已修改，其他设备已退出登录"}
