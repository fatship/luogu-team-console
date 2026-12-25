"""洛谷官方 Rated 公开赛（Div.1~4）成绩自动记录。

数据来源与边界（2026-12 重构）：
- **发现比赛用官方比赛列表** `GET /contest/list?public=1`，不再依赖用户 elo 历史。
  原因：elo 历史有明显延迟，刚结束的比赛（如 379520）在 elo 里查不到，
  导致"明明参赛却同步不到"。比赛列表则实时包含最新官方赛。
- **名次来自完整榜单二进制**：每场比赛下载一次，解码出全场所有选手精确名次
  （见 app/luogu/scoreboard.py），不受 1500 名限制，且一场比赛在进程内缓存、
  供全组学生复用。
- 同步以"比赛"为单位遍历：拉取范围内的近期 Div 赛 → 每场下载榜单 →
  在该场榜单中一次查出所有目标学生的名次。因此新比赛不会再被漏掉。

评级口径（用户 2026-12 确认，按名次，与 Division 无关）：
- 第 1~100 名铜★★★、101~300 铜★★、301~500 铜★；
- 501~1000 铁★★★、1001~1500 铁★★；
- 其余名次且分数非 0：活跃度表现（active）★；
- 0 分或未参赛：不记录（并清理旧版 rank=0 的垃圾记录）。
以上均为系统自动评级，无需教练审批。
"""

from __future__ import annotations

import asyncio
import re
import time
from datetime import datetime, timedelta
from typing import Callable, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..luogu.client import LuoguClient
from ..luogu.scoreboard import Scoreboard, decode_scoreboard
from ..models import LuoguContestAward, Student

# 一场比赛下载一次完整榜单，常驻内存缓存（进程内）。
_SCOREBOARD_CACHE: dict[int, Scoreboard] = {}
_SCOREBOARD_FAIL: dict[int, float] = {}
_CACHE_RETRY_AFTER = 300  # 秒

CONTEST_LIST_PAGE_LIMIT = 30  # 官方比赛列表最多翻 30 页（每页 20 场，覆盖三年内）
DIV_SLEEP = 0.6  # 不同比赛之间的限速间隔（秒）

# 兼容旧代码引用
SCOREBOARD_SLEEP = DIV_SLEEP

_DIV_RE = re.compile(r"Div\.?\s*([1-4])", re.IGNORECASE)

# 后台同步进度回调：把当前比赛、完成数等写回状态接口。
ProgressCallback = Optional[Callable[[dict], None]]


def _report(progress: ProgressCallback, patch: dict) -> None:
    if not progress:
        return
    try:
        progress(patch)
    except Exception:
        # 进度上报失败不能影响同步主流程
        pass


def _has_valid_rank(award: Optional[LuoguContestAward]) -> bool:
    """是否已有可用的名次数据（rank 与 score 都 > 0）。"""
    return (
        award is not None
        and int(award.rank or 0) > 0
        and int(award.score or 0) > 0
    )

# 同步范围语义：month 本月 / quarter 三月内 / year 本年度 / 3years 三年内
SCOPE_LABEL = {
    "incremental": "增量",
    "month": "本月",
    "quarter": "三个月内",
    "year": "本年度",
    "3years": "三年内",
}


def parse_division(name: str) -> Optional[int]:
    m = _DIV_RE.search(name or "")
    return int(m.group(1)) if m else None


def rate_by_rank(rank: int, score: int) -> Optional[tuple[str, int]]:
    """按名次与分数给出（奖牌, 星级）；0 分/未参赛返回 None。"""
    if rank <= 0 or score <= 0:
        return None
    if rank <= 100:
        return "bronze", 3
    if rank <= 300:
        return "bronze", 2
    if rank <= 500:
        return "bronze", 1
    if rank <= 1000:
        return "iron", 3
    if rank <= 1500:
        return "iron", 2
    return "active", 1


def _to_date(ts: object) -> str:
    try:
        return datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d")
    except (TypeError, ValueError, OSError):
        return ""


