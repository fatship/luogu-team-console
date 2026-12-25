"""洛谷公开题库（入门与面试 B 类）本地缓存、算法分类与推荐服务。

数据来源：
- 标签：洛谷 `/_lfe/tags`（type=2 算法、3 来源、4 年份、5 特殊题目、1 区域、6 其他）
- 题目：`/problem/list?type=B&page=N`（x-lentille-request: content-only）
  每题含 pid、name、difficulty(0~8)、tags(官方标签 ID)、fullScore、
  totalSubmit、totalAccepted、flag、provider。

全量同步后，题目与官方标签落在本地数据库，支持：
1. 按洛谷算法分类树（大类 -> 子算法）浏览与检索题目；
2. 按难度、来源、年份、特殊题目、关键词筛选；
3. 按学生已通过题目排除 + 难度区间 + 标签匹配进行题目推荐。
"""

from __future__ import annotations

import asyncio
import math
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..luogu.client import LuoguClient
from ..models import (
    LuoguBankMeta,
    LuoguBankProblem,
    LuoguBankProblemTag,
    LuoguBankTag,
    Member,
    Submission,
)
from . import algorithm_tree as algorithm_tree_service

TAG_TYPE_NAMES = {
    1: "区域",
    2: "算法",
    3: "来源",
    4: "年份",
    5: "特殊题目",
    6: "其他",
}

DIFFICULTY_LEGEND = [
    {"id": 0, "name": "暂无评定", "color": "#94a3b8"},
    {"id": 1, "name": "入门", "color": "#e74c3c"},
    {"id": 2, "name": "普及-", "color": "#f39c12"},
    {"id": 3, "name": "普及", "color": "#f1c40f"},
    {"id": 4, "name": "普及+/提高-", "color": "#2ecc71"},
    {"id": 5, "name": "提高", "color": "#1abc9c"},
    {"id": 6, "name": "提高+/省选-", "color": "#3498db"},
    {"id": 7, "name": "省选/NOI-", "color": "#9b59b6"},
    {"id": 8, "name": "NOI/NOI+/CTSC", "color": "#2c3e7a"},
]
DIFF_BY_ID = {d["id"]: d for d in DIFFICULTY_LEGEND}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _difficulty_info(diff: int) -> dict:
    return DIFF_BY_ID.get(int(diff or 0), DIFFICULTY_LEGEND[0])


async def _set_meta(session: AsyncSession, key: str, value: str) -> None:
    row = await session.get(LuoguBankMeta, key)
    if row:
        row.value = value
        row.updated_at = _utcnow()
    else:
        session.add(LuoguBankMeta(key=key, value=value))


async def get_meta(session: AsyncSession) -> dict[str, str]:
    rows = (await session.scalars(select(LuoguBankMeta))).all()
    return {r.key: r.value for r in rows}


