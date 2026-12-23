"""系统设置接口：洛谷凭证绑定、管理员账号管理。

每个管理员账号独立绑定自己的洛谷账号凭证（__client_id / _uid）；
不同管理员互不可见、管理各自名下团队。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import async_session
from ..luogu.client import LuoguClient
from ..models import (
    ROLE_LABELS,
    ROLE_SYSADMIN,
    ROLE_TEACHER,
    Admin,
    AdminCredential,
    AdminSession,
    AutoSyncConfig,
    InterestGroup,
    Team,
    utcnow,
)
from ..services import auth as auth_service
from ..services import auto_sync as auto_sync_service
from ..services import luogu_credentials as credential_service

router = APIRouter(prefix="/api/settings", tags=["settings"])


async def get_session() -> AsyncSession:
    async with async_session() as session:
        yield session


async def current_admin(
    request: Request, session: AsyncSession = Depends(get_session)
) -> Admin:
    """使用请求中间件校验过的管理员 ID，在本会话内读取 Admin 行。"""
    admin_id = getattr(request.state, "admin_id", None)
    admin = await session.get(Admin, int(admin_id)) if admin_id else None
    if admin is None:
        raise HTTPException(status_code=401, detail="未登录或会话已过期")
    return admin


async def require_sysadmin(admin: Admin = Depends(current_admin)) -> Admin:
    """管理员账号管理仅系统管理员可用，内容管理员返回 403。"""
    if not auth_service.is_sysadmin(admin):
        raise HTTPException(
            status_code=403,
            detail="仅系统管理员可以管理管理员账号",
        )
    return admin


def _mask_client_id(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 8:
        return "••••••••"
    return f"{value[:4]}…{value[-4:]}"


class BindLuoguIn(BaseModel):
    client_id: str = Field(min_length=1, max_length=500)
    uid: str = Field(min_length=1, max_length=50)


class CreateAdminIn(BaseModel):
    username: str = Field(min_length=2, max_length=30)
    password: str = Field(min_length=6, max_length=128)
    role: str = Field(default="teacher", max_length=20)


# ---------- 洛谷凭证绑定 ----------


@router.get("/luogu")
async def get_luogu_binding(
    admin: Admin = Depends(current_admin),
    session: AsyncSession = Depends(get_session),
) -> dict:
    cred = await credential_service.get_credential(session, admin.id)
    team_count = int(
        await session.scalar(
            select(func.count(Team.id)).where(Team.owner_admin_id == admin.id)
        )
        or 0
    )
    return {
        "ok": True,
        "bound": bool(cred and cred.client_id and cred.uid_cookie),
        "luogu_uid": cred.luogu_uid if cred else 0,
        "luogu_name": cred.luogu_name if cred else "",
        "client_id_masked": _mask_client_id(cred.client_id) if cred else "",
        "uid_cookie": cred.uid_cookie if cred else "",
        "bound_at": cred.updated_at.isoformat() if cred and cred.updated_at else None,
        "team_count": team_count,
        "username": admin.username,
        "role": admin.role or ROLE_TEACHER,
        "role_label": auth_service.role_label(admin),
        "is_sysadmin": auth_service.is_sysadmin(admin),
    }


@router.put("/luogu")
async def bind_luogu(
    payload: BindLuoguIn,
    admin: Admin = Depends(current_admin),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """校验并绑定当前管理员的洛谷凭证。

    校验方式：用该 Cookie 调洛谷 /user/mine/team，能取到 user.uid 即为有效；
    若当前管理员名下已有团队，更换绑定后这些团队必须仍在该账号的管理权限内。
    """
    client_id = payload.client_id.strip()
    uid_cookie = payload.uid.strip()
    if not client_id or not uid_cookie.isdigit():
        raise HTTPException(
            status_code=400,
            detail="请填写正确的 __client_id，且 _uid 必须是洛谷数字 UID",
        )

    client = LuoguClient(client_id=client_id, uid=uid_cookie)
    try:
        user, managed = await client.get_identity_and_managed_teams()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=400,
            detail=f"洛谷凭证校验失败，请检查 Cookie 是否正确或已过期（{str(exc)[:80]}）",
        ) from exc
    finally:
        await client.close()

    luogu_uid = int(user.get("uid") or 0)
    if not luogu_uid:
        raise HTTPException(status_code=400, detail="洛谷凭证无效：未获取到绑定账号信息")
    luogu_name = str(user.get("name") or "")

    owned = (
        await session.scalars(
            select(Team).where(Team.owner_admin_id == admin.id)
        )
    ).all()
    managed_ids = {int(t["id"]) for t in managed}
    missing = [t for t in owned if t.luogu_team_id not in managed_ids]
    if missing:
        labels = "、".join(f"{t.name}({t.luogu_team_id})" for t in missing[:5])
        raise HTTPException(
            status_code=400,
            detail=(
                f"当前账号名下还有团队不在该洛谷账号的管理权限内：{labels}。"
                "请先在「团队管理」移除这些团队后再更换绑定。"
            ),
        )

    cred = await credential_service.get_credential(session, admin.id)
    if cred is None:
        cred = AdminCredential(admin_id=admin.id)
        session.add(cred)
    cred.client_id = client_id
    cred.uid_cookie = uid_cookie
    cred.luogu_uid = luogu_uid
    cred.luogu_name = luogu_name
    cred.updated_at = utcnow()
    await session.commit()

    preview = "、".join(t["name"] for t in managed[:5])
    msg = (
        f"已绑定洛谷账号 {luogu_name or luogu_uid}（UID {luogu_uid}），"
        f"该账号拥有管理权限的团队 {len(managed)} 个"
    )
    if preview:
        msg += f"：{preview}" + (" 等" if len(managed) > 5 else "")
    return {
        "ok": True,
        "message": msg,
        "luogu_uid": luogu_uid,
        "luogu_name": luogu_name,
        "managed_count": len(managed),
    }


@router.delete("/luogu")
async def unbind_luogu(
    admin: Admin = Depends(current_admin),
    session: AsyncSession = Depends(get_session),
) -> dict:
    cred = await credential_service.get_credential(session, admin.id)
    if cred is None:
        return {"ok": True, "message": "尚未绑定洛谷凭证"}
    team_count = int(
        await session.scalar(
            select(func.count(Team.id)).where(Team.owner_admin_id == admin.id)
        )
        or 0
    )
    if team_count:
        raise HTTPException(
            status_code=400,
            detail=f"当前账号名下还有 {team_count} 个团队，请先在「团队管理」移除后再解绑洛谷凭证",
        )
    await session.delete(cred)
    await session.commit()
    return {"ok": True, "message": "已解绑洛谷凭证"}


# ---------- 管理员账号 ----------


@router.get("/admins")
async def list_admins(
    admin: Admin = Depends(require_sysadmin),
    session: AsyncSession = Depends(get_session),
) -> dict:
    admins = (await session.scalars(select(Admin).order_by(Admin.id))).all()
    result = []
    for a in admins:
        cred = await credential_service.get_credential(session, a.id)
        team_count = int(
            await session.scalar(
                select(func.count(Team.id)).where(Team.owner_admin_id == a.id)
            )
            or 0
        )
        result.append({
            "id": a.id,
            "username": a.username,
            "role": a.role or ROLE_TEACHER,
            "role_label": ROLE_LABELS.get(a.role or ROLE_TEACHER, "内容管理员"),
            "is_self": a.id == admin.id,
            "created_at": a.created_at.isoformat() if a.created_at else None,
            "bound": bool(cred and cred.client_id and cred.uid_cookie),
            "luogu_uid": cred.luogu_uid if cred else 0,
            "luogu_name": cred.luogu_name if cred else "",
            "team_count": team_count,
        })
    return {"ok": True, "admins": result}


@router.post("/admins")
async def create_admin(
    payload: CreateAdminIn,
    admin: Admin = Depends(require_sysadmin),
    session: AsyncSession = Depends(get_session),
) -> dict:
    uname = payload.username.strip().lower()
    if len(uname) < 2 or len(uname) > 30 or any(ch.isspace() for ch in uname):
        raise HTTPException(status_code=400, detail="管理员用户名需为 2~30 位且不能包含空格")
    role = (payload.role or ROLE_TEACHER).strip().lower()
    if role not in (ROLE_TEACHER, ROLE_SYSADMIN):
        raise HTTPException(status_code=400, detail="管理员账号类型只能是内容管理员或系统管理员")
    exists = await session.scalar(
        select(Admin).where(func.lower(Admin.username) == uname)
    )
    if exists:
        raise HTTPException(status_code=400, detail=f"管理员账号 {uname} 已存在")
    password_hash, salt = auth_service.hash_password(payload.password)
    new_admin = Admin(
        username=uname,
        password_hash=password_hash,
        salt=salt,
        role=role,
    )
    session.add(new_admin)
    await session.commit()
    label = ROLE_LABELS.get(role, "内容管理员")
    if role == ROLE_SYSADMIN:
        msg = f"系统管理员账号 {uname} 已创建；请退出后用新账号登录"
    else:
        msg = f"内容管理员账号 {uname} 已创建；请退出后用新账号登录，并到「系统设置」绑定它自己的洛谷账号凭证"
    return {
        "ok": True,
        "message": msg,
        "id": new_admin.id,
        "role": role,
        "role_label": label,
    }


@router.delete("/admins/{admin_id}")
async def delete_admin(
    admin_id: int,
    admin: Admin = Depends(require_sysadmin),
    session: AsyncSession = Depends(get_session),
) -> dict:
    target = await session.get(Admin, admin_id)
    if target is None:
        raise HTTPException(status_code=404, detail="管理员账号不存在")
    if target.id == admin.id:
        raise HTTPException(status_code=400, detail="不能删除当前登录的管理员账号")
    total = int(await session.scalar(select(func.count(Admin.id))) or 0)
    if total <= 1:
        raise HTTPException(status_code=400, detail="至少需要保留一个管理员账号")
    team_count = int(
        await session.scalar(
            select(func.count(Team.id)).where(Team.owner_admin_id == target.id)
        )
        or 0
    )
    group_count = int(
        await session.scalar(
            select(func.count(InterestGroup.id)).where(
                InterestGroup.owner_admin_id == target.id
            )
        )
        or 0
    )
    if team_count or group_count:
        raise HTTPException(
            status_code=400,
            detail=(
                f"该管理员名下还有 {team_count} 个团队、{group_count} 个兴趣组，"
                "请先移除后再删除账号"
            ),
        )
    await session.execute(
        delete(AdminSession).where(AdminSession.admin_id == target.id)
    )
    cred = await credential_service.get_credential(session, target.id)
    if cred is not None:
        await session.delete(cred)
    await session.execute(
        delete(AutoSyncConfig).where(AutoSyncConfig.admin_id == target.id)
    )
    await session.delete(target)
    await session.commit()
    return {"ok": True, "message": f"管理员账号 {target.username} 已删除"}


# ---------- 每日自动增量更新设置 ----------


class AutoSyncIn(BaseModel):
    enabled: bool = True
    window_start: str = Field(default=auto_sync_service.DEFAULT_WINDOW_START, max_length=5)
    window_end: str = Field(default=auto_sync_service.DEFAULT_WINDOW_END, max_length=5)


@router.get("/auto-sync")
async def get_auto_sync(
    admin: Admin = Depends(current_admin),
    session: AsyncSession = Depends(get_session),
) -> dict:
    cfg = await auto_sync_service.ensure_config(session, admin.id)
    return auto_sync_service.config_payload(cfg)


@router.put("/auto-sync")
async def put_auto_sync(
    payload: AutoSyncIn,
    admin: Admin = Depends(current_admin),
    session: AsyncSession = Depends(get_session),
) -> dict:
    try:
        cfg = await auto_sync_service.update_config(
            session, admin.id,
            enabled=payload.enabled,
            window_start=payload.window_start,
            window_end=payload.window_end,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return auto_sync_service.config_payload(cfg)