def resolve_scope(
    scope: str = "", months: int = 0
) -> tuple[Optional[datetime], str]:
    """把 scope / months 解析为 (最早开赛时间, 中文标签)。

    - scope=month   本月（当月 1 日起）
    - scope=quarter 三个月内（往前 2 个月的 1 日起）
    - scope=year    本年度（当年 1 月 1 日起）
    - scope=3years  三年内（往前 35 个月的 1 日起）
    - 兼容旧 months：1/3/12/36 等，按最近 N 个自然月计算。
    - scope=incremental 增量：近 30 天已结束比赛，配合「已有名次自动跳过」实现增量更新；
    - 均未指定则返回 (None, "全部")，表示不限。
    """
    now = datetime.now()
    if scope == "incremental":
        return now - timedelta(days=30), "增量（近30天）"
    if scope in SCOPE_LABEL:
        if scope == "year":
            return datetime(now.year, 1, 1), SCOPE_LABEL[scope]
        back = {"month": 0, "quarter": 2, "3years": 35}.get(scope, 0)
        idx = now.month - back
        year = now.year
        while idx <= 0:
            idx += 12
            year -= 1
        return datetime(year, idx, 1), SCOPE_LABEL[scope]

    if months and months > 0:
        idx = now.month - (months - 1)
        year = now.year
        while idx <= 0:
            idx += 12
            year -= 1
        label = {1: "本月", 3: "三个月内", 12: "本年度", 36: "三年内"}.get(
            months, f"最近{months}个月"
        )
        return datetime(year, idx, 1), label
    return None, "全部"


def _in_range(ts: int, floor: Optional[datetime]) -> bool:
    if floor is None or ts <= 0:
        return floor is None
    try:
        return datetime.fromtimestamp(ts) >= floor
    except (ValueError, OSError, OverflowError):
        return False


async def discover_recent_contests(
    client: LuoguClient, floor: Optional[datetime]
) -> list[dict]:
    """从官方比赛列表拉取时间范围内**已结束**的 Rated Div.1~4 比赛。

    返回按开赛时间倒序的比赛列表。这是发现比赛的正确数据源——
    elo 历史有延迟，会漏掉刚结束的比赛。未开赛、进行中或 endTime 未知的
    比赛都不返回，避免抓到尚未生成/尚未定稿的榜单。
    """
    floor_ts = int(floor.timestamp()) if floor is not None else 0

    result: list[dict] = []
    seen: set[int] = set()
    for page in range(1, CONTEST_LIST_PAGE_LIMIT + 1):
        try:
            data = await client.get_contest_list(page=page, public=1)
        except Exception:
            break
        contests = data.get("contests") or {}
        rows = contests.get("result") or []
        if not rows:
            break
        stop = False
        for c in rows:
            try:
                cid = int(c.get("id"))
            except (TypeError, ValueError):
                continue
            name = c.get("name") or ""
            division = parse_division(name)
            if division is None or cid in seen:
                continue
            try:
                start = int(c.get("startTime") or 0)
            except (TypeError, ValueError):
                start = 0
            try:
                end = int(c.get("endTime") or 0)
            except (TypeError, ValueError):
                end = 0
            # 时间过滤：早于范围下限说明本页及以后都太旧，可停止翻页。
            if floor_ts and start and start < floor_ts:
                stop = True
                continue
            # 只有已经结束的比赛才可能有最终榜单；进行中/未开赛/结束时间未知一律跳过。
            now_ts = int(time.time())
            if start > now_ts or not end or end > now_ts:
                continue
            if not _in_range(start, floor):
                continue
            seen.add(cid)
            result.append(
                {
                    "contest_id": cid,
                    "contest_name": name,
                    "division": division,
                    "start_time": start,
                    "end_time": end,
                    "contest_date": _to_date(start),
                }
            )
        if stop:
            break
        await asyncio.sleep(0.2)
    result.sort(key=lambda c: c["start_time"], reverse=True)
    return result