async def sync_bank(
    session: AsyncSession,
    *,
    client: Optional[LuoguClient] = None,
    problem_type: str = "B",
) -> dict[str, Any]:
    """全量同步洛谷公开题库（默认 B 类「入门与面试」）与官方标签。"""
    own_client = client is None
    client = client or LuoguClient()
    try:
        raw_tags = await client.get_tags_full()
        if not raw_tags:
            raise RuntimeError("洛谷标签接口返回为空")

        # 1. 标签快照 upsert
        existing_tags = {
            t.id: t for t in (await session.scalars(select(LuoguBankTag))).all()
        }
        tag_ids: set[int] = set()
        for t in raw_tags:
            tid = int(t["id"])
            tag_ids.add(tid)
            name = str(t.get("name") or "")
            ttype = int(t.get("type") or 2)
            parent = t.get("parent")
            parent = int(parent) if parent is not None else None
            row = existing_tags.get(tid)
            if row:
                row.name, row.type, row.parent = name, ttype, parent
                row.updated_at = _utcnow()
            else:
                existing_tags[tid] = LuoguBankTag(
                    id=tid, name=name, type=ttype, parent=parent
                )
                session.add(existing_tags[tid])
        await session.flush()

        # 2. 分页拉取题目（先取第一页获得总数）
        first = await client.list_problems_by_type(problem_type, 1)
        pinfo = first.get("problems") or {}
        count = int(pinfo.get("count") or 0)
        per_page = int(pinfo.get("perPage") or 50)
        total_pages = max(1, math.ceil(count / per_page)) if per_page else 1
        items: list[dict] = list(pinfo.get("result") or [])

        sem = asyncio.Semaphore(4)

        async def fetch_page(page: int) -> list[dict]:
            async with sem:
                for attempt in range(2):
                    try:
                        data = await client.list_problems_by_type(problem_type, page)
                        return list((data.get("problems") or {}).get("result") or [])
                    except Exception:
                        if attempt == 1:
                            raise
            return []

        if total_pages > 1:
            parts = await asyncio.gather(
                *[fetch_page(p) for p in range(2, total_pages + 1)]
            )
            for part in parts:
                items.extend(part)

        # 3. 题目 upsert（按 pid 去重）
        by_pid: dict[str, dict] = {}
        for it in items:
            pid = str(it.get("pid") or "").strip()
            if pid:
                by_pid[pid] = it
        existing_problems = {
            p.pid: p
            for p in (
                await session.scalars(
                    select(LuoguBankProblem).where(LuoguBankProblem.type == problem_type)
                )
            ).all()
        }
        pids = set(by_pid.keys())
        for pid, p in existing_problems.items():
            if pid not in pids:
                await session.execute(
                    delete(LuoguBankProblemTag).where(
                        LuoguBankProblemTag.problem_id == p.id
                    )
                )
                await session.delete(p)
        await session.flush()

        for pid, it in by_pid.items():
            provider = it.get("provider") or {}
            vals = dict(
                type=problem_type,
                name=str(it.get("name") or ""),
                difficulty=int(it.get("difficulty") or 0),
                full_score=int(it.get("fullScore") or 100),
                total_submit=int(it.get("totalSubmit") or 0),
                total_accepted=int(it.get("totalAccepted") or 0),
                flag=int(it.get("flag") or 5),
                provider_name=str(provider.get("name") or ""),
                updated_at=_utcnow(),
            )
            row = existing_problems.get(pid)
            if row:
                for k, v in vals.items():
                    setattr(row, k, v)
                problem_id = row.id
            else:
                new_row = LuoguBankProblem(pid=pid, **vals)
                session.add(new_row)
                await session.flush()
                problem_id = new_row.id
                existing_problems[pid] = new_row

            # 4. 重建题目-标签关联
            await session.execute(
                delete(LuoguBankProblemTag).where(
                    LuoguBankProblemTag.problem_id == problem_id
                )
            )
            for tid in dict.fromkeys(int(x) for x in (it.get("tags") or [])):
                if tid in tag_ids:
                    session.add(
                        LuoguBankProblemTag(problem_id=problem_id, tag_id=tid)
                    )

        now = _utcnow().isoformat(timespec="seconds")
        await _set_meta(session, "last_sync_at", now)
        await _set_meta(session, "last_sync_count", str(len(by_pid)))
        await _set_meta(session, "last_sync_type", problem_type)
        await _set_meta(session, "tag_count", str(len(tag_ids)))
        await session.commit()
        return {
            "ok": True,
            "problem_type": problem_type,
            "total": len(by_pid),
            "pages": total_pages,
            "tag_count": len(tag_ids),
            "synced_at": now,
        }
    finally:
        if own_client:
            await client.close()


async def tag_counts(session: AsyncSession) -> dict[int, int]:
    rows = (
        await session.execute(
            select(LuoguBankProblemTag.tag_id, func.count())
            .group_by(LuoguBankProblemTag.tag_id)
        )
    ).all()
    return {int(tid): int(c) for tid, c in rows}


