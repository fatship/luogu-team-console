"""每日自动增量更新调度（按北京时间，在时间窗内随机选择执行时刻）。

约定：
- 每个管理员独立一份 AutoSyncConfig，默认开启，时间窗 01:00~01:10；
- 每天 calculation 一次当日随机执行时刻并落库，界面可查看；
- 自动任务只执行增量操作：成员名册 upsert、按 record_id 增量拉取提交、
  本地成绩快照、团队比赛增量同步、洛谷公开赛增量同步（仅近 30 天已结束比赛，
  已有名次自动跳过）；不做全量历史回拉、不重算已完成榜单；
- 后台主线程每 30 秒检查一次；若计划时刻已过且当天尚未执行过（例如凌晨服务未开机），
  在服务恢复后补跑一次，避免白天新提交长期滞后；同一天最多执行一次。
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
from datetime import datetime
from typing import Optional

from sqlalchemy import select

from ..db import async_session
from ..models import ROLE_TEACHER, Admin, AutoSyncConfig, Member, Student, Team, utcnow
from ..services import activity as activity_service
from ..services import luogu_contests as luogu_contest_service
from ..services import sync as sync_service
from ..services.clock import CHINA_TZ, to_china
from ..services import luogu_credentials as credential_service

logger = logging.getLogger(__name__)

DEFAULT_WINDOW_START = "01:00"
DEFAULT_WINDOW_END = "01:10"
TICK_SECONDS = 30
MISSED_WINDOW_GRACE = 15 * 60  # 超过该时长视为「错过计划时刻」，恢复后在当天补跑一次
_HHMM = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_RUN_LOCK = asyncio.Lock()
_LOOP_TASK: Optional[asyncio.Task] = None


def _hhmm_seconds(value: str) -> int:
    m = _HHMM.match((value or "").strip())
    if not m:
        raise ValueError("时间格式应为 HH:MM（00:00~23:59）")
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60


def _hhmmss_seconds(value: str) -> int:
    parts = (value or "").split(":")
    if len(parts) != 3:
        return 0
    try:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
    except ValueError:
        return 0


def validate_window(start: str, end: str) -> tuple[str, str]:
    """校验时间窗并返回规范化后的 (start, end)。"""
    s, e = (start or "").strip(), (end or "").strip()
    s_sec, e_sec = _hhmm_seconds(s), _hhmm_seconds(e)
    if e_sec <= s_sec:
        raise ValueError("结束时间必须晚于开始时间")
    return s, e


def pick_run_time(start: str, end: str) -> str:
    """在时间窗 [start, end] 内随机选一个到秒的执行时刻。"""
    s_sec = _hhmm_seconds(start)
    e_sec = _hhmm_seconds(end)
    picked = random.randint(s_sec, e_sec)
    h, rem = divmod(picked, 3600)
    m, sec = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{sec:02d}"


def config_payload(cfg: AutoSyncConfig) -> dict:
    now_bj = datetime.now(CHINA_TZ)
    today = now_bj.strftime("%Y-%m-%d")
    return {
        "ok": True,
        "enabled": bool(cfg.enabled),
        "window_start": cfg.window_start,
        "window_end": cfg.window_end,
        "run_date": cfg.run_date or today,
        "run_time": cfg.run_time if cfg.run_date == today else "",
        "last_run_at": to_china(cfg.last_run_at).isoformat() if cfg.last_run_at else None,
        "last_status": cfg.last_status or "",
        "last_message": cfg.last_message or "",
        "last_added": cfg.last_added or 0,
        "server_time": now_bj.strftime("%Y-%m-%d %H:%M:%S"),
    }


async def ensure_config(session, admin_id: int) -> AutoSyncConfig:
    cfg = await session.scalar(
        select(AutoSyncConfig).where(AutoSyncConfig.admin_id == int(admin_id))
    )
    if cfg is None:
        cfg = AutoSyncConfig(
            admin_id=int(admin_id),
            enabled=True,
            window_start=DEFAULT_WINDOW_START,
            window_end=DEFAULT_WINDOW_END,
        )
        session.add(cfg)
        await session.commit()
    return cfg


async def update_config(
    session, admin_id: int, *, enabled: bool, window_start: str, window_end: str
) -> AutoSyncConfig:
    start, end = validate_window(window_start, window_end)
    cfg = await ensure_config(session, admin_id)
    window_changed = cfg.window_start != start or cfg.window_end != end
    cfg.enabled = bool(enabled)
    cfg.window_start = start
    cfg.window_end = end
    if window_changed:
        cfg.run_date = ""
        cfg.run_time = ""
    await session.commit()
    return cfg


async def run_incremental_sync(admin_id: int, *, catchup: bool = False) -> dict:
    """执行一次该管理员名下团队的增量更新（可由调度器调用）。"""
    async with async_session() as session:
        cfg = await ensure_config(session, admin_id)
        if not cfg.enabled:
            return {"skipped": True, "reason": "disabled"}

        teams = (
            await session.scalars(
                select(Team).where(Team.owner_admin_id == int(admin_id))
            )
        ).all()
        if not teams:
            cfg.last_run_at = utcnow()
            cfg.last_status = "skipped"
            cfg.last_message = "没有归属团队，跳过自动更新"
            await session.commit()
            return {"skipped": True, "reason": "no_teams"}

        cred = await credential_service.get_credential(session, admin_id)
        client = credential_service.client_from_credential(cred)
        if client is None:
            cfg.last_run_at = utcnow()
            cfg.last_status = "error"
            cfg.last_message = "未绑定洛谷账号凭证，无法自动更新"
            await session.commit()
            return {"skipped": True, "reason": "no_credential"}

        team_ids = [t.id for t in teams]
        fetched = 0
        added = 0
        member_count = 0
        failed_uids: list[int] = []
        left_count = 0
        left_names: list[str] = []
        left_skipped: list[str] = []
        try:
            # 1) 名册增量 upsert（不做逐人主页补抓，避免 N 次额外请求），
            #    同时把洛谷团队中已删除的人自动加入退队名单（不删历史数据）
            for team in teams:
                await sync_service.sync_members(client, session, team, fetch_passed=False)
                left_res = await sync_service.mark_missing_members_left(
                    client, session, team
                )
                left_count += left_res["marked"]
                left_names.extend(left_res["names"])
                if left_res["skipped_reason"]:
                    left_skipped.append(left_res["skipped_reason"])

            # 2) 提交增量：按 uid 去重，同一 uid 跨团队只请求洛谷一次
            members = (
                await session.scalars(
                    select(Member).where(
                        Member.team_id.in_(team_ids),
                        Member.left_team.is_(False),
                        Member.graduated.is_(False),
                    )
                )
            ).all()
            by_uid: dict[int, list[Member]] = {}
            for m in members:
                by_uid.setdefault(int(m.luogu_uid), []).append(m)
            member_count = len(members)

            for i, (uid, rows) in enumerate(by_uid.items()):
                if i:
                    await asyncio.sleep(0.2)
                res = await sync_service.sync_uid_submissions(
                    client, session, uid, rows
                )
                if res.get("error"):
                    failed_uids.append(uid)
                fetched += res.get("fetched", 0)
                added += res.get("added", 0)

            # 3) 本地成绩快照（不请求洛谷）
            for team in teams:
                await sync_service.take_snapshots(session, team)

            extras: list[str] = []
            # 4) 团队比赛增量同步（列表 upsert + 新增/未同步的已结束比赛排行榜）
            try:
                tc_synced = tc_skipped = 0
                for team in teams:
                    tc = await sync_service.sync_team_contests_incremental(
                        client, session, team
                    )
                    tc_synced += tc["synced"]
                    tc_skipped += tc["skipped"]
                extras.append(f"团队比赛新同步 {tc_synced} 场（跳过 {tc_skipped} 场）")
            except Exception as tc_exc:  # noqa: BLE001
                logger.warning("自动团队比赛同步失败 admin=%s: %s", admin_id, tc_exc)
                extras.append(f"团队比赛同步失败：{str(tc_exc)[:60]}")

            # 5) 洛谷公开赛增量同步（按 uid 去重，近 30 天已结束 Rated 赛）
            try:
                seen_uids = {int(m.luogu_uid or 0) for m in members} - {0}
                pub_students: list[Student] = []
                if seen_uids:
                    by_uid = {
                        int(s.luogu_uid): s
                        for s in (
                            await session.scalars(
                                select(Student).where(Student.luogu_uid.in_(seen_uids))
                            )
                        ).all()
                    }
                    pub_students = [by_uid[u] for u in sorted(seen_uids) if u in by_uid]
                pub = await luogu_contest_service.sync_students_luogu_contests(
                    client, session, pub_students, scope="incremental"
                )
                extras.append(
                    f"公开赛新增 {pub.get('created', 0)} 条、更新 {pub.get('updated', 0)} 条"
                )
            except Exception as pub_exc:  # noqa: BLE001
                logger.warning("自动公开赛同步失败 admin=%s: %s", admin_id, pub_exc)
                extras.append(f"公开赛同步失败：{str(pub_exc)[:60]}")

            message = (
                f"增量检查 {fetched} 条提交、新增 {added} 条；"
                f"覆盖 {len(teams)} 个团队 / {len(by_uid)} 位学生；"
                + "；".join(extras)
            )
            if left_count:
                message += f"；自动标记退队 {left_count} 人（{'、'.join(left_names[:10])}）"
            elif left_skipped:
                message += "；" + "；".join(left_skipped[:2])
            if failed_uids:
                message += f"；提交同步失败 {len(failed_uids)} 人（uid: {', '.join(str(u) for u in failed_uids[:8])}）"
            if catchup:
                message += "（错过计划时刻后补跑）"
            cfg.last_status = "partial" if failed_uids else "ok"
            cfg.last_message = message
            cfg.last_added = added
        except Exception as exc:  # noqa: BLE001 - 自动任务不能拖垮服务
            logger.warning("自动增量更新失败 admin=%s: %s", admin_id, exc)
            cfg.last_status = "error"
            cfg.last_message = f"自动更新失败：{exc}"
        finally:
            await client.close()
            cfg.last_run_at = utcnow()
            await session.commit()
        return {"ok": True, "fetched": fetched, "added": added, "members": member_count}


async def _tick() -> None:
    now_bj = datetime.now(CHINA_TZ)
    today = now_bj.strftime("%Y-%m-%d")
    cur_sec = now_bj.hour * 3600 + now_bj.minute * 60 + now_bj.second

    async with async_session() as session:
        # 到期活动自动结束签到，不依赖有人打开页面
        await activity_service.auto_close_expired(session)
        # 默认开启：为每个内容管理员自动补一份默认配置，无需先打开设置页
        admin_ids = (
            await session.scalars(select(Admin.id).where(Admin.role == ROLE_TEACHER))
        ).all()
        for aid in admin_ids:
            await ensure_config(session, int(aid))
        configs = (
            await session.scalars(
                select(AutoSyncConfig).where(AutoSyncConfig.enabled.is_(True))
            )
        ).all()
        due_admin_ids: list[int] = []
        catchup_admin_ids: set[int] = set()
        for cfg in configs:
            if cfg.run_date != today:
                cfg.run_date = today
                cfg.run_time = pick_run_time(cfg.window_start, cfg.window_end)
                await session.commit()
            scheduled = _hhmmss_seconds(cfg.run_time)
            if cur_sec < scheduled:
                continue
            last_bj = to_china(cfg.last_run_at)
            if last_bj and last_bj.strftime("%Y-%m-%d") == today:
                continue
            due_admin_ids.append(int(cfg.admin_id))
            if cur_sec - scheduled > MISSED_WINDOW_GRACE:
                catchup_admin_ids.add(int(cfg.admin_id))

    for admin_id in due_admin_ids:
        async with _RUN_LOCK:
            await run_incremental_sync(admin_id, catchup=admin_id in catchup_admin_ids)


async def auto_sync_loop() -> None:
    """后台常驻调度循环；异常只记录，不中断服务。"""
    while True:
        try:
            await _tick()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("自动更新调度检查异常: %s", exc)
        await asyncio.sleep(TICK_SECONDS)


def start_loop() -> None:
    global _LOOP_TASK
    if _LOOP_TASK is None or _LOOP_TASK.done():
        _LOOP_TASK = asyncio.create_task(auto_sync_loop(), name="auto-sync-loop")


def stop_loop() -> None:
    global _LOOP_TASK
    if _LOOP_TASK is not None and not _LOOP_TASK.done():
        _LOOP_TASK.cancel()
    _LOOP_TASK = None