async def get_scoreboard(client: LuoguClient, contest_id: int) -> Optional[Scoreboard]:
    """取一场比赛的完整榜单（进程内缓存），失败返回 None。"""
    cached = _SCOREBOARD_CACHE.get(contest_id)
    if cached is not None:
        return cached
    failed_at = _SCOREBOARD_FAIL.get(contest_id, 0)
    if failed_at and time.time() - failed_at < _CACHE_RETRY_AFTER:
        return None
    try:
        raw = await client.get_full_scoreboard(contest_id)
        if not raw:
            _SCOREBOARD_FAIL[contest_id] = time.time()
            return None
        board = decode_scoreboard(raw)
        _SCOREBOARD_CACHE[contest_id] = board
        _SCOREBOARD_FAIL.pop(contest_id, None)
        return board
    except Exception:
        _SCOREBOARD_FAIL[contest_id] = time.time()
        return None


async def _recompute_existing_ratings(session: AsyncSession, uids: list[int]) -> int:
    """用当前规则重算已有记录的评级（按 uid，rank 已知无需下载榜单）。

    修复历史记录按旧规则打分的问题（如 rank=759 旧版铁★4分 → 新版铁★★★6分）。
    只修改内存对象，由调用方统一 commit。
    """
    from ..services.content_score import points_for_level

    if not uids:
        return 0
    rows = (
        await session.scalars(
            select(LuoguContestAward).where(
                LuoguContestAward.luogu_uid.in_(uids)
            )
        )
    ).all()
    changed = 0
    for a in rows:
        rating = rate_by_rank(int(a.rank or 0), int(a.score or 0))
        if rating is None:
            continue
        level, stars = rating
        if a.level != level or int(a.stars or 1) != stars:
            a.level = level
            a.stars = stars
            a.content_score = points_for_level(level, stars)
            changed += 1
    return changed