async def _descendant_ids(session: AsyncSession, root_id: int) -> list[int]:
    """算法大类下所有子标签 ID（含自身）。"""
    rows = (
        await session.execute(
            select(LuoguBankTag.id, LuoguBankTag.parent).where(
                LuoguBankTag.type == 2
            )
        )
    ).all()
    children: dict[int, list[int]] = {}
    for tid, parent in rows:
        if parent is not None:
            children.setdefault(int(parent), []).append(int(tid))
    out, stack = [root_id], [root_id]
    while stack:
        cur = stack.pop()
        for child in children.get(cur, []):
            if child not in out:
                out.append(child)
                stack.append(child)
    return out


async def overview(session: AsyncSession) -> dict[str, Any]:
    """算法分类树（含题数）、难度分布、其他标签分组与同步状态。"""
    total = int(
        (await session.scalar(select(func.count(LuoguBankProblem.id)))) or 0
    )
    diffs = (
        await session.execute(
            select(LuoguBankProblem.difficulty, func.count())
            .group_by(LuoguBankProblem.difficulty)
        )
    ).all()
    diff_dist = {int(d): int(c) for d, c in diffs}
    counts = await tag_counts(session)
    tag_rows = (await session.scalars(select(LuoguBankTag))).all()
    tag_map = {t.id: t for t in tag_rows}

    # 算法树：沿用学生端固化的洛谷官方算法分类树顺序，补上实时题数
    # 大类题数按「大类 + 全部子类」的题目并集去重统计（同一题可能同时带大类与子类标签）
    tree = []
    for root in algorithm_tree_service.algorithm_tree():
        rid = int(root["id"])
        children = []
        for ch in root.get("children", []):
            cid = int(ch["id"])
            children.append({"id": cid, "name": ch["name"], "count": counts.get(cid, 0)})
        subtree_ids = await _descendant_ids(session, rid)
        sub_total = int(
            (
                await session.scalar(
                    select(func.count(func.distinct(LuoguBankProblemTag.problem_id)))
                    .where(LuoguBankProblemTag.tag_id.in_(subtree_ids))
                )
            )
            or 0
        )
        tree.append(
            {
                "id": rid,
                "name": root["name"],
                "count": counts.get(rid, 0),
                "subtree_count": sub_total,
                "children": children,
            }
        )

    # 其他标签页（来源/年份/特殊题目/区域/其他），按题数降序
    groups: dict[int, list[dict]] = {}
    for tid, cnt in counts.items():
        t = tag_map.get(tid)
        if not t or t.type == 2 or cnt <= 0:
            continue
        groups.setdefault(int(t.type), []).append(
            {"id": tid, "name": t.name, "type": int(t.type), "count": cnt}
        )
    limits = {3: 40, 4: 40, 5: 40, 1: 30, 6: 40}
    tag_groups = []
    for ttype in (3, 5, 4, 1, 6):
        lst = sorted(groups.get(ttype, []), key=lambda x: (-x["count"], x["name"]))
        if lst:
            tag_groups.append(
                {
                    "type": ttype,
                    "name": TAG_TYPE_NAMES.get(ttype, "其他"),
                    "tags": lst[: limits.get(ttype, 40)],
                }
            )
    type_counts: dict[int, int] = {}
    for tid, cnt in counts.items():
        t = tag_map.get(tid)
        if t:
            type_counts[int(t.type)] = type_counts.get(int(t.type), 0) + 1

    return {
        "ok": True,
        "total": total,
        "meta": await get_meta(session),
        "difficulties": DIFFICULTY_LEGEND,
        "difficulty_distribution": diff_dist,
        "algorithm_tree": tree,
        "tag_groups": tag_groups,
        "tag_type_counts": {
            str(k): {"name": TAG_TYPE_NAMES.get(k, str(k)), "tag_count": v}
            for k, v in type_counts.items()
        },
    }


