"""家长账号服务：开户与上限、登录会话、绑定学生的数据上下文。

规则：
- 家长账号由学生自己开设，每个学生最多 2 个；
- 家长用独立的账号密码登录（与洛谷账号无关），登录后只看绑定学生的数据；
- 孩子的学习数据按洛谷 uid 跨团队汇总，与管理端口径一致。
"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    Member,
    ParentAccount,
    ParentSession,
    Student,
    StudentAccount,
    Team,
    utcnow,
)
from .auth import hash_password, is_parent_login_suspended, verify_password

# 每个学生最多可开设的家长账号数量
MAX_PARENTS_PER_STUDENT = 2
SESSION_HOURS = 12


class ParentError(Exception):
    """家长账号相关业务错误（消息直接展示给用户）。"""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


async def list_parents(
    session: AsyncSession, student_account_id: int
) -> list[ParentAccount]:
    return (
        await session.scalars(
            select(ParentAccount)
            .where(ParentAccount.student_account_id == student_account_id)
            .order_by(ParentAccount.id)
        )
    ).all()


async def count_parents(
    session: AsyncSession, student_account_id: int
) -> int:
    return int(
        await session.scalar(
            select(func.count(ParentAccount.id)).where(
                ParentAccount.student_account_id == student_account_id
            )
        )
        or 0
    )


async def create_parent(
    session: AsyncSession,
    student_account: StudentAccount,
    username: str,
    password: str,
    display_name: str = "",
    relation: str = "家长",
) -> ParentAccount:
    """为学生开设家长账号；超过上限或账号重名时抛出 ParentError。"""
    uname = (username or "").strip().lower()
    if len(uname) < 2 or len(uname) > 30 or any(ch.isspace() for ch in uname):
        raise ParentError("家长账号需为 2~30 位，且不能包含空格")
    if len(password or "") < 6:
        raise ParentError("家长账号初始密码至少 6 位")
    if await count_parents(session, student_account.id) >= MAX_PARENTS_PER_STUDENT:
        raise ParentError(
            f"每个学生最多只能开设 {MAX_PARENTS_PER_STUDENT} 个家长账号",
            status_code=400,
        )
    exists = await get_parent_by_username(session, uname)
    if exists:
        raise ParentError(f"家长账号 {uname} 已存在")
    student_same = await session.scalar(
        select(StudentAccount.id).where(func.lower(StudentAccount.username) == uname)
    )
    if student_same:
        raise ParentError(f"账号 {uname} 已被学生账号使用，请换一个家长账号名")

    password_hash, salt = hash_password(password)
    parent = ParentAccount(
        student_account_id=student_account.id,
        username=uname,
        password_hash=password_hash,
        salt=salt,
        display_name=(display_name or "").strip()[:50],
        relation=(relation or "家长").strip()[:20],
    )
    session.add(parent)
    await session.commit()
    return parent


async def delete_parent(
    session: AsyncSession, parent_id: int, student_account_id: int
) -> ParentAccount:
    """撤销家长账号（只能撤销自己名下的）。"""
    parent = await session.get(ParentAccount, parent_id)
    if parent is None or parent.student_account_id != student_account_id:
        raise ParentError("家长账号不存在", status_code=404)
    await session.execute(
        delete(ParentSession).where(ParentSession.parent_id == parent.id)
    )
    await session.delete(parent)
    await session.commit()
    return parent


async def reset_parent_password(
    session: AsyncSession, parent: ParentAccount, new_password: str
) -> None:
    if len(new_password or "") < 6:
        raise ParentError("新密码至少 6 位")
    password_hash, salt = hash_password(new_password)
    parent.password_hash = password_hash
    parent.salt = salt
    parent.password_changed_at = utcnow()
    # 改密后该家长其他设备的会话立即失效
    await session.execute(
        delete(ParentSession).where(ParentSession.parent_id == parent.id)
    )
    await session.commit()


async def get_parent_by_username(
    session: AsyncSession, username: str
) -> Optional[ParentAccount]:
    """按用户名（大小写不敏感）查找家长账号，不校验密码。"""
    uname = (username or "").strip().lower()
    if not uname:
        return None
    return await session.scalar(
        select(ParentAccount).where(func.lower(ParentAccount.username) == uname)
    )


async def authenticate(
    session: AsyncSession, username: str, password: str
) -> Optional[ParentAccount]:
    uname = (username or "").strip().lower()
    if not uname or not password:
        return None
    parent = await session.scalar(
        select(ParentAccount).where(func.lower(ParentAccount.username) == uname)
    )
    if parent is None:
        return None
    if not verify_password(password, parent.password_hash, parent.salt):
        return None
    return parent


async def create_session(session: AsyncSession, parent_id: int) -> str:
    token = secrets.token_urlsafe(32)
    session.add(
        ParentSession(
            token=token,
            parent_id=parent_id,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=SESSION_HOURS),
        )
    )
    parent = await session.get(ParentAccount, parent_id)
    if parent is not None:
        parent.last_login_at = utcnow()
    await session.commit()
    return token


async def get_session_parent(
    session: AsyncSession, token: str | None
) -> Optional[ParentAccount]:
    if not token:
        return None
    row = await session.execute(
        select(ParentAccount, ParentSession)
        .join(ParentSession, ParentSession.parent_id == ParentAccount.id)
        .where(ParentSession.token == token)
    )
    pair = row.first()
    if pair is None:
        return None
    parent, sess = pair
    expires = sess.expires_at
    if expires.tzinfo:
        expires = expires.astimezone(timezone.utc).replace(tzinfo=None)
    if expires < datetime.utcnow():
        await session.delete(sess)
        await session.commit()
        return None
    if await is_parent_login_suspended(session, parent):
        await session.execute(
            delete(ParentSession).where(ParentSession.parent_id == parent.id)
        )
        await session.commit()
        return None
    sess.last_seen_at = utcnow()
    await session.commit()
    return parent


async def delete_session(session: AsyncSession, token: str | None) -> None:
    if not token:
        return
    sess = await session.scalar(
        select(ParentSession).where(ParentSession.token == token)
    )
    if sess:
        await session.delete(sess)
        await session.commit()


async def child_context(
    session: AsyncSession, parent: ParentAccount
) -> dict:
    """家长绑定的孩子信息 + 该孩子跨团队的全部成员行。

    返回：student_account / student / luogu_uid / members / member_ids / teams。
    """
    account = await session.get(StudentAccount, parent.student_account_id)
    if account is None:
        raise ParentError("绑定的学生账号不存在", status_code=404)
    student = await session.get(Student, account.student_id)
    uid = int(account.luogu_uid or 0)

    members: list[Member] = []
    teams: list[Team] = []
    students: list[Student] = []
    if uid:
        members = (
            await session.scalars(
                select(Member)
                .where(
                    Member.luogu_uid == uid,
                    Member.left_team.is_(False),
                    Member.graduated.is_(False),
                )
                .order_by(Member.id)
            )
        ).all()
        students = (
            await session.scalars(
                select(Student).where(
                    Student.luogu_uid == uid,
                    Student.left_team.is_(False),
                    Student.graduated.is_(False),
                )
            )
        ).all()
        team_ids = {m.team_id for m in members}
        if team_ids:
            teams = (
                await session.scalars(select(Team).where(Team.id.in_(team_ids)))
            ).all()

    rep_student = None
    if students:
        rep_student = max(
            students,
            key=lambda s: (
                bool(s.manual_edited),
                s.grade != "待确定",
                s.class_name != "待确定",
                bool(s.name),
                -s.id,
            ),
        )
    rep_member = None
    if members:
        if rep_student is not None:
            rep_member = next(
                (m for m in members if m.id == rep_student.member_id), members[0]
            )
        else:
            rep_member = members[0]

    return {
        "account": account,
        "student": student,
        "rep_student": rep_student,
        "luogu_uid": uid,
        "luogu_name": (rep_student.luogu_name if rep_student else account.username),
        "members": members,
        "member_ids": [m.id for m in members],
        "teams": teams,
        "students": students,
        "rep_member": rep_member,
    }
