"""比赛积分规则与兴趣组比赛统计。

积分规则（名次阶梯赋分，用户确认）：
- 第1名 10 分、第2名 8 分、第3名 6 分、第4名 5 分、第5名 4 分
- 第6-10名 3 分、第11-20名 2 分、其余参赛 1 分
"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    Contest,
    ContestParticipant,
    InterestGroup,
    InterestGroupMember,
    Student,
    Team,
)


def points_for_rank(rank: int) -> int:
    """按名次返回积分。rank 从 1 起。"""
    if rank <= 0:
        return 0
    table = {1: 10, 2: 8, 3: 6, 4: 5, 5: 4}
    if rank in table:
        return table[rank]
    if rank <= 10:
        return 3
    if rank <= 20:
        return 2
    return 1


async def group_contest_stats(
    session: AsyncSession, group_id: int
) -> dict:
    """统计兴趣组学生的团队比赛积分与排名。

    统计范围：兴趣组组员所属团队举办的比赛（contest_participants.team_id 属于组内学生的团队），
    且参赛 uid 命中组内学生档案。返回积分总榜与每人参赛明细。
    """
    group = await session.get(InterestGroup, group_id)
    if not group:
        return {"group": None, "ranking": [], "members": [], "contests": []}

    # 组内学生（排除退队）-> uid 映射，以及他们的团队 id 集合
    uid_to_student: dict[int, dict] = {}
    team_ids: set[int] = set()

    igm_rows = await session.execute(
        select(Student, Team)
        .join(InterestGroupMember, InterestGroupMember.student_id == Student.id)
        .join(Team, Student.team_id == Team.id)
        .where(
            InterestGroupMember.group_id == group_id,
            Student.left_team.is_(False), Student.graduated.is_(False),
        )
    )
    for stu, team in igm_rows.all():
        uid_to_student[stu.luogu_uid] = {
            "student_id": stu.id,
            "name": stu.name or stu.luogu_name,
            "luogu_name": stu.luogu_name,
            "grade": stu.grade,
            "class_name": stu.class_name,
            "team_id": team.id,
            "luogu_team_id": team.luogu_team_id,
            "team_name": team.name,
        }
        team_ids.add(team.id)

    if not uid_to_student or not team_ids:
        return {
            "group": {"id": group.id, "name": group.name},
            "ranking": [],
            "members": [],
            "contests": [],
            "rule": rule_description(),
        }

    # 拉取这些团队下的所有比赛参赛记录，且 uid 命中组内学生
    parts = (
        await session.scalars(
            select(ContestParticipant).where(
                ContestParticipant.team_id.in_(team_ids),
                ContestParticipant.uid.in_(list(uid_to_student.keys())),
            )
        )
    ).all()

    # 比赛 id -> 名称 / 时间
    contest_rows = (
        await session.scalars(select(Contest).where(Contest.team_id.in_(team_ids)))
    ).all()
    contest_names = {c.luogu_contest_id: c.name for c in contest_rows}
    contest_meta = {c.luogu_contest_id: c for c in contest_rows}

    def contest_date(cid: int) -> str:
        meta = contest_meta.get(cid)
        if meta and meta.start_time:
            return meta.start_time.strftime("%Y-%m-%d")
        return ""

    # 按学生聚合
    by_uid: dict[int, list[dict]] = defaultdict(list)
    for p in parts:
        pts = points_for_rank(p.rank)
        by_uid[p.uid].append(
            {
                "contest_id": p.contest_id,
                "contest_name": contest_names.get(p.contest_id, f"比赛{p.contest_id}"),
                "contest_date": contest_date(p.contest_id),
                "rank": p.rank,
                "participant_count": p.participant_count,
                "score": p.score,
                "points": pts,
            }
        )

    members = []
    for uid, info in uid_to_student.items():
        recs = sorted(
            by_uid.get(uid, []), key=lambda x: (x["contest_id"], x["rank"])
        )
        total = sum(r["points"] for r in recs)
        best_rank = min((r["rank"] for r in recs), default=None)
        members.append(
            {
                **info,
                "luogu_uid": uid,
                "contest_count": len(recs),
                "total_points": total,
                "best_rank": best_rank,
                "records": recs,
            }
        )

    members.sort(key=lambda x: (-x["total_points"], x["best_rank"] or 9999, x["name"]))
    for i, m in enumerate(members, start=1):
        m["position"] = i

    # 参赛比赛清单（去重）：按开赛时间倒序，避免取到最旧的 12 场。
    # 同时为每场比赛预聚合统计，供「比赛清单 → 比赛详情」直接展示。
    contest_ids = sorted({p.contest_id for p in parts})
    contests: list[dict] = []
    for cid in contest_ids:
        recs = [r for m in members for r in m["records"] if r["contest_id"] == cid]
        ranks = [r["rank"] for r in recs if r["rank"] > 0]
        scores = [r["score"] for r in recs]
        meta = contest_meta.get(cid)
        contests.append(
            {
                "contest_id": cid,
                "name": contest_names.get(cid, f"比赛{cid}"),
                "date": contest_date(cid),
                "start_time": meta.start_time.isoformat() if meta and meta.start_time else "",
                "participants": len(recs),
                "total_participants": max((r["participant_count"] for r in recs), default=0),
                "best_rank": min(ranks) if ranks else None,
                "avg_rank": round(sum(ranks) / len(ranks), 1) if ranks else None,
                "avg_score": round(sum(scores) / len(scores)) if scores else None,
                "total_points": sum(r["points"] for r in recs),
            }
        )
    contests.sort(key=lambda c: (c["start_time"], c["contest_id"]), reverse=True)

    return {
        "group": {"id": group.id, "name": group.name},
        "ranking": [
            {
                "position": m["position"],
                "student_id": m["student_id"],
                "name": m["name"],
                "luogu_uid": m["luogu_uid"],
                "grade": m["grade"],
                "class_name": m["class_name"],
                "team_name": m["team_name"],
                "contest_count": m["contest_count"],
                "total_points": m["total_points"],
                "best_rank": m["best_rank"],
                "records": m["records"],
            }
            for m in members
        ],
        "members": members,
        "contests": contests,
        "rule": rule_description(),
    }


def rule_description() -> str:
    return "名次积分：第1名10分、第2名8分、第3名6分、第4名5分、第5名4分、6-10名3分、11-20名2分、其余参赛1分"
