"""状态监控：根据规则对学生生成预警（Alert）。

内置规则类型：
- no_submit_days：连续 N 天无提交 -> 预警
- score_below：作业累计得分低于阈值 -> 预警
- unsolved_assignments：有 N 个作业一题未解 -> 预警
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Alert, Assignment, Member, MonitorRule, ScoreSnapshot, Team


async def _latest_assignment_snapshots(
    session: AsyncSession, team: Team
) -> dict[int, dict[int, ScoreSnapshot]]:
    """返回 {member_id: {assignment_id: latest_snapshot}}。"""
    assignments = (
        await session.scalars(select(Assignment).where(Assignment.team_id == team.id))
    ).all()
    result: dict[int, dict[int, ScoreSnapshot]] = {}
    for assignment in assignments:
        snaps = (
            await session.scalars(
                select(ScoreSnapshot).where(
                    ScoreSnapshot.assignment_id == assignment.id
                )
            )
        ).all()
        for snap in snaps:
            member_map = result.setdefault(snap.member_id, {})
            prev = member_map.get(assignment.id)
            if prev is None or snap.id > prev.id:
                member_map[assignment.id] = snap
    return result


async def evaluate_rules(session: AsyncSession, team: Team) -> int:
    rules = (
        await session.scalars(
            select(MonitorRule).where(
                MonitorRule.team_id == team.id, MonitorRule.enabled.is_(True)
            )
        )
    ).all()
    if not rules:
        return 0

    members = (
        await session.scalars(
            select(Member).where(Member.team_id == team.id, Member.left_team.is_(False), Member.graduated.is_(False))
        )
    ).all()
    snap_map = await _latest_assignment_snapshots(session, team)
    now = datetime.now(timezone.utc)
    created = 0

    for rule in rules:
        for member in members:
            message = _check_rule(rule, member, snap_map.get(member.id, {}), now)
            if not message:
                continue
            # 避免重复：同规则+同成员已有未解决预警则跳过
            existing = await session.scalar(
                select(Alert).where(
                    Alert.member_id == member.id,
                    Alert.rule_id == rule.id,
                    Alert.resolved.is_(False),
                )
            )
            if existing:
                continue
            severity = "danger" if rule.kind == "no_submit_days" else "warning"
            session.add(
                Alert(
                    member_id=member.id,
                    rule_id=rule.id,
                    message=message,
                    severity=severity,
                )
            )
            created += 1
    await session.commit()
    return created


def _check_rule(
    rule: MonitorRule, member: Member, snaps: dict[int, ScoreSnapshot], now: datetime
) -> str | None:
    if rule.kind == "no_submit_days":
        if member.last_submit_at is None:
            return f"{member.luogu_name} 从未提交过代码"
        days = (now - member.last_submit_at).days
        if days >= rule.threshold:
            return f"{member.luogu_name} 已 {days} 天未提交（阈值 {rule.threshold} 天）"
    elif rule.kind == "score_below":
        total = sum(s.total_score for s in snaps.values())
        if total < rule.threshold:
            return f"{member.luogu_name} 作业累计得分 {total}，低于阈值 {rule.threshold}"
    elif rule.kind == "unsolved_assignments":
        zero = sum(1 for s in snaps.values() if s.solved_count == 0)
        if zero >= rule.threshold:
            return f"{member.luogu_name} 有 {zero} 个作业一题未解（阈值 {rule.threshold}）"
    return None
