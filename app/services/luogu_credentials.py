"""管理员洛谷凭证与客户端创建。

每个管理员账号独立绑定一份洛谷登录凭证（Cookie 中的 __client_id 与 _uid）。
管理员端所有洛谷接口都使用当前管理员自己的凭证；学生端公开数据同步
优先使用学生所在团队归属管理员的凭证，避免共用同一套 .env 凭证。
"""

from __future__ import annotations

from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..luogu.client import LuoguAuthError, LuoguClient
from ..models import AdminCredential, Student, Team


async def get_credential(
    session: AsyncSession, admin_id: Optional[int]
) -> Optional[AdminCredential]:
    if not admin_id:
        return None
    return await session.scalar(
        select(AdminCredential).where(AdminCredential.admin_id == int(admin_id))
    )


def client_from_credential(cred: Optional[AdminCredential]) -> Optional[LuoguClient]:
    if cred and cred.client_id and cred.uid_cookie:
        return LuoguClient(client_id=cred.client_id, uid=cred.uid_cookie)
    return None


async def client_for_admin(
    session: AsyncSession, admin_id: Optional[int]
) -> LuoguClient:
    """按管理员账号的绑定凭证创建洛谷客户端；未绑定则抛出 LuoguAuthError。"""
    cred = await get_credential(session, admin_id)
    client = client_from_credential(cred)
    if client is not None:
        return client
    raise LuoguAuthError("当前管理员尚未绑定洛谷账号凭证，请到「系统设置」绑定")


async def client_for_student(session: AsyncSession, luogu_uid: int) -> LuoguClient:
    """学生端同步用：取该学生所在团队归属管理员的凭证。

    若学生所在团队还没有绑定凭证，退回不带头部的公开访问客户端
    （洛谷公开比赛/题目接口本身无需登录；.env 中若有旧凭证会自动沿用）。
    """
    if luogu_uid:
        creds = (
            await session.scalars(
                select(AdminCredential)
                .join(Team, Team.owner_admin_id == AdminCredential.admin_id)
                .join(Student, Student.team_id == Team.id)
                .where(Student.luogu_uid == int(luogu_uid))
                .order_by(AdminCredential.id)
            )
        ).all()
        for cred in creds:
            client = client_from_credential(cred)
            if client is not None:
                return client
    return LuoguClient()