def _parse_int_list(raw: Optional[str | list[int]]) -> list[int]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, list):
        return [int(x) for x in raw if str(x).strip() != ""]
    return [int(x) for x in str(raw).split(",") if x.strip()]


async def query_problems(
    session: AsyncSession,
    *,
    tag_id: Optional[int] = None,
    difficulty: Optional[str | list[int]] = None,
    keyword: str = "",
    page: int = 1,
    per_page: int = 30,
    sort: str = "pid",
) -> dict[str, Any]:
    """按标签（含大类子树）/难度/关键词分页检索 B 类题目。"""
    page = max(1, int(page or 1))
    per_page = max(5, min(100, int(per_page or 30)))
    stmt = select(LuoguBankProblem)
    if tag_id:
        ids = await _descendant_ids(session, int(tag_id))
        stmt = stmt.where(
            LuoguBankProblem.id.in_(
                select(LuoguBankProblemTag.problem_id).where(
                    LuoguBankProblemTag.tag_id.in_(ids)
                )
            )
        )
    diffs = _parse_int_list(difficulty)
    if diffs:
        stmt = stmt.where(LuoguBankProblem.difficulty.in_(diffs))
    kw = (keyword or "").strip()
    if kw:
        like = f"%{kw}%"
        stmt = stmt.where(
            LuoguBankProblem.pid.ilike(like) | LuoguBankProblem.name.ilike(like)
        )
    total = int((await session.scalar(select(func.count()).select_from(stmt.subquery()))) or 0)
    total_pages = max(1, math.ceil(total / per_page))

    if sort == "difficulty":
        stmt = stmt.order_by(LuoguBankProblem.difficulty, LuoguBankProblem.pid)
    elif sort == "submit":
        stmt = stmt.order_by(LuoguBankProblem.total_submit.desc(), LuoguBankProblem.pid)
    elif sort == "ac_rate":
        stmt = stmt.order_by(
            (LuoguBankProblem.total_accepted * 1.0 / func.max(LuoguBankProblem.total_submit, 1)).desc(),
            LuoguBankProblem.pid,
        )
    else:
        stmt = stmt.order_by(LuoguBankProblem.pid)
    rows = (
        await session.scalars(stmt.offset((page - 1) * per_page).limit(per_page))
    ).all()
    pids = [r.id for r in rows]
    tag_map = {t.id: t for t in (await session.scalars(select(LuoguBankTag))).all()}
    tag_by_problem: dict[int, list[dict]] = {}
    if pids:
        links = (
            await session.execute(
                select(LuoguBankProblemTag.problem_id, LuoguBankProblemTag.tag_id)
                .where(LuoguBankProblemTag.problem_id.in_(pids))
            )
        ).all()
        for pid, tid in links:
            t = tag_map.get(int(tid))
            if t:
                tag_by_problem.setdefault(int(pid), []).append(
                    {"id": int(tid), "name": t.name, "type": int(t.type)}
                )
    items = []
    for r in rows:
        d = _difficulty_info(r.difficulty)
        tags = sorted(
            tag_by_problem.get(r.id, []),
            key=lambda x: (0 if x["type"] == 2 else 1, x["name"]),
        )
        rate = round(r.total_accepted * 100 / r.total_submit, 1) if r.total_submit else 0.0
        items.append(
            {
                "id": r.id,
                "pid": r.pid,
                "title": r.name,
                "difficulty": r.difficulty,
                "difficulty_name": d["name"],
                "difficulty_color": d["color"],
                "full_score": r.full_score,
                "total_submit": r.total_submit,
                "total_accepted": r.total_accepted,
                "ac_rate": rate,
                "provider": r.provider_name,
                "url": f"https://www.luogu.com.cn/problem/{r.pid}",
                "tags": tags,
            }
        )
    return {
        "ok": True,
        "items": items,
        "total": total,
        "page": page,
        "per_page": per_page,
        "total_pages": total_pages,
    }


