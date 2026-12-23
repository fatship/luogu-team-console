"""统一时区处理。

约定：
- 数据库 / 后端内部时间统一存 UTC（naive）。
- 面向教练展示的「自然日 / 自然月」以及界面时间，按北京时间（UTC+8）计算。

洛谷返回的是 Unix 时间戳，入库时已按 UTC 解析；此前前端把无时区的 UTC
字符串当本地时间显示，导致比洛谷实际时间早 8 小时。这里集中提供转换工具，
避免各处重复写时区逻辑。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

CHINA_TZ = timezone(timedelta(hours=8))


def to_utc_naive(dt: datetime | None) -> datetime | None:
    """把 aware / naive 时间统一成 UTC naive，便于与 SQLite 中的 DateTime 比较。"""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


def utc_naive_now() -> datetime:
    """当前 UTC 时间（naive，与库内 DateTime 口径一致）。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_china(dt: datetime | None) -> datetime | None:
    """把 UTC 时间（naive 或 aware）转成北京时间（aware, UTC+8）。"""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(CHINA_TZ)


def china_month_start_utc() -> datetime:
    """北京时间当月 1 日 00:00 对应的 UTC naive 时间，用于与库内时间比较。"""
    now_bj = datetime.now(CHINA_TZ)
    start_bj = now_bj.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return start_bj.astimezone(timezone.utc).replace(tzinfo=None)


def china_day_key(dt: datetime | None) -> str:
    """把 UTC 时间转成北京时间日期键 YYYY-MM-DD（用于按天聚合）。"""
    local = to_china(dt)
    return (local or dt).strftime("%Y-%m-%d")
