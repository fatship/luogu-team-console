"""兴趣组活动与签到服务：IP/MAC 采集、签到名册初始化、过期自动结束。"""

from __future__ import annotations

import asyncio
import ipaddress
import re
from datetime import datetime, timezone
from typing import Optional

from fastapi import Request
from sqlalchemy import select

from ..models import (
    ActivityCheckin,
    GroupActivity,
    InterestGroupMember,
    Student,
)
from .clock import utc_naive_now

STATUS_LABELS = {
    "pending": "待处理",
    "present": "已签到",
    "personal_leave": "事假",
    "sick_leave": "病假",
    "unexcused": "未请假",
}
SOURCE_LABELS = {
    "student": "学生签到",
    "parent": "家长请假",
    "teacher": "教师登记",
    "system": "系统初始化",
}
ACTIVITY_STATUS_LABELS = {
    "draft": "未开始签到",
    "open": "签到中",
    "closed": "已结束",
}
TEACHER_ABSENCE_STATUSES = ("personal_leave", "sick_leave", "unexcused")


def client_ip(request: Request) -> str:
    """取客户端真实 IP（兼容反向代理）。"""
    xff = request.headers.get("x-forwarded-for", "")
    if xff:
        first = xff.split(",")[0].strip()
        if first:
            return first[:64]
    xri = (request.headers.get("x-real-ip") or "").strip()
    if xri:
        return xri[:64]
    return (request.client.host if request.client else "")[:64]


def _normalize_mac(raw: str) -> str:
    value = (raw or "").strip().upper().replace("-", ":")
    if re.fullmatch(r"([0-9A-F]{2}:){5}[0-9A-F]{2}", value):
        return value
    value = re.sub(r"[^0-9A-F]", "", value)
    if len(value) == 12:
        return ":".join(value[i:i + 2] for i in range(0, 12, 2))
    return ""


async def lookup_mac_by_ip(ip: str) -> str:
    """尽力按 IP 通过本机 ARP 缓存反查 MAC。

    浏览器出于隐私限制无法读取客户端 MAC 地址；在局域网内部署时，
    服务器 ARP 表通常能查到同网段设备的 MAC。跨网段或查不到时返回空串，
    由前端提示「浏览器无法自动读取，可手动填写」。
    """
    ip = (ip or "").strip()
    if not ip:
        return ""
    try:
        ipaddress.ip_address(ip)
    except ValueError:
        return ""
    if ip.startswith("127."):
        return ""

    # Linux 服务器：/proc/net/arp 最轻量
    try:
        with open("/proc/net/arp", "r", encoding="utf-8", errors="ignore") as f:
            for line in f.readlines()[1:]:
                parts = line.split()
                if len(parts) >= 4 and parts[0] == ip and parts[3] != "00:00:00:00:00:00":
                    return _normalize_mac(parts[3])
    except OSError:
        pass

    # Windows 开发机 / 其他系统：arp -a 解析
    try:
        proc = await asyncio.create_subprocess_exec(
            "arp", "-a",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=2.0)
        text = out.decode("utf-8", "replace")
        pattern = re.compile(
            r"^\s*(?:[^ ]+\s+)?\(?" + re.escape(ip) + r"\)?\s+"
            r"([0-9a-fA-F]{2}[-:][0-9a-fA-F]{2}[-:][0-9a-fA-F]{2}"
            r"[-:][0-9a-fA-F]{2}[-:][0-9a-fA-F]{2}[-:][0-9a-fA-F]{2})",
            re.MULTILINE,
        )
        m = pattern.search(text)
        if m:
            return _normalize_mac(m.group(1))
    except (OSError, asyncio.TimeoutError):
        pass
    return ""


async def member_uid_map(session, group_id: int) -> dict[int, int]:
    """兴趣组成员 uid -> representative student_id（按 uid 去重）。"""
    rows = (
        await session.execute(
            select(InterestGroupMember.luogu_uid, InterestGroupMember.student_id)
            .where(
                InterestGroupMember.group_id == group_id,
                InterestGroupMember.luogu_uid > 0,
            )
            .order_by(InterestGroupMember.id)
        )
    ).all()
    return {int(uid): int(sid) for uid, sid in rows if uid and sid}


async def ensure_checkins(session, activity: GroupActivity) -> list[ActivityCheckin]:
    """确保活动已有全体组员的签到行（幂等，仅补缺失）。"""
    uid_map = await member_uid_map(session, activity.group_id)
    existing = set(
        (
            await session.scalars(
                select(ActivityCheckin.luogu_uid).where(
                    ActivityCheckin.activity_id == activity.id
                )
            )
        ).all()
    )
    added = False
    for uid, sid in uid_map.items():
        if uid in existing:
            continue
        session.add(
            ActivityCheckin(
                activity_id=activity.id,
                luogu_uid=uid,
                student_id=sid,
                status="pending",
                source="system",
            )
        )
        added = True
    if added:
        await session.flush()
    return (
        await session.scalars(
            select(ActivityCheckin).where(
                ActivityCheckin.activity_id == activity.id
            )
        )
    ).all()


async def auto_close_expired(session) -> int:
    """把超过签到截止时间仍为 open 的活动自动置为 closed。"""
    now = utc_naive_now()
    rows = (
        await session.scalars(
            select(GroupActivity).where(
                GroupActivity.status == "open",
                GroupActivity.checkin_deadline_at.is_not(None),
                GroupActivity.checkin_deadline_at <= now,
            )
        )
    ).all()
    for a in rows:
        a.status = "closed"
        a.closed_at = now
    if rows:
        await session.commit()
    return len(rows)


def china_now_str() -> str:
    from .clock import CHINA_TZ

    return datetime.now(CHINA_TZ).strftime("%Y-%m-%d %H:%M:%S")
