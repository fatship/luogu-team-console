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
from datetime import datetime
from typing import Optional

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

# 同步范围语义：month 本月 / quarter 三月内 / year 本年度 / 3years 三年内
SCOPE_LABEL = {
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
    - 均未指定则返回 (None, "全部")，表示不限。
    """
    now = datetime.now()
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
    """从官方比赛列表拉取时间范围内的 Rated Div.1~4 比赛。

    返回按开赛时间倒序的比赛列表。这是发现比赛的正确数据源——
    elo 历史有延迟，会漏掉刚结束的比赛。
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
            # 时间过滤：早于范围下限说明本页及以后都太旧，可停止翻页。
            if floor_ts and start and start < floor_ts:
                stop = True
                continue
            # 跳过尚未开赛的未来比赛（榜单还没生成，请求必然失败）。
            if start > int(time.time()):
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


async def _recompute_existing_ratings(session: AsyncSession, student_ids: list[int]) -> int:
    """用当前规则重算已有记录的评级（rank 已知，无需下载榜单）。

    修复历史记录按旧规则打分的问题（如 rank=759 旧版铁★4分 → 新版铁★★★6分）。
    只修改内存对象，由调用方统一 commit。
    """
    from ..services.content_score import points_for_level

    if not student_ids:
        return 0
    rows = (
        await session.scalars(
            select(LuoguContestAward).where(
                LuoguContestAward.student_id.in_(student_ids)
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
) -> dict:
    """按比赛驱动批量同步多名学生的公开赛成绩。

    一场比赛只下载一次完整榜单，即刻查出所有目标学生的名次，
    因此新比赛（elo 尚未收录）也不会漏掉。
    scope 支持 month/quarter/year/3years；兼容旧 months 参数。
    """
    from ..services.content_score import points_for_level

    if not students:
        return {
            "ok": True, "contests": 0, "created": 0, "updated": 0,
            "removed": 0, "rating_fixed": 0,
        }

    floor, _label = resolve_scope(scope, months)
    student_ids = [s.id for s in students]
    # 先按新规则修正历史记录评级（无需下载榜单）
    rating_fixed = await _recompute_existing_ratings(session, student_ids)

    existing_rows = (
        await session.scalars(
            select(LuoguContestAward).where(
                LuoguContestAward.student_id.in_(student_ids)
            )
        )
    ).all()
    existing = {(a.student_id, a.contest_id): a for a in existing_rows}

    # uid -> 该 uid 对应的所有学生档案（同 uid 可能跨团队多档案）
    students_by_uid: dict[int, list[Student]] = {}
    for s in students:
        uid = int(s.luogu_uid or 0)
        if uid:
            students_by_uid.setdefault(uid, []).append(s)

    contests = await discover_recent_contests(client, floor)
    total = 0
    created = 0
    updated = 0
    removed = 0

    for entry in contests:
        cid = entry["contest_id"]
        board = await get_scoreboard(client, cid)
        if board is None:
            await asyncio.sleep(DIV_SLEEP)
            continue
        total += 1
        for uid, s_list in students_by_uid.items():
            hit = board.by_uid.get(uid)
            for s in s_list:
                key = (s.id, cid)
                old = existing.get(key)
                if not hit:
                    # 未参赛：清理旧版 rank=0 垃圾记录
                    if old is not None:
                        await session.delete(old)
                        existing.pop(key, None)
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
                        removed += 1
                    continue
                level, stars = rating
                points = points_for_level(level, stars)
                if old is not None:
                    old.rank = rank
                    old.participant_count = board.participant_count
                    old.score = score
                    old.level = level
                    old.stars = stars
                    old.content_score = points
                    old.contest_name = entry["contest_name"]
                    old.contest_date = entry["contest_date"]
                    old.division = entry["division"]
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
                    created += 1
        await asyncio.sleep(DIV_SLEEP)

    if created or updated or removed or rating_fixed:
        await session.commit()
    return {
        "ok": True,
        "contests": total,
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
) -> dict:
    """兼容单学生调用：内部复用按比赛驱动的批量同步。"""
    return await sync_students_luogu_contests(
        client, session, [student], months=months, scope=scope
    )