async def recommend_problems(
    session: AsyncSession,
    *,
    luogu_uid: Optional[int] = None,
    tag_ids: Optional[str | list[int]] = None,
    min_difficulty: Optional[int] = None,
    max_difficulty: Optional[int] = None,
    limit: int = 20,
    exclude_solved: bool = True,
) -> dict[str, Any]:
    """按学生已做题、目标难度区间与标签匹配推荐 B 类题目。

    排序思路：优先标签命中数、其次难度贴近目标、再参考通过率（可解性）。
    """
    limit = max(1, min(50, int(limit or 20)))
    solved: set[str] = set()
    if luogu_uid and exclude_solved:
        mids = (
            await session.scalars(
                select(Member.id).where(Member.luogu_uid == int(luogu_uid))
            )
        ).all()
        if mids:
            solved = set(
                (
                    await session.scalars(
                        select(Submission.pid).where(
                            Submission.member_id.in_(mids),
                            (Submission.status == 12) | (Submission.score >= 100),
                            Submission.pid != "",
                        )
                    )
                ).all()
            )

    stmt = select(LuoguBankProblem)
    if min_difficulty is not None:
        stmt = stmt.where(LuoguBankProblem.difficulty >= int(min_difficulty))
    if max_difficulty is not None:
        stmt = stmt.where(LuoguBankProblem.difficulty <= int(max_difficulty))
    wanted = set(_parse_int_list(tag_ids))
    if wanted:
        stmt = stmt.where(
            LuoguBankProblem.id.in_(
                select(LuoguBankProblemTag.problem_id).where(
                    LuoguBankProblemTag.tag_id.in_(wanted)
                )
            )
        )
    rows = (await session.scalars(stmt)).all()
    pids = [r.id for r in rows]
    tag_map = {t.id: t for t in (await session.scalars(select(LuoguBankTag))).all()}
    links_by_problem: dict[int, set[int]] = {}
    if pids:
        links = (
            await session.execute(
                select(LuoguBankProblemTag.problem_id, LuoguBankProblemTag.tag_id)
                .where(LuoguBankProblemTag.problem_id.in_(pids))
            )
        ).all()
        for pid, tid in links:
            links_by_problem.setdefault(int(pid), set()).add(int(tid))

    target = (
        float(max_difficulty)
        if max_difficulty is not None
        else (float(min_difficulty) if min_difficulty is not None else 2.0)
    )
    scored = []
    for r in rows:
        if exclude_solved and r.pid in solved:
            continue
        hit = links_by_problem.get(r.id, set()) & wanted if wanted else set()
        rate = r.total_accepted * 100 / r.total_submit if r.total_submit else 30.0
        score = (
            len(hit) * 12
            - abs(r.difficulty - target) * 5
            + min(rate, 80.0) / 20
        )
        if wanted and not hit:
            score -= 6
        d = _difficulty_info(r.difficulty)
        reasons = []
        if hit:
            names = [tag_map[t].name for t in hit if t in tag_map]
            reasons.append("匹配标签：" + "、".join(names[:3]))
        reasons.append(f"难度 {d['name']}")
        if luogu_uid:
            reasons.append("已排除做过的题")
        scored.append(
            {
                "pid": r.pid,
                "title": r.name,
                "difficulty": r.difficulty,
                "difficulty_name": d["name"],
                "difficulty_color": d["color"],
                "ac_rate": round(rate, 1),
                "url": f"https://www.luogu.com.cn/problem/{r.pid}",
                "score": round(score, 2),
                "reason": " · ".join(reasons),
            }
        )
    scored.sort(key=lambda x: (-x["score"], x["pid"]))
    return {
        "ok": True,
        "items": scored[:limit],
        "total_candidates": len(rows),
        "solved_excluded": len(solved) if luogu_uid else 0,
    }