async def sync_students_luogu_contests(
    client: LuoguClient,
    session: AsyncSession,
    students: list[Student],
    months: int = 0,
    scope: str = "",
    progress: ProgressCallback = None,
) -> dict:
    """按比赛驱动批量同步多名学生的公开赛成绩。

    只处理已结束的 Rated Div 赛。每场比赛最多下载一次完整榜单；如果全部
    目标学生都已有有效名次（rank/score 均 > 0），整场比赛直接跳过，避免重复查询。
    部分学生已有名次时，只处理缺少名次的学生。
    scope 支持 month/quarter/year/3years；兼容旧 months 参数。
    """
    from ..services.content_score import points_for_level

    if not students:
        _report(progress, {"stage": "done", "message": "没有需要同步的学生"})
        return {
            "ok": True, "contests": 0, "downloaded": 0, "skipped": 0,
            "created": 0, "updated": 0, "removed": 0, "rating_fixed": 0,
        }

    floor, _label = resolve_scope(scope, months)
    _report(progress, {
        "stage": "discovering", "current_contest": "", "current_index": 0,
        "contest_total": 0, "note": "正在发现比赛",
    })

    # 公开赛成绩属于"人"：以洛谷 uid 为准，团队档案只是展示来源。
    uids = sorted({int(s.luogu_uid or 0) for s in students if s.luogu_uid})
    # 先按新规则修正历史记录评级（无需下载榜单）
    rating_fixed = await _recompute_existing_ratings(session, uids)

    existing_rows = (
        await session.scalars(
            select(LuoguContestAward).where(
                LuoguContestAward.luogu_uid.in_(uids)
            )
        )
    ).all()
    existing = {(a.luogu_uid, a.contest_id): a for a in existing_rows}

    contests = await discover_recent_contests(client, floor)
    contest_total = len(contests)
    _report(progress, {
        "stage": "discovered", "contest_total": contest_total,
        "note": f"发现 {contest_total} 场已结束比赛",
    })

    downloaded = 0
    skipped = 0
    created = 0
    updated = 0
    removed = 0

    for idx, entry in enumerate(contests, start=1):
        cid = entry["contest_id"]
        # 已有有效名次的学生不再重复查询；整场都已有名次则连榜单都不下载。
        pending = [
            s for s in students
            if s.luogu_uid and not _has_valid_rank(existing.get((int(s.luogu_uid), cid)))
        ]
        base = {
            "stage": "contest",
            "current_index": idx,
            "contest_total": contest_total,
            "current_contest": entry["contest_name"],
        }
        if not pending:
            skipped += 1
            _report(progress, {**base, "note": "全部已有名次，跳过榜单查询"})
            continue

        _report(progress, {**base, "note": "查询完整榜单"})
        board = await get_scoreboard(client, cid)
        if board is None:
            _report(progress, {**base, "note": "榜单暂不可用，跳过"})
            await asyncio.sleep(DIV_SLEEP)
            continue
        downloaded += 1

        pending_by_uid: dict[int, list[Student]] = {}
        for s in pending:
            uid = int(s.luogu_uid or 0)
            if uid:
                pending_by_uid.setdefault(uid, []).append(s)

        c_created = c_updated = c_removed = 0
        handled: set[tuple[int, int]] = set()
        for uid, s_list in pending_by_uid.items():
            key = (uid, cid)
            if key in handled:
                continue
            handled.add(key)
            hit = board.by_uid.get(uid)
            for s in s_list[:1]:
                old = existing.get(key)
                if not hit:
                    # 未参赛：清理旧版 rank=0 垃圾记录
                    if old is not None:
                        await session.delete(old)
                        existing.pop(key, None)
                        c_removed += 1
                        removed += 1
                    continue
                rank, row = hit
                score = int(row.score)
                rating = rate_by_rank(rank, score)
                if rating is None:
                    # 0 分：不记录，清理旧记录
                    if old is not None:
                        await session.delete(old)
                        existing.pop(key, None)
                        c_removed += 1
                        removed += 1
                    continue
                level, stars = rating
                points = points_for_level(level, stars)
                if old is not None:
                    # 展示来源档案可更新，但唯一身份始终是 uid。
                    old.student_id = s.id
                    old.luogu_uid = uid
                    old.rank = rank
                    old.participant_count = board.participant_count
                    old.score = score
                    old.level = level
                    old.stars = stars
                    old.content_score = points
                    old.contest_name = entry["contest_name"]
                    old.contest_date = entry["contest_date"]
                    old.division = entry["division"]
                    c_updated += 1
                    updated += 1
                else:
                    new = LuoguContestAward(
                        student_id=s.id,
                        luogu_uid=uid,
                        contest_id=cid,
                        contest_name=entry["contest_name"],
                        division=entry["division"],
                        rank=rank,
                        participant_count=board.participant_count,
                        score=score,
                        contest_date=entry["contest_date"],
                        level=level,
                        stars=stars,
                        content_score=points,
                    )
                    session.add(new)
                    existing[key] = new
                    c_created += 1
                    created += 1
        _report(progress, {
            **base,
            "note": f"新增{c_created} 更新{c_updated} 清理{c_removed}",
        })
        await asyncio.sleep(DIV_SLEEP)

    if created or updated or removed or rating_fixed:
        await session.commit()
    _report(progress, {"stage": "done", "message": "同步完成"})
    return {
        "ok": True,
        "contests": contest_total,
        "downloaded": downloaded,
        "skipped": skipped,
        "created": created,
        "updated": updated,
        "removed": removed,
        "rating_fixed": rating_fixed,
    }


async def sync_student_luogu_contests(
    client: LuoguClient,
    session: AsyncSession,
    student: Student,
    months: int = 0,
    scope: str = "",
    progress: ProgressCallback = None,
) -> dict:
    """兼容单学生调用：内部复用按比赛驱动的批量同步。"""
    return await sync_students_luogu_contests(
        client, session, [student], months=months, scope=scope, progress=progress
    )
