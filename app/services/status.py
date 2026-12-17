"""练习状态评估（只看洛谷官方题库提交）。

状态不受最后提交时间影响：强制的比赛练习、私有题库（U 开头）练习都不算
自主练习。判定依据为「题库最近提交」距今天数：

- 积极：≤ 14 天
- 待提升：15 ~ 30 天
- 消极练习：31 ~ 89 天
- 无自主练习：≥ 90 天（约 3 个月）或从未有题库提交
"""

from __future__ import annotations

from datetime import datetime

ACTIVE_DAYS = 14
IMPROVE_DAYS = 30
NO_PRACTICE_DAYS = 90

LABELS = {
    "active": "积极",
    "improve": "待提升",
    "passive": "消极练习",
    "none": "无自主练习",
}


def _reason_group(status: str, idle_days: int | None) -> str:
    """把具体天数归并成少量档位，供前端按理由分栏展示。"""
    if idle_days is None:
        return "从未有题库提交"
    if status in ("active", "improve"):
        return "正常"
    if status == "passive":
        return "题库31-60天未提交" if idle_days <= 60 else "题库61-89天未提交"
    return "题库90-180天未提交" if idle_days <= 180 else "题库超过180天未提交"


def evaluate_practice_status(
    last_problem_submit: datetime | None, now: datetime | None = None
) -> dict:
    """返回 {status, label, idle_days, reason, reason_group}。入参为题库最近提交时间（UTC）。"""
    now = now or datetime.utcnow()
    if last_problem_submit is None:
        return {
            "status": "none",
            "label": LABELS["none"],
            "idle_days": None,
            "reason": "从未有题库提交",
            "reason_group": "从未有题库提交",
        }

    last = last_problem_submit
    if last.tzinfo:
        last = last.astimezone(now.tzinfo) if now.tzinfo else last.replace(tzinfo=None)
    idle_days = max(0, (now - last).days)

    if idle_days <= ACTIVE_DAYS:
        status = "active"
        reason = f"题库{idle_days}天内有提交"
    elif idle_days <= IMPROVE_DAYS:
        status = "improve"
        reason = f"题库{idle_days}天未提交"
    elif idle_days < NO_PRACTICE_DAYS:
        status = "passive"
        reason = f"题库{idle_days}天未提交"
    else:
        status = "none"
        reason = f"题库{idle_days}天未提交（超过3个月）"

    return {
        "status": status,
        "label": LABELS[status],
        "idle_days": idle_days,
        "reason": reason,
        "reason_group": _reason_group(status, idle_days),
    }
