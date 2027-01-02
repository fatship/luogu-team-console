"""FastAPI 应用入口。"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .api.activities import router as activities_router
from .api.auth import COOKIE_NAME as ADMIN_COOKIE, router as auth_router
from .api.parent import COOKIE_NAME as PARENT_COOKIE, router as parent_router
from .api.routes import CURRENT_ADMIN_ID, CURRENT_TEAM_ID, router
from .api.settings import router as settings_router
from .api.student import (
    COOKIE_NAME as STUDENT_COOKIE,
    router as student_router,
    user_router as user_router,
)
from .api.team_content import router as team_content_router
from .db import async_session, init_db
from .services import auth as auth_service
from .services import auto_sync as auto_sync_service
from .services import parents as parent_service

app = FastAPI(title="洛谷多团队管理控制台", version="0.4.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def team_context_middleware(request: Request, call_next):
    """把前端 ?team_id= 注入请求上下文，实现所有接口按团队隔离。"""
    raw = request.query_params.get("team_id")
    token = None
    if raw and raw.isdigit():
        token = CURRENT_TEAM_ID.set(int(raw))
    try:
        return await call_next(request)
    finally:
        if token is not None:
            CURRENT_TEAM_ID.reset(token)


_PUBLIC_PATHS = {
    "/login",
    "/student/login",
    "/admin/login",
    "/api/auth/login",
    "/api/student/login",
    "/api/user/login",
    "/parent/login",
    "/api/parent/login",
    "/api/version",
    "/favicon.ico",
}
_PUBLIC_PREFIXES = ("/assets/",)
_STUDENT_SETUP_PATHS = {
    "/student/setup",
    "/api/student/me",
    "/api/student/logout",
    "/api/student/setup",
}


def _is_public(path: str) -> bool:
    return path in _PUBLIC_PATHS or path.startswith(_PUBLIC_PREFIXES)


def _is_student_path(path: str) -> bool:
    return path.startswith("/student") or path.startswith("/api/student/")


def _is_parent_path(path: str) -> bool:
    return path.startswith("/parent") or path.startswith("/api/parent/")


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    """学生端 / 管理端分别鉴权，互不串号。"""
    path = request.url.path
    if _is_public(path):
        return await call_next(request)

    is_api = path.startswith("/api/")
    target = path + ("?" + request.url.query if request.url.query else "")

    if _is_parent_path(path):
        async with async_session() as session:
            parent = await parent_service.get_session_parent(
                session, request.cookies.get(PARENT_COOKIE)
            )
        if parent is None:
            if is_api:
                return JSONResponse(
                    status_code=401,
                    content={
                        "ok": False,
                        "code": "UNAUTHORIZED",
                        "message": "家长登录已失效，请重新登录",
                    },
                )
            return RedirectResponse(
                url="/parent/login?next=" + quote(target, safe=""), status_code=302
            )
        request.state.parent = parent.username
        request.state.parent_id = parent.id
        return await call_next(request)

    async with async_session() as session:
        if _is_student_path(path):
            account = await auth_service.get_student_session_account(
                session, request.cookies.get(STUDENT_COOKIE)
            )
            if account is None:
                if is_api:
                    return JSONResponse(
                        status_code=401,
                        content={
                            "ok": False,
                            "code": "UNAUTHORIZED",
                            "message": "学生登录已失效，请重新登录",
                        },
                    )
                return RedirectResponse(
                    url="/student/login?next=" + quote(target, safe=""), status_code=302
                )
            if (
                account.must_change_password or not account.profile_completed
            ) and path not in _STUDENT_SETUP_PATHS:
                if is_api:
                    return JSONResponse(
                        status_code=403,
                        content={
                            "ok": False,
                            "code": "SETUP_REQUIRED",
                            "message": "请先完成首次设置",
                        },
                    )
                return RedirectResponse(url="/student/setup", status_code=302)
            request.state.student = account.username
            return await call_next(request)

        admin = await auth_service.get_session_admin(
            session, request.cookies.get(ADMIN_COOKIE)
        )
    if admin is None:
        if is_api:
            return JSONResponse(
                status_code=401,
                content={
                    "ok": False,
                    "code": "UNAUTHORIZED",
                    "message": "登录已失效，请重新登录",
                },
            )
        return RedirectResponse(
            url="/admin/login?next=" + quote(target, safe=""), status_code=302
        )

    request.state.admin = admin.username
    request.state.admin_id = admin.id
    admin_token = CURRENT_ADMIN_ID.set(admin.id)
    try:
        return await call_next(request)
    finally:
        CURRENT_ADMIN_ID.reset(admin_token)


app.include_router(auth_router)
app.include_router(student_router)
app.include_router(user_router)
app.include_router(router)
app.include_router(settings_router)
app.include_router(parent_router)
app.include_router(activities_router)
app.include_router(team_content_router)


STATIC_DIR = Path(__file__).resolve().parent / "static"


@app.on_event("startup")
async def _startup() -> None:
    await init_db()
    auto_sync_service.start_loop()


@app.on_event("shutdown")
async def _shutdown() -> None:
    auto_sync_service.stop_loop()


@app.get("/login")
async def login_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "login.html")


@app.get("/admin/login")
async def admin_login_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "login.html")


@app.get("/student/login")
async def student_login_page() -> FileResponse:
    """学生登录页（与 /login 同一页面，默认显示学生表单）。"""
    return FileResponse(STATIC_DIR / "login.html")


@app.get("/student")
async def student_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "student.html")


@app.get("/student/setup")
async def student_setup_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "student.html")


@app.get("/parent/login")
async def parent_login_page() -> FileResponse:
    """家长登录入口：与学生登录合并为同一页面（共用表单 + 「进入家长中心」按钮）。"""
    return FileResponse(STATIC_DIR / "login.html")


@app.get("/parent")
async def parent_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "parent.html")


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


# 兜底：把静态目录挂到 /assets 下（如果以后拆分 JS/CSS）
if (STATIC_DIR / "app.js").exists():
    app.mount("/assets", StaticFiles(directory=STATIC_DIR), name="assets")
