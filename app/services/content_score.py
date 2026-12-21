"""学生内容评分体系。

三类成果统一折算为分值：
1. 已审批竞赛证书（awards）：按奖牌档位 + 星级；
2. 组内比赛名次（contest_participants）：复用原名次积分并整体 +4；
3. 洛谷官方 Rated 公开赛（luogu_contest_awards）：按铜/铁档位 + 星级。

分值区间 1~18，档位不交叉：
活跃度 1（洛谷公开赛 >1500 名且非 0 分），
铁牌 4/5/6，铜牌 7/8/9，银牌 10/11/12，金牌 13/14/15，钻石 16/17/18。
"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Award, ContestParticipant, LuoguContestAward, Student
from .scoring import points_for_rank

LEVEL_BASE = {
    "diamond": 5,
    "gold": 4,
    "silver": 3,
    "bronze": 2,
    "iron": 1,
    "active": 0,  # 活跃度表现：0*3 + 星级(1) = 1 分，低于铁牌
}


def points_for_level(level: str, stars: int) -> int:
    """奖牌 + 星级 -> 内容评分（4~18）。"""
    base = LEVEL_BASE.get(level or "", 1)
    star = max(1, min(3, int(stars or 1)))
    return base * 3 + star


async def student_content_score(session: AsyncSession, student: Student) -> dict:
    """汇总一个学生的内容评分与明细。"""
    uid = int(student.luogu_uid or 0)
    awards = (
        await session.scalars(
            select(Award).where(
                Award.luogu_uid == uid,
                Award.status == Award.STATUS_APPROVED,
            )
        )
    ).all() if uid else []
    award_items = [
        {
            "id": a.id,
            "title": a.award_label or a.title,
            "level": a.level,
            "stars": a.stars,
            "award_date": a.award_date,
            "points": points_for_level(a.level, a.stars),
        }
        for a in awards
    ]

    # 组内比赛：同一比赛在多团队重复参赛时按最好名次计一次
    parts = (
        await session.scalars(
            select(ContestParticipant).where(
                ContestParticipant.uid == student.luogu_uid
            )
        )
    ).all()
    best_by_contest: dict[int, int] = {}
    for p in parts:
        cid = int(p.contest_id or 0)
        rank = int(p.rank or 0)
        if not cid or rank <= 0:
            continue
        if cid not in best_by_contest or rank < best_by_contest[cid]:
            best_by_contest[cid] = rank
    group_items = [
        {
            "contest_id": cid,
            "rank": rank,
            "points": 4 + points_for_rank(rank),
        }
        for cid, rank in best_by_contest.items()
    ]

    luogu_rows = (
        await session.scalars(
            select(LuoguContestAward)
            .where(LuoguContestAward.luogu_uid == uid)
            .order_by(LuoguContestAward.contest_date.desc(), LuoguContestAward.id.desc())
        )
    ).all() if uid else []
    # rank=0 / 0 分是旧版"未上榜"留下的占位记录，不计入成果与评分
    luogu_items = [
        {
            "id": a.id,
            "contest_id": a.contest_id,
            "contest_name": a.contest_name,
            "division": a.division,
            "rank": a.rank,
            "participant_count": a.participant_count,
            "score": a.score,
            "contest_date": a.contest_date,
            "level": a.level,
            "stars": a.stars,
            "points": points_for_level(a.level, a.stars),
        }
        for a in luogu_rows
        if int(a.rank or 0) > 0 and int(a.score or 0) > 0
    ]

    breakdown = {
        "certificates": sum(x["points"] for x in award_items),
        "group_contests": sum(x["points"] for x in group_items),
        "luogu_contests": sum(x["points"] for x in luogu_items),
    }
    return {
        "total": sum(breakdown.values()),
        "breakdown": breakdown,
        "certificates": award_items,
        "group_contests": group_items,
        "luogu_contests": luogu_items,
    }


async def team_content_scores(session: AsyncSession, students: list[Student]) -> list[dict]:
    """批量计算团队内容评分排名：按 uid 归并，避免逐学生 N+1 查询。"""
    if not students:
        return []
    # 同一 uid 在不同团队可能有多份档案，统一按 uid 计分，展示取 id 最小的档案。
    by_uid: dict[int, Student] = {}
    for s in students:
        uid = int(s.luogu_uid or 0)
        if not uid:
            continue
        cur = by_uid.get(uid)
        if cur is None or s.id < cur.id:
            by_uid[uid] = s
    uids = sorted(by_uid)
    if not uids:
        return []

    awards = (
        await session.scalars(
            select(Award).where(
                Award.luogu_uid.in_(uids),
                Award.status == Award.STATUS_APPROVED,
            )
        )
    ).all()
    parts = (
        await session.scalars(
            select(ContestParticipant).where(ContestParticipant.uid.in_(uids))
        )
    ).all()
    luogu_rows = (
        await session.scalars(
            select(LuoguContestAward).where(
                LuoguContestAward.luogu_uid.in_(uids)
            )
        )
    ).all()

    award_by_uid: dict[int, list] = defaultdict(list)
    for a in awards:
        award_by_uid[int(a.luogu_uid or 0)].append(a)
    luogu_by_uid: dict[int, list] = defaultdict(list)
    for a in luogu_rows:
        # rank=0 / 0 分是旧版占位记录，不计入评分
        if int(a.rank or 0) > 0 and int(a.score or 0) > 0:
            luogu_by_uid[int(a.luogu_uid or 0)].append(a)
    best_by_uid: dict[int, dict[int, int]] = defaultdict(dict)
    for p in parts:
        cid = int(p.contest_id or 0)
        rank = int(p.rank or 0)
        if not cid or rank <= 0:
            continue
        cur = best_by_uid[p.uid].get(cid)
        if cur is None or rank < cur:
            best_by_uid[p.uid][cid] = rank

    rows = []
    for uid in uids:
        s = by_uid[uid]
        cert_pts = sum(
            points_for_level(a.level, a.stars) for a in award_by_uid.get(uid, [])
        )
        group_pts = sum(
            4 + points_for_rank(rank) for rank in best_by_uid.get(uid, {}).values()
        )
        luogu_pts = sum(
            points_for_level(a.level, a.stars) for a in luogu_by_uid.get(uid, [])
        )
        rows.append(
            {
                "uid": uid,
                "student_id": s.id,
                "name": s.name or s.luogu_name,
                "luogu_name": s.luogu_name,
                "grade": s.grade,
                "class_name": s.class_name,
                "certificates": cert_pts,
                "group_contests": group_pts,
                "luogu_contests": luogu_pts,
                "total": cert_pts + group_pts + luogu_pts,
                "award_count": len(award_by_uid.get(uid, [])),
                "group_count": len(best_by_uid.get(uid, {})),
                "luogu_count": len(luogu_by_uid.get(uid, [])),
            }
        )
    rows.sort(key=lambda r: (-r["total"], r["name"]))
    for i, row in enumerate(rows, start=1):
        row["position"] = i
    return rows
