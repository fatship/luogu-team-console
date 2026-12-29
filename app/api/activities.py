"""兴趣组活动与签到接口（管理端 / 学生端 / 家长端三端联动）。

- 管理端：新建活动、开始签到（设置有效时长）、实时签到状态、结束签到、
  签到矩阵、教师补录缺席原因（事假 / 病假 / 未请假）。
- 学生端：登录后自动提示签到；签到记录 IP 与主机 MAC（ARP 自动反查或手动填写）。
- 家长端：学生无法签到时，家长可代请假（事假 / 病假 + 说明）。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import async_session
from ..models import (
    ActivityCheckin,
    GroupActivity,
    InterestGroup,
    InterestGroupMember,
    Student,
    StudentAccount,
)
from ..services import activity as activity_service
from ..services import auth as auth_service
from ..services import parents as parent_service
from ..services.clock import CHINA_TZ, to_china, to_utc_naive, utc_naive_now

router = APIRouter(tags=["activities"])


async def get_session() -> AsyncSession:
    async with async_session() as session:
        yield session


# ---------- 输入模型 ----------


class ActivityIn(BaseModel):
    title: str = Field(default="", max_length=200)
    activity_date: str = Field(min_length=10, max_length=10)  # YYYY-MM-DD
    start_time: str = Field(min_length=5, max_length=5)  # HH:MM
    duration_minutes: int = Field(default=90, ge=5, le=1440)
    checkin_minutes: int = Field(default=activity_service.CHECKIN_DEFAULT_MINUTES, ge=1, le=480)


class StartCheckinIn(BaseModel):
    checkin_minutes: int = Field(default=15, ge=1, le=480)


class AbsenceIn(BaseModel):
    status: str
    note: str = Field(default="", max_length=500)


class BatchAbsenceIn(BaseModel):
    items: list[dict]


class StudentCheckinIn(BaseModel):
    mac_address: str = Field(default="", max_length=40)


class ParentLeaveIn(BaseModel):
    status: str = Field(default="sick_leave", max_length=20)
    note: str = Field(default="", max_length=500)


# ---------- 内部工具 ----------


def _validate_date_time(date_str: str, time_str: str) -> None:
    try:
        datetime.strptime(date_str, "%Y-%m-%d")
        datetime.strptime(time_str, "%H:%M")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="日期或时间格式不正确") from exc


async def _admin_group(session: AsyncSession, group_id: int, admin_id: int) -> InterestGroup:
    group = await session.get(InterestGroup, int(group_id))
    if group is None or (group.owner_admin_id or 0) != int(admin_id):
        raise HTTPException(status_code=404, detail="兴趣组不存在")
    return group


async def _get_activity(session: AsyncSession, activity_id: int) -> GroupActivity:
    a = await session.get(GroupActivity, int(activity_id))
    if a is None:
        raise HTTPException(status_code=404, detail="活动不存在")
    return a


async def _student_account(request: Request, session: AsyncSession) -> StudentAccount:
    account = await auth_service.get_student_session_account(
        session, request.cookies.get("student_session")
    )
    if account is None:
        raise HTTPException(status_code=401, detail="学生登录已失效")
    return account


async def _student_uid(session: AsyncSession, account: StudentAccount) -> int:
    return int(getattr(account, "luogu_uid", 0) or 0)


async def _parent_child_uid(request: Request, session: AsyncSession) -> int:
    from ..api.parent import COOKIE_NAME as PARENT_COOKIE

    parent = await parent_service.get_session_parent(
        session, request.cookies.get(PARENT_COOKIE)
    )
    if parent is None:
        raise HTTPException(status_code=401, detail="家长登录已失效")
    ctx = await parent_service.child_context(session, parent)
    return int(ctx.get("luogu_uid") or 0)


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() if dt else None


def _beijing_iso(dt: Optional[datetime]) -> Optional[str]:
    return to_china(dt).isoformat() if dt else None


async def _counts(session: AsyncSession, activity_id: int) -> dict:
    rows = (
        await session.scalars(
            select(ActivityCheckin.status).where(
                ActivityCheckin.activity_id == activity_id
            )
        )
    ).all()
    counts = {k: 0 for k in activity_service.STATUS_LABELS}
    for s in rows:
        counts[s] = counts.get(s, 0) + 1
    counts["total"] = len(rows)
    return counts


async def _activity_out(session: AsyncSession, a: GroupActivity, with_counts: bool = True) -> dict:
    start_utc = activity_service.activity_start_utc(a)
    leave_dl = activity_service.leave_deadline_utc(a)
    start_at = to_china(start_utc).isoformat() if start_utc else None
    leave_deadline = to_china(leave_dl).isoformat() if leave_dl else None
    out = {
        "id": a.id,
        "group_id": a.group_id,
        "title": a.title or f"{a.activity_date} 活动",
        "activity_date": a.activity_date,
        "start_time": a.start_time,
        "duration_minutes": a.duration_minutes,
        "status": a.status,
        "status_label": activity_service.ACTIVITY_STATUS_LABELS.get(a.status, a.status),
        "start_at": start_at,
        "checkin_minutes": a.checkin_minutes,
        "checkin_start_at": _beijing_iso(a.checkin_started_at) or start_at,
        "checkin_deadline_at": _iso(a.checkin_deadline_at),
        "leave_deadline_at": leave_deadline,
        "leave_editable": activity_service.leave_editable(a),
        "closed_at": _iso(a.closed_at),
        "created_at": _iso(a.created_at),
        "server_time": activity_service.china_now_str(),
    }
    if with_counts:
        out["counts"] = await _counts(session, a.id)
    return out


async def _checkins_out(session: AsyncSession, activity_id: int) -> list[dict]:
    rows = (
        await session.execute(
            select(ActivityCheckin, Student)
            .outerjoin(Student, Student.id == ActivityCheckin.student_id)
            .where(ActivityCheckin.activity_id == activity_id)
            .order_by(ActivityCheckin.id)
        )
    ).all()
    out = []
    for c, stu in rows:
        out.append({
            "id": c.id,
            "luogu_uid": c.luogu_uid,
            "student_id": c.student_id,
            "name": (stu.name if stu else "") or "",
            "grade": (stu.grade if stu else "") or "待确定",
            "class_name": (stu.class_name if stu else "") or "待确定",
            "luogu_name": (stu.luogu_name if stu else "") or "",
            "status": c.status,
            "status_label": activity_service.STATUS_LABELS.get(c.status, c.status),
            "source": c.source,
            "source_label": activity_service.SOURCE_LABELS.get(c.source, c.source),
            "ip_address": c.ip_address or "",
            "mac_address": c.mac_address or "",
            "checkin_at": _beijing_iso(c.checkin_at),
            "note": c.note or "",
        })
    return out


async def _is_group_member(session: AsyncSession, group_id: int, uid: int) -> bool:
    return bool(
        await session.scalar(
            select(InterestGroupMember.id).where(
                InterestGroupMember.group_id == group_id,
                InterestGroupMember.luogu_uid == uid,
            )
        )
    )


# ================= 管理端 =================


@router.get("/api/groups/{group_id}/activities")
async def list_group_activities(
    group_id: int,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    await _admin_group(session, group_id, getattr(request.state, "admin_id", 0))
    await activity_service.sync_activity_status(session)
    rows = (
        await session.scalars(
            select(GroupActivity)
            .where(GroupActivity.group_id == group_id)
            .order_by(GroupActivity.activity_date.desc(), GroupActivity.start_time.desc(), GroupActivity.id.desc())
        )
    ).all()
    items = [await _activity_out(session, a) for a in rows]
    return {"ok": True, "activities": items, "server_time": activity_service.china_now_str()}


@router.post("/api/groups/{group_id}/activities")
async def create_group_activity(
    group_id: int,
    payload: ActivityIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    await _admin_group(session, group_id, getattr(request.state, "admin_id", 0))
    _validate_date_time(payload.activity_date, payload.start_time)
    a = GroupActivity(
        group_id=group_id,
        title=payload.title.strip() or f"{payload.activity_date} 活动",
        activity_date=payload.activity_date,
        start_time=payload.start_time,
        duration_minutes=payload.duration_minutes,
        checkin_minutes=payload.checkin_minutes,
        status="draft",
        created_by=getattr(request.state, "admin_id", None),
    )
    session.add(a)
    await session.flush()
    # 建立活动即生成全体组员名册：学生/家长端立即可见，家长可提前请假
    await activity_service.ensure_checkins(session, a)
    await session.commit()
    await activity_service.sync_activity_status(session)
    await session.refresh(a)
    leave_dl = activity_service.leave_deadline_china_iso(a)
    return {
        "ok": True,
        "activity": await _activity_out(session, a),
        "message": "活动已创建，学生与家长端已可见",
        "leave_deadline_at": leave_dl,
    }


@router.get("/api/activities/{activity_id}")
async def get_activity_detail(
    activity_id: int,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    a = await _get_activity(session, activity_id)
    await _admin_group(session, a.group_id, getattr(request.state, "admin_id", 0))
    await activity_service.auto_close_expired(session)
    await session.refresh(a)
    # v0.18.3：开启签到后才加入兴趣组的成员，打开明细/矩阵时补齐其待签到行
    if a.status == "open":
        await activity_service.ensure_checkins(session, a)
        await session.commit()
    return {
        "ok": True,
        "activity": await _activity_out(session, a),
        "checkins": await _checkins_out(session, a.id),
    }


@router.post("/api/activities/{activity_id}/start-checkin")
async def start_checkin(
    activity_id: int,
    payload: StartCheckinIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    a = await _get_activity(session, activity_id)
    await _admin_group(session, a.group_id, getattr(request.state, "admin_id", 0))
    if a.status == "closed":
        raise HTTPException(status_code=400, detail="该活动签到已结束，无法再次开启")
    now = utc_naive_now()
    start = activity_service.activity_start_utc(a)
    a.checkin_minutes = payload.checkin_minutes
    await activity_service.ensure_checkins(session, a)
    if start is not None and now < start:
        # 早于活动开始时间：预约签到窗口，到点由 sync_activity_status 自动开放
        a.status = "draft"
        a.checkin_started_at = start
        a.checkin_deadline_at = start + timedelta(minutes=payload.checkin_minutes)
        msg = (
            f"已设置签到窗口，活动开始时间（{a.activity_date} {a.start_time}）起 "
            f"{payload.checkin_minutes} 分钟内学生可签到"
        )
    else:
        a.status = "open"
        a.checkin_started_at = now
        a.checkin_deadline_at = now + timedelta(minutes=payload.checkin_minutes)
        msg = f"已开启签到，{payload.checkin_minutes} 分钟内有效"
    await session.commit()
    return {
        "ok": True,
        "activity": await _activity_out(session, a),
        "message": msg,
    }


@router.post("/api/activities/{activity_id}/close")
async def close_checkin(
    activity_id: int,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    a = await _get_activity(session, activity_id)
    await _admin_group(session, a.group_id, getattr(request.state, "admin_id", 0))
    if a.status == "closed":
        return {"ok": True, "message": "活动已结束", "activity": await _activity_out(session, a)}
    a.status = "closed"
    a.closed_at = utc_naive_now()
    await session.commit()
    return {"ok": True, "activity": await _activity_out(session, a), "message": "签到已结束，可为未签到学生设置原因"}


@router.delete("/api/activities/{activity_id}")
async def delete_activity(
    activity_id: int,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    """删除活动及其全部签到明细（含签到矩阵中的对应列）。"""
    a = await _get_activity(session, activity_id)
    await _admin_group(session, a.group_id, getattr(request.state, "admin_id", 0))
    title = a.title or f"{a.activity_date} 活动"
    await session.execute(delete(ActivityCheckin).where(ActivityCheckin.activity_id == a.id))
    await session.delete(a)
    await session.commit()
    return {"ok": True, "message": f"已删除活动「{title}」及其签到记录"}


@router.put("/api/activities/{activity_id}/checkins/{checkin_id}")
async def set_checkin_reason(
    activity_id: int,
    checkin_id: int,
    payload: AbsenceIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    a = await _get_activity(session, activity_id)
    await _admin_group(session, a.group_id, getattr(request.state, "admin_id", 0))
    if a.status != "closed":
        raise HTTPException(status_code=400, detail="请在签到结束后再设置缺席原因")
    if payload.status not in activity_service.TEACHER_ABSENCE_STATUSES:
        raise HTTPException(status_code=400, detail="原因只能是事假、病假或未请假")
    c = await session.get(ActivityCheckin, checkin_id)
    if c is None or c.activity_id != a.id:
        raise HTTPException(status_code=404, detail="签到记录不存在")
    c.status = payload.status
    c.source = "teacher"
    c.note = payload.note.strip()
    await session.commit()
    return {"ok": True, "message": "已更新原因"}


@router.put("/api/activities/{activity_id}/absences")
async def set_absences_batch(
    activity_id: int,
    payload: BatchAbsenceIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    a = await _get_activity(session, activity_id)
    await _admin_group(session, a.group_id, getattr(request.state, "admin_id", 0))
    if a.status != "closed":
        raise HTTPException(status_code=400, detail="请在签到结束后再设置缺席原因")
    uid_map = await activity_service.member_uid_map(session, a.group_id)
    existing = {
        int(c.luogu_uid): c
        for c in (
            await session.scalars(
                select(ActivityCheckin).where(ActivityCheckin.activity_id == a.id)
            )
        ).all()
    }
    updated = 0
    for item in payload.items:
        try:
            uid = int(item.get("luogu_uid") or 0)
        except (TypeError, ValueError):
            continue
        status = str(item.get("status") or "")
        if status not in activity_service.TEACHER_ABSENCE_STATUSES or uid not in uid_map:
            continue
        c = existing.get(uid)
        if c is None:
            c = ActivityCheckin(
                activity_id=a.id, luogu_uid=uid, student_id=uid_map[uid],
                status=status, source="teacher", note=str(item.get("note") or "")[:500],
            )
            session.add(c)
            existing[uid] = c
        else:
            c.status = status
            c.source = "teacher"
            c.note = str(item.get("note") or "").strip()[:500]
        updated += 1
    await session.commit()
    return {"ok": True, "updated": updated, "message": f"已登记 {updated} 条原因"}


@router.get("/api/groups/{group_id}/activity-matrix")
async def get_activity_matrix(
    group_id: int,
    request: Request,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    session: AsyncSession = Depends(get_session),
):
    """签到矩阵：行=学生，列=活动，单元格=出勤/请假/缺席状态。

    教师可设定统计开始日期与结束日期（按北京时间活动日期过滤）。
    """
    await _admin_group(session, group_id, getattr(request.state, "admin_id", 0))
    await activity_service.sync_activity_status(session)
    if start_date:
        _validate_date_time(start_date, "00:00")
    if end_date:
        _validate_date_time(end_date, "00:00")
    uid_map = await activity_service.member_uid_map(session, group_id)
    query = select(GroupActivity).where(GroupActivity.group_id == group_id)
    if start_date:
        query = query.where(GroupActivity.activity_date >= start_date)
    if end_date:
        query = query.where(GroupActivity.activity_date <= end_date)
    activities = (
        await session.scalars(
            query.order_by(GroupActivity.activity_date, GroupActivity.start_time, GroupActivity.id)
        )
    ).all()
    aids = [a.id for a in activities]
    checkins = (
        (await session.scalars(
            select(ActivityCheckin).where(ActivityCheckin.activity_id.in_(aids))
        )).all()
        if aids else []
    )
    cell_map: dict[tuple[int, int], dict] = {
        (c.luogu_uid, c.activity_id): {
            "status": c.status,
            "label": activity_service.STATUS_LABELS.get(c.status, c.status),
            "source": c.source,
            "ip_address": c.ip_address,
            "mac_address": c.mac_address,
            "note": c.note,
        }
        for c in checkins
    }
    students = (
        (await session.scalars(
            select(Student).where(Student.luogu_uid.in_(list(uid_map)))
        )).all()
        if uid_map else []
    )
    rep: dict[int, Student] = {}
    for s in students:
        cur = rep.get(int(s.luogu_uid))
        if cur is None or (cur.grade == "待确定" and s.grade != "待确定"):
            rep[int(s.luogu_uid)] = s
    student_rows = [
        {
            "luogu_uid": uid,
            "name": (rep.get(uid).name if uid in rep else "") or "",
            "grade": (rep.get(uid).grade if uid in rep else "") or "待确定",
            "class_name": (rep.get(uid).class_name if uid in rep else "") or "待确定",
            "luogu_name": (rep.get(uid).luogu_name if uid in rep else "") or "",
        }
        for uid in sorted(uid_map)
    ]
    cells = {
        str(row["luogu_uid"]): {
            str(a.id): cell_map.get((row["luogu_uid"], a.id), {
                "status": "pending", "label": "待处理", "source": "",
                "ip_address": "", "mac_address": "", "note": "",
            })
            for a in activities
        }
        for row in student_rows
    }
    return {
        "ok": True,
        "start_date": start_date or "",
        "end_date": end_date or "",
        "activities": [await _activity_out(session, a, with_counts=False) for a in activities],
        "students": student_rows,
        "cells": cells,
    }


# ================= 学生端 =================


@router.get("/api/student/activities/pending")
async def student_pending_activities(
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    account = await _student_account(request, session)
    uid = await _student_uid(session, account)
    if not uid:
        return {"ok": True, "pending": [], "server_time": activity_service.china_now_str()}
    await activity_service.sync_activity_status(session)
    now = utc_naive_now()
    gids = (
        await session.scalars(
            select(InterestGroupMember.group_id).where(
                InterestGroupMember.luogu_uid == uid
            )
        )
    ).all()
    if not gids:
        return {"ok": True, "pending": [], "server_time": activity_service.china_now_str()}
    rows = (
        await session.execute(
            select(GroupActivity, InterestGroup)
            .join(InterestGroup, InterestGroup.id == GroupActivity.group_id)
            .where(
                GroupActivity.group_id.in_(list(dict.fromkeys(gids))),
                GroupActivity.status == "open",
            )
            .order_by(GroupActivity.checkin_deadline_at)
        )
    ).all()
    pending = []
    for a, g in rows:
        start = activity_service.activity_start_utc(a)
        # 学生只能在活动设定开始时间之后签到
        if start is not None and now < start:
            continue
        # v0.18.3：签到开启后新加入的成员，登录时补齐待签到行
        await activity_service.ensure_checkins(session, a)
        c = await session.scalar(
            select(ActivityCheckin).where(
                ActivityCheckin.activity_id == a.id,
                ActivityCheckin.luogu_uid == uid,
            )
        )
        if c and c.status != "pending":
            continue
        pending.append({
            "activity_id": a.id,
            "group_name": g.name,
            "title": a.title,
            "activity_date": a.activity_date,
            "start_time": a.start_time,
            "duration_minutes": a.duration_minutes,
            "checkin_minutes": a.checkin_minutes,
            "start_at": to_china(start).isoformat() if start else None,
            "checkin_deadline_at": _beijing_iso(a.checkin_deadline_at),
        })
    await session.commit()
    return {"ok": True, "pending": pending, "server_time": activity_service.china_now_str()}


@router.get("/api/student/activities")
async def student_activity_history(
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    """学生端月历用：所在兴趣组的全部活动（教师创建后立即可见），附本人状态。"""
    account = await _student_account(request, session)
    uid = await _student_uid(session, account)
    if not uid:
        return {"ok": True, "items": [], "server_time": activity_service.china_now_str()}
    await activity_service.sync_activity_status(session)
    rows = (
        await session.execute(
            select(GroupActivity, InterestGroup)
            .join(InterestGroup, InterestGroup.id == GroupActivity.group_id)
            .join(InterestGroupMember, InterestGroupMember.group_id == InterestGroup.id)
            .where(InterestGroupMember.luogu_uid == uid)
            .order_by(GroupActivity.activity_date.desc(), GroupActivity.start_time.desc(), GroupActivity.id.desc())
        )
    ).all()
    seen = set()
    items = []
    for a, g in rows:
        if a.id in seen:
            continue
        seen.add(a.id)
        c = await session.scalar(
            select(ActivityCheckin).where(
                ActivityCheckin.activity_id == a.id,
                ActivityCheckin.luogu_uid == uid,
            )
        )
        status = c.status if c else "pending"
        items.append({
            "activity_id": a.id,
            "group_id": a.group_id,
            "group_name": g.name,
            "title": a.title,
            "activity_date": a.activity_date,
            "start_time": a.start_time,
            "duration_minutes": a.duration_minutes,
            "activity_status": a.status,
            "status": status,
            "status_label": activity_service.STATUS_LABELS.get(status, status),
            "source": c.source if c else "",
            "start_at": _beijing_iso(activity_service.activity_start_utc(a)),
            "checkin_minutes": a.checkin_minutes,
            "checkin_deadline_at": _beijing_iso(a.checkin_deadline_at),
            "checkin_at": _beijing_iso(c.checkin_at) if c else None,
            "ip_address": (c.ip_address or "") if c else "",
            "mac_address": (c.mac_address or "") if c else "",
            "note": (c.note or "") if c else "",
        })
    return {"ok": True, "items": items, "server_time": activity_service.china_now_str()}


@router.post("/api/student/activities/{activity_id}/checkin")
async def student_checkin(
    activity_id: int,
    payload: StudentCheckinIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    account = await _student_account(request, session)
    uid = await _student_uid(session, account)
    if not uid:
        raise HTTPException(status_code=400, detail="账号未绑定洛谷 uid")
    a = await _get_activity(session, activity_id)
    await activity_service.sync_activity_status(session)
    await session.refresh(a)
    now = utc_naive_now()
    start = activity_service.activity_start_utc(a)
    if start is not None and now < start:
        raise HTTPException(
            status_code=400,
            detail=f"活动尚未开始，{a.activity_date} {a.start_time} 起可签到",
        )
    if a.status != "open":
        raise HTTPException(status_code=400, detail="当前活动未开启签到或已结束")
    if a.checkin_deadline_at and now > to_utc_naive(a.checkin_deadline_at):
        raise HTTPException(status_code=400, detail="已超过签到有效时间")
    if not await _is_group_member(session, a.group_id, uid):
        raise HTTPException(status_code=403, detail="你不是该兴趣组成员，无法签到")

    ip = activity_service.client_ip(request)
    mac = await activity_service.lookup_mac_by_ip(ip)
    if not mac and payload.mac_address:
        # 浏览器无法自动读 MAC，同网段 ARP 未命中时允许手动填写
        mac = _clean_mac(payload.mac_address)
    c = await session.scalar(
        select(ActivityCheckin).where(
            ActivityCheckin.activity_id == a.id,
            ActivityCheckin.luogu_uid == uid,
        )
    )
    if c and c.status == "present":
        return {"ok": True, "message": "你已完成签到，无需重复签到"}
    if c is None:
        uid_map = await activity_service.member_uid_map(session, a.group_id)
        c = ActivityCheckin(
            activity_id=a.id, luogu_uid=uid, student_id=uid_map.get(uid),
        )
        session.add(c)
    c.status = "present"
    c.source = "student"
    c.ip_address = ip
    c.mac_address = mac
    c.checkin_at = utc_naive_now()
    c.note = ""
    await session.commit()
    return {
        "ok": True,
        "message": "签到成功",
        "ip_address": ip,
        "mac_address": mac,
    }


def _clean_mac(raw: str) -> str:
    import re

    value = (raw or "").strip().upper().replace("-", ":")
    if re.fullmatch(r"([0-9A-F]{2}:){5}[0-9A-F]{2}", value):
        return value
    digits = re.sub(r"[^0-9A-F]", "", value)
    if len(digits) == 12:
        return ":".join(digits[i:i + 2] for i in range(0, 12, 2))
    return ""


# ================= 家长端 =================


@router.get("/api/parent/activities")
async def parent_activities(
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    """家长端月历用：孩子所在兴趣组的全部活动（教师创建后立即可见）。"""
    uid = await _parent_child_uid(request, session)
    if not uid:
        return {"ok": True, "items": [], "server_time": activity_service.china_now_str()}
    await activity_service.sync_activity_status(session)
    gids = (
        await session.scalars(
            select(InterestGroupMember.group_id).where(
                InterestGroupMember.luogu_uid == uid
            )
        )
    ).all()
    if not gids:
        return {"ok": True, "items": [], "server_time": activity_service.china_now_str()}
    rows = (
        await session.execute(
            select(GroupActivity, InterestGroup)
            .join(InterestGroup, InterestGroup.id == GroupActivity.group_id)
            .where(GroupActivity.group_id.in_(list(dict.fromkeys(gids))))
            .order_by(GroupActivity.activity_date.desc(), GroupActivity.start_time.desc(), GroupActivity.id.desc())
        )
    ).all()
    seen = set()
    items = []
    for a, g in rows:
        if a.id in seen:
            continue
        seen.add(a.id)
        c = await session.scalar(
            select(ActivityCheckin).where(
                ActivityCheckin.activity_id == a.id,
                ActivityCheckin.luogu_uid == uid,
            )
        )
        my_status = c.status if c else "pending"
        editable = activity_service.leave_editable(a)
        can_leave = editable and a.status != "closed" and my_status != "present"
        if c and c.source == "teacher":
            can_leave = False
        can_cancel = bool(c and c.source == "parent" and my_status in ("personal_leave", "sick_leave") and editable)
        items.append({
            "activity_id": a.id,
            "group_id": a.group_id,
            "group_name": g.name,
            "title": a.title,
            "activity_date": a.activity_date,
            "start_time": a.start_time,
            "duration_minutes": a.duration_minutes,
            "status": a.status,
            "status_label": activity_service.ACTIVITY_STATUS_LABELS.get(a.status, a.status),
            "start_at": _beijing_iso(activity_service.activity_start_utc(a)),
            "checkin_minutes": a.checkin_minutes,
            "checkin_deadline_at": _beijing_iso(a.checkin_deadline_at),
            "leave_deadline_at": activity_service.leave_deadline_china_iso(a),
            "leave_editable": editable,
            "can_leave": can_leave,
            "can_cancel_leave": can_cancel,
            "my_status": my_status,
            "my_status_label": activity_service.STATUS_LABELS.get(my_status, "待处理"),
            "source": (c.source if c else ""),
            "source_label": activity_service.SOURCE_LABELS.get(c.source, "") if c else "",
            "note": (c.note or "") if c else "",
            "ip_address": (c.ip_address or "") if c else "",
        })
    return {"ok": True, "items": items, "server_time": activity_service.china_now_str()}


def _check_parent_leave_allowed(a: GroupActivity, c: Optional[ActivityCheckin], status: str) -> None:
    """家长请假 / 修改 / 撤销的统一校验：活动开始前 30 分钟截止。"""
    if a.status == "closed":
        raise HTTPException(status_code=400, detail="活动已结束，无法修改请假")
    if not activity_service.leave_editable(a):
        dl = activity_service.leave_deadline_china_iso(a)
        raise HTTPException(
            status_code=400,
            detail=f"请假修改已于活动开始前 30 分钟截止（截止 {dl}）",
        )
    if c and c.status == "present":
        raise HTTPException(status_code=400, detail="孩子已完成签到，无需请假或撤销")
    if c and c.source == "teacher":
        raise HTTPException(status_code=400, detail="教师已登记出勤结果，无法由家长修改")
    if status not in ("personal_leave", "sick_leave"):
        raise HTTPException(status_code=400, detail="请假类型只能是事假或病假")


@router.post("/api/parent/activities/{activity_id}/leave")
async def parent_leave(
    activity_id: int,
    payload: ParentLeaveIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    uid = await _parent_child_uid(request, session)
    if not uid:
        raise HTTPException(status_code=400, detail="未绑定孩子账号")
    a = await _get_activity(session, activity_id)
    await activity_service.sync_activity_status(session)
    await session.refresh(a)
    if not await _is_group_member(session, a.group_id, uid):
        raise HTTPException(status_code=403, detail="孩子不是该兴趣组成员")
    c = await session.scalar(
        select(ActivityCheckin).where(
            ActivityCheckin.activity_id == a.id,
            ActivityCheckin.luogu_uid == uid,
        )
    )
    _check_parent_leave_allowed(a, c, payload.status)
    if c is None:
        uid_map = await activity_service.member_uid_map(session, a.group_id)
        c = ActivityCheckin(
            activity_id=a.id, luogu_uid=uid, student_id=uid_map.get(uid),
        )
        session.add(c)
    c.status = payload.status
    c.source = "parent"
    c.note = payload.note.strip()
    c.ip_address = activity_service.client_ip(request)
    c.checkin_at = None
    await session.commit()
    return {
        "ok": True,
        "message": f"已代为提交{activity_service.STATUS_LABELS[payload.status]}",
    }


@router.delete("/api/parent/activities/{activity_id}/leave")
async def parent_cancel_leave(
    activity_id: int,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    """撤销家长请假：同样受活动开始前 30 分钟截止限制。"""
    uid = await _parent_child_uid(request, session)
    if not uid:
        raise HTTPException(status_code=400, detail="未绑定孩子账号")
    a = await _get_activity(session, activity_id)
    await activity_service.sync_activity_status(session)
    await session.refresh(a)
    if not await _is_group_member(session, a.group_id, uid):
        raise HTTPException(status_code=403, detail="孩子不是该兴趣组成员")
    c = await session.scalar(
        select(ActivityCheckin).where(
            ActivityCheckin.activity_id == a.id,
            ActivityCheckin.luogu_uid == uid,
        )
    )
    if c is None or c.source != "parent" or c.status not in ("personal_leave", "sick_leave"):
        raise HTTPException(status_code=400, detail="当前没有可撤销的家长请假记录")
    _check_parent_leave_allowed(a, c, "sick_leave")
    c.status = "pending"
    c.source = "system"
    c.note = ""
    c.ip_address = ""
    c.checkin_at = None
    await session.commit()
    return {"ok": True, "message": "已撤销请假，状态恢复为待处理"}
