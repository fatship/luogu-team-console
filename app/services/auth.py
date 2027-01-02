"""本地管理员认证：PBKDF2 加盐密码 + 服务端会话。

不引入额外依赖，密码不会以明文存储；洛谷 Cookie 仍由服务端统一配置，
管理员登录只控制本工作台的访问与操作权限。
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from .. import config
from ..models import (
    ROLE_LABELS,
    ROLE_SYSADMIN,
    ROLE_TEACHER,
    Admin,
    AdminSession,
    ParentAccount,
    Student,
    StudentAccount,
    StudentSession,
    utcnow,
)

logger = logging.getLogger(__name__)

SESSION_HOURS = 12
ITERATIONS = 200_000

# 退队学生及其家长账号暂停登录时的统一提示
SUSPENDED_LOGIN_MESSAGE = "因长时间未参加训练，账号暂停，请联系指导教师恢复账号权限"


def hash_password(password: str, salt: bytes | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, ITERATIONS
    )
    return digest.hex(), salt.hex()


def verify_password(password: str, password_hash: str, salt_hex: str) -> bool:
    try:
        digest, _ = hash_password(password, bytes.fromhex(salt_hex))
    except ValueError:
        return False
    return hmac.compare_digest(digest, password_hash)


def ensure_default_admin(conn) -> None:
    """同步连接上确保默认管理员存在（仅首次）。

    账号密码优先取环境变量 ADMIN_USERNAME / ADMIN_PASSWORD；未配置密码时
    随机生成一个，并在启动日志中提示一次，登录后应立即修改。
    """
    username = config.ADMIN_USERNAME or "admin"
    # 仅在库中还没有任何管理员时创建初始账号，避免影响已有部署
    row = conn.execute(text("SELECT id FROM admins LIMIT 1")).fetchone()
    if row:
        return
    password = config.ADMIN_PASSWORD or secrets.token_urlsafe(9)
    password_hash, salt = hash_password(password)
    # 初始账号的用户名若就是系统管理员用户名，则直接是系统管理员；否则按内容管理员处理
    role = ROLE_SYSADMIN if username.strip().lower() == config.SYSADMIN_USERNAME.lower() else ROLE_TEACHER
    conn.execute(
        text(
            "INSERT INTO admins (username, password_hash, salt, role, created_at, password_changed_at) "
            "VALUES (:u, :h, :s, :r, :t, :t)"
        ),
        {"u": username, "h": password_hash, "s": salt, "r": role, "t": utcnow()},
    )
    if not config.ADMIN_PASSWORD:
        logger.warning(
            "已创建初始管理员账号 %s，初始密码：%s（请登录后立即修改；也可在 .env 用 ADMIN_USERNAME / ADMIN_PASSWORD 指定）",
            username,
            password,
        )


async def get_admin(session: AsyncSession, username: str) -> Admin | None:
    return await session.scalar(select(Admin).where(Admin.username == username))


def is_sysadmin(admin: Admin | None) -> bool:
    """是否为系统管理员（可管理管理员账号）。"""
    return bool(admin is not None and (admin.role or "") == ROLE_SYSADMIN)


def role_label(admin: Admin | None) -> str:
    return ROLE_LABELS.get(getattr(admin, "role", "") or "", "内容管理员")


async def create_session(session: AsyncSession, admin_id: int) -> str:
    token = secrets.token_urlsafe(32)
    session.add(
        AdminSession(
            token=token,
            admin_id=admin_id,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=SESSION_HOURS),
        )
    )
    await session.commit()
    return token


async def get_session_admin(session: AsyncSession, token: str | None) -> Admin | None:
    if not token:
        return None
    row = await session.execute(
        select(Admin, AdminSession)
        .join(AdminSession, AdminSession.admin_id == Admin.id)
        .where(AdminSession.token == token)
    )
    pair = row.first()
    if not pair:
        return None
    admin, sess = pair
    expires = sess.expires_at
    if expires.tzinfo:
        expires = expires.astimezone(timezone.utc).replace(tzinfo=None)
    if expires < datetime.utcnow():
        await session.delete(sess)
        await session.commit()
        return None
    sess.last_seen_at = utcnow()
    await session.commit()
    return admin


async def delete_session(session: AsyncSession, token: str | None) -> None:
    if not token:
        return
    sess = await session.scalar(select(AdminSession).where(AdminSession.token == token))
    if sess:
        await session.delete(sess)
        await session.commit()


async def delete_other_sessions(
    session: AsyncSession, admin_id: int, keep_token: str | None = None
) -> None:
    """改密后让其他设备上的会话立即失效（当前会话保留）。"""
    rows = await session.scalars(
        select(AdminSession).where(AdminSession.admin_id == admin_id)
    )
    for sess in rows:
        if keep_token and sess.token == keep_token:
            continue
        await session.delete(sess)
    await session.commit()


async def change_password(session: AsyncSession, admin: Admin, new_password: str) -> None:
    password_hash, salt = hash_password(new_password)
    admin.password_hash = password_hash
    admin.salt = salt
    admin.password_changed_at = utcnow()
    await session.commit()


# ---------- 学生端账号 ----------


async def is_admin_username(session: AsyncSession, username: str) -> bool:
    """管理员账号不能走学生端登录。"""
    row = await session.scalar(
        select(Admin).where(func.lower(Admin.username) == username.strip().lower())
    )
    return row is not None


async def get_student_account(
    session: AsyncSession, username: str
) -> StudentAccount | None:
    return await session.scalar(
        select(StudentAccount).where(
            func.lower(StudentAccount.username) == username.strip().lower()
        )
    )


async def ensure_student_account(
    session: AsyncSession, username: str
) -> StudentAccount | None:
    """首次用洛谷用户名登录时创建学生账号，初始密码同用户名。"""
    username = username.strip()
    account = await get_student_account(session, username)
    if account:
        return account

    student = await session.scalar(
        select(Student).where(func.lower(Student.luogu_name) == username.lower())
    )
    if student is None:
        return None

    # 一个洛谷账号只允许一个学生端账号；已有账号直接复用，避免同一人
    # 因跨团队档案不同而重复建账号、数据分散。
    uid = int(student.luogu_uid or 0)
    if uid:
        account = await session.scalar(
            select(StudentAccount).where(StudentAccount.luogu_uid == uid)
        )
        if account:
            return account

    # 禁止学生账号与家长账号重名：若已有同名家长账号，不自动建学生账号，
    # 由统一登录流程转去匹配家长账号。
    parent_same = await session.scalar(
        select(ParentAccount.id).where(func.lower(ParentAccount.username) == username.lower())
    )
    if parent_same:
        return None

    password_hash, salt = hash_password(username)
    account = StudentAccount(
        student_id=student.id,
        luogu_uid=uid,
        username=username,
        password_hash=password_hash,
        salt=salt,
        must_change_password=True,
        profile_completed=False,
    )
    session.add(account)
    await session.commit()
    return account


async def is_student_login_suspended(
    session: AsyncSession, account: StudentAccount
) -> bool:
    """退队学生的学生/家长登录是否暂停。

    以洛谷 uid 为准：只要该 uid 下还有任意在队学生档案就允许登录；
    全部档案都已标记退队（left_team=True）时暂停登录，教师恢复在队后自动解封。
    """
    uid = int(getattr(account, "luogu_uid", 0) or 0)
    if uid:
        active = await session.scalar(
            select(Student.id)
            .where(Student.luogu_uid == uid, Student.left_team.is_(False))
            .limit(1)
        )
        return active is None
    student = await session.get(Student, account.student_id)
    return student is None or bool(student.left_team)


async def is_parent_login_suspended(
    session: AsyncSession, parent: ParentAccount
) -> bool:
    """家长账号随绑定学生一并暂停（教师恢复学生后自动解封）。"""
    account = await session.get(StudentAccount, parent.student_account_id)
    if account is None:
        return True
    return await is_student_login_suspended(session, account)


async def create_student_session(session: AsyncSession, account_id: int) -> str:
    token = secrets.token_urlsafe(32)
    session.add(
        StudentSession(
            token=token,
            account_id=account_id,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=SESSION_HOURS),
        )
    )
    await session.commit()
    return token


async def get_student_session_account(
    session: AsyncSession, token: str | None
) -> StudentAccount | None:
    if not token:
        return None
    account = await session.scalar(
        select(StudentAccount)
        .join(StudentSession, StudentSession.account_id == StudentAccount.id)
        .where(StudentSession.token == token)
    )
    if account is None:
        return None
    sess = await session.scalar(select(StudentSession).where(StudentSession.token == token))
    if sess is None:
        return None
    expires = sess.expires_at
    if expires.tzinfo:
        expires = expires.astimezone(timezone.utc).replace(tzinfo=None)
    if expires < datetime.utcnow():
        await session.delete(sess)
        await session.commit()
        return None
    if await is_student_login_suspended(session, account):
        # 退队后立刻让该学生所有设备下线；教师恢复在队后可重新登录
        await session.execute(
            text("DELETE FROM student_sessions WHERE account_id = :aid"),
            {"aid": account.id},
        )
        await session.commit()
        return None
    sess.last_seen_at = utcnow()
    await session.commit()
    return account


async def delete_student_session(session: AsyncSession, token: str | None) -> None:
    if not token:
        return
    sess = await session.scalar(select(StudentSession).where(StudentSession.token == token))
    if sess:
        await session.delete(sess)
        await session.commit()


async def delete_student_sessions(session: AsyncSession, account_id: int) -> None:
    """管理员重置密码后，让该学生所有设备立即下线。"""
    rows = await session.scalars(
        select(StudentSession).where(StudentSession.account_id == account_id)
    )
    for sess in rows:
        await session.delete(sess)
    await session.commit()


async def change_student_password(
    session: AsyncSession, account: StudentAccount, new_password: str
) -> None:
    password_hash, salt = hash_password(new_password)
    account.password_hash = password_hash
    account.salt = salt
    account.password_changed_at = utcnow()
    await session.commit()
