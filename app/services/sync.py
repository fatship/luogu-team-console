"""与洛谷同步数据：团队成员、提交记录、比赛，并生成成绩快照。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import LUOGU_TEAM_ID, SYNC_RECORD_PAGE_LIMIT
from ..luogu.client import LuoguClient
from .clock import to_utc_naive
from ..models import (
    Assignment,
    AssignmentProblem,
    Contest,
    ContestParticipant,
    Member,
    Problem,
    ScoreSnapshot,
    Student,
    Submission,
    Team,
)


def _ts(ts: int | None) -> datetime | None:
    if not ts:
        return None
    return datetime.fromtimestamp(ts, tz=timezone.utc)


async def ensure_team(
    client: LuoguClient, session: AsyncSession, luogu_team_id: int | None = None
) -> Team:
    """确保团队行存在。未指定 ID 时使用默认团队。"""
    tid = luogu_team_id or LUOGU_TEAM_ID
    team = await session.scalar(select(Team).where(Team.luogu_team_id == tid))
    if team is None:
        try:
            info = await client.get_team(tid)
        except Exception:
            info = {}
        team = Team(
            luogu_team_id=tid,
            name=info.get("name") or f"团队{tid}",
            description=info.get("summary") or info.get("description") or "",
        )
        session.add(team)
        await session.commit()
    return team


async def _upsert_problem(
    session: AsyncSession, pid: str, title: str = "", difficulty: int | None = None
) -> Problem:
    problem = await session.scalar(select(Problem).where(Problem.pid == pid))
    if problem is None:
        problem = Problem(pid=pid, title=title, difficulty=difficulty)
        session.add(problem)
        await session.flush()
    else:
        if title and not problem.title:
            problem.title = title
        if difficulty is not None:
            problem.difficulty = difficulty
    return problem


async def sync_members(
    client: LuoguClient,
    session: AsyncSession,
    team: Team,
    fetch_passed: bool = True,
) -> int:
    """拉取团队成员并入库。返回成员数量。

    同时从洛谷用户主页抓取官方累计通过题数（passedProblemCount），
    这是洛谷「难易度统计」的权威口径，与本地提交去重的数量往往差很多。
    fetch_passed=False 仅使用成员列表自带的通过题数（自动增量任务用，避免逐人请求）。
    """
    members = await client.get_team_members(team.luogu_team_id)
    # uid -> 官方累计通过题数；同一 uid 在多个团队只请求一次
    passed_map: dict[int, int] = {}
    now = datetime.utcnow()
    count = 0
    for m in members:
        user = m.get("user") or m
        uid = user.get("uid")
        if uid is None:
            continue
        # 成员列表接口本身可能带 passedProblemCount
        passed = user.get("passedProblemCount") or m.get("passedProblemCount")
        if fetch_passed and passed is None and uid not in passed_map:
            try:
                detail = await client.get_user_data(int(uid))
                u = (detail or {}).get("user") or {}
                passed = u.get("passedProblemCount")
            except Exception:
                passed = None
        if passed is not None:
            try:
                passed_map[int(uid)] = int(passed)
            except (TypeError, ValueError):
                pass
        name = user.get("name") or m.get("name") or str(uid)
        nickname = m.get("nickname") or m.get("teamName") or ""
        role = m.get("role") or "member"
        existing = await session.scalar(
            select(Member).where(Member.team_id == team.id, Member.luogu_uid == uid)
        )
        if existing is None:
            session.add(
                Member(
                    team_id=team.id,
                    luogu_uid=uid,
                    luogu_name=name,
                    team_nickname=nickname,
                    role=str(role),
                    passed_problem_count=passed_map.get(int(uid), 0),
                    passed_synced_at=now if int(uid) in passed_map else None,
                )
            )
        else:
            existing.luogu_name = name
            existing.team_nickname = nickname
            existing.role = str(role)
            if int(uid) in passed_map:
                existing.passed_problem_count = passed_map[int(uid)]
                existing.passed_synced_at = now
        count += 1
    await session.commit()
    return count


async def mark_missing_members_left(
    client: LuoguClient, session: AsyncSession, team: Team
) -> dict:
    """将洛谷团队中已不存在、但本地仍标记为在队的成员自动加入退队名单。

    只把 Member.left_team 与 Student.left_team 置 True，不删除提交、档案、
    账号、兴趣组或奖项等任何历史数据，教练可在「退队名单」一键恢复。
    仅当洛谷成员列表正常返回且缺席规模合理时才执行，避免接口异常导致误判。
    """
    try:
        members = await client.get_team_members(team.luogu_team_id)
    except Exception as exc:  # noqa: BLE001
        return {"marked": 0, "names": [], "skipped_reason": f"洛谷成员列表获取失败：{exc}"}

    luogu_uids: set[int] = set()
    for m in members:
        user = m.get("user") or m
        uid = user.get("uid")
        if uid is None:
            continue
        try:
            luogu_uids.add(int(uid))
        except (TypeError, ValueError):
            continue
    if not luogu_uids:
        return {"marked": 0, "names": [], "skipped_reason": "洛谷返回空成员列表，已跳过退队判定"}

    active = (
        await session.scalars(
            select(Member).where(
                Member.team_id == team.id,
                Member.left_team.is_(False),
                Member.graduated.is_(False),
            )
        )
    ).all()
    missing = [m for m in active if int(m.luogu_uid) not in luogu_uids]
    if not missing:
        return {"marked": 0, "names": [], "skipped_reason": ""}
    preview = [(s.name or s.luogu_name) for s in (
        await session.scalars(
            select(Student).where(Student.member_id.in_([m.id for m in missing]))
        )
    ).all()] or [m.luogu_name or str(m.luogu_uid) for m in missing]
    if len(missing) >= 5 and len(missing) * 2 > len(active):
        return {
            "marked": 0,
            "names": preview[:10],
            "skipped_reason": f"洛谷名单疑似不完整（{len(missing)}/{len(active)} 人缺席），已跳过自动退队判定",
        }

    missing_ids = [m.id for m in missing]
    for m in missing:
        m.left_team = True
    students = (
        await session.scalars(
            select(Student).where(
                Student.team_id == team.id, Student.member_id.in_(missing_ids)
            )
        )
    ).all()
    for s in students:
        s.left_team = True
    await session.commit()
    names = [s.name or s.luogu_name for s in students] or [
        m.luogu_name or str(m.luogu_uid) for m in missing
    ]
    return {"marked": len(missing), "names": names[:10], "skipped_reason": ""}


async def _ingest_record(
    session: AsyncSession, member: Member, rec: dict, contest: Contest | None
) -> datetime | None:
    """把一条洛谷提交记录写入 submissions（按 member_id + record_id 幂等）。返回提交时间。"""
    rid = rec.get("id")
    if rid is None:
        return None
    problem = rec.get("problem") or {}
    pid = problem.get("pid") or rec.get("pid") or ""
    # 洛谷记录里的标题字段是 name（不是 title）
    title = problem.get("name") or problem.get("title") or ""
    difficulty = problem.get("difficulty")
    submit_ts = rec.get("submitTime") or rec.get("time")
    submit_time = _ts(submit_ts)
    if submit_time is None:
        return None

    # 题目入库
    if pid:
        await _upsert_problem(session, pid, title, difficulty)

    # 洛谷记录自带 contest 字段时即为比赛提交，即便题号是 P/B 等非 U/T 开头。
    # 注意：rec["contest"]["id"] 是洛谷比赛 ID，不是本地 contests 表主键，
    # 因此只置 is_contest，不写 contest_id（该列存本地外键）。
    rec_contest = rec.get("contest")
    is_contest = contest is not None or bool(rec_contest)

    score = int(rec.get("score") or 0)
    status = int(rec.get("status") or 0)
    language = rec.get("language") or ""

    existing = await session.scalar(
        select(Submission).where(
            Submission.member_id == member.id, Submission.record_id == rid
        )
    )
    if existing is None:
        session.add(
            Submission(
                member_id=member.id,
                record_id=rid,
                pid=pid,
                score=score,
                status=status,
                status_text=LuoguClient.status_text(status),
                language=str(language),
                submit_time=submit_time,
                is_contest=is_contest,
                contest_id=contest.id if contest else None,
            )
        )
    else:
        existing.score = score
        existing.status = status
        existing.status_text = LuoguClient.status_text(status)
        # 历史数据入库时未识别 contest 字段，重复同步时据此修正比赛标记
        if existing.is_contest != is_contest:
            existing.is_contest = is_contest
    return submit_time


async def _upsert_problems_batch(
    session: AsyncSession, info: dict[str, tuple[str, int | None]]
) -> None:
    """批量补题：一次查库，缺失的建档，已有的补标题 / 难度。"""
    if not info:
        return
    pids = list(info)
    problems = {
        p.pid: p
        for p in (await session.scalars(select(Problem).where(Problem.pid.in_(pids)))).all()
    }
    for pid, (title, difficulty) in info.items():
        p = problems.get(pid)
        if p is None:
            session.add(Problem(pid=pid, title=title, difficulty=difficulty))
            continue
        if title and not p.title:
            p.title = title
        if difficulty is not None:
            p.difficulty = difficulty


async def _ingest_records_batch(
    session: AsyncSession,
    member: Member,
    records: list[dict],
    known_ids: set[int],
    upsert_problems: bool = True,
) -> None:
    """批量入库提交：一次查出已有行，内存比对后新增/更新，由调用方统一 commit。

    与逐条 _ingest_record 的结果完全一致，但避免每条一次 SELECT + 每次 UPDATE。
    """
    if not records:
        return

    rids = [int(r["id"]) for r in records if r.get("id") is not None]
    existing: dict[int, Submission] = {}
    if rids:
        existing = {
            s.record_id: s
            for s in (
                await session.scalars(
                    select(Submission).where(
                        Submission.member_id == member.id,
                        Submission.record_id.in_(rids),
                    )
                )
            ).all()
        }

    # 题目信息按 pid 聚合（同一批内多条提交可能指向同一题）
    problem_info: dict[str, tuple[str, int | None]] = {}
    for rec in records:
        problem = rec.get("problem") or {}
        pid = problem.get("pid") or rec.get("pid") or ""
        if not pid:
            continue
        title = problem.get("name") or problem.get("title") or ""
        difficulty = problem.get("difficulty")
        prev_title, prev_diff = problem_info.get(pid, ("", None))
        problem_info[pid] = (
            prev_title or title,
            difficulty if difficulty is not None else prev_diff,
        )
    if upsert_problems:
        await _upsert_problems_batch(session, problem_info)

    for rec in records:
        rid = rec.get("id")
        if rid is None:
            continue
        submit_time = _ts(rec.get("submitTime") or rec.get("time"))
        if submit_time is None:
            continue
        problem = rec.get("problem") or {}
        pid = problem.get("pid") or rec.get("pid") or ""
        is_contest = bool(rec.get("contest"))
        score = int(rec.get("score") or 0)
        status = int(rec.get("status") or 0)
        status_text = LuoguClient.status_text(status)
        language = str(rec.get("language") or "")

        sub = existing.get(int(rid))
        if sub is None:
            session.add(
                Submission(
                    member_id=member.id,
                    record_id=int(rid),
                    pid=pid,
                    score=score,
                    status=status,
                    status_text=status_text,
                    language=language,
                    submit_time=submit_time,
                    is_contest=is_contest,
                    contest_id=None,
                )
            )
            known_ids.add(int(rid))
        else:
            # 字段有变化才赋值，避免无谓 UPDATE
            if sub.score != score:
                sub.score = score
            if sub.status != status:
                sub.status = status
            if sub.status_text != status_text:
                sub.status_text = status_text
            if sub.is_contest != is_contest:
                sub.is_contest = is_contest


async def sync_member_submissions(
    client: LuoguClient,
    session: AsyncSession,
    member: Member,
    limit_pages: int = SYNC_RECORD_PAGE_LIMIT,
) -> int:
    """拉取某成员的近期提交记录（按 uid），入库并更新最后提交时间。

    增量优化：
    1. 已入库 record_id 一次性预载；洛谷按时间倒序返回，某一页全是旧记录时
       后面的页只会更旧，立即停止翻页（多数学生第 1 页即可结束）。
    2. 新记录批量补题、批量 upsert，全程一次 commit。

    单页请求失败（超时/限流）只跳过该页，不影响已拿到的数据与后续成员。
    """
    now = datetime.now(timezone.utc)
    fetched = 0
    last_submit: datetime | None = None
    new_records: list[dict] = []
    seen_ids: set[int] = set()

    # 一次查出该成员已有记录的 id，作为增量判断依据
    known_ids: set[int] = set(
        (
            await session.scalars(
                select(Submission.record_id).where(Submission.member_id == member.id)
            )
        ).all()
    )

    for page in range(1, limit_pages + 1):
        try:
            data = await client.get_record_list(uid=member.luogu_uid, page=page)
        except Exception:  # noqa: BLE001 - 单页失败不应中断整批同步
            break
        records = data.get("records") or {}
        result = records.get("result") or []
        if not result:
            break

        page_has_new = False
        for rec in result:
            rid = rec.get("id")
            if rid is None:
                continue
            rid = int(rid)
            if rid in seen_ids:
                continue
            seen_ids.add(rid)
            fetched += 1
            st = _ts(rec.get("submitTime") or rec.get("time"))
            if st and (last_submit is None or st > last_submit):
                last_submit = st
            if rid in known_ids:
                continue
            known_ids.add(rid)
            new_records.append(rec)
            page_has_new = True

        # 整页都是旧记录：后续页更旧，无需再请求
        if not page_has_new or len(result) < 20:
            break

    await _ingest_records_batch(session, member, new_records, known_ids)

    # 只要拿到过数据就更新提交时间；整批失败时保留原值，不误判为"从未提交"
    if fetched:
        member.last_submit_at = last_submit
    member.last_sync_at = now
    await session.commit()
    return fetched


async def sync_uid_submissions(
    client: LuoguClient,
    session: AsyncSession,
    luogu_uid: int,
    members: list[Member],
    limit_pages: int = SYNC_RECORD_PAGE_LIMIT,
) -> dict:
    """按洛谷 uid 拉取一次近期提交，增量写入该 uid 名下的所有有效 Member 档案。

    增量策略与 sync_member_submissions 一致：
    1. 预载各 member 已入库的 record_id；洛谷按时间倒序返回，某一页对全部 member
       都没有新记录时立即停止翻页（多数情况第 1 页即结束）。
    2. 同一 uid 跨团队只需请求洛谷一次，新记录批量补题、批量写入各 member。
    """
    now = datetime.now(timezone.utc)
    known: dict[int, set[int]] = {}
    for m in members:
        known[m.id] = set(
            (
                await session.scalars(
                    select(Submission.record_id).where(Submission.member_id == m.id)
                )
            ).all()
        )

    fetched = 0
    pages = 0
    last_submit: datetime | None = None
    new_records: list[dict] = []
    seen_ids: set[int] = set()
    first_page_error: str | None = None

    for page in range(1, limit_pages + 1):
        try:
            data = await client.get_record_list(uid=luogu_uid, page=page)
        except Exception as exc:  # noqa: BLE001 - 单页失败不应中断已拿到的数据
            if page == 1:
                first_page_error = str(exc)
            break
        records = data.get("records") or {}
        result = records.get("result") or []
        if not result:
            break
        pages = page

        page_has_new = False
        for rec in result:
            rid = rec.get("id")
            if rid is None:
                continue
            rid = int(rid)
            if rid in seen_ids:
                continue
            seen_ids.add(rid)
            fetched += 1
            st = _ts(rec.get("submitTime") or rec.get("time"))
            if st and (last_submit is None or st > last_submit):
                last_submit = st
            if any(rid not in ids for ids in known.values()):
                new_records.append(rec)
                page_has_new = True

        if not page_has_new or len(result) < 20:
            break

    if first_page_error:
        return {"fetched": 0, "added": 0, "pages": 0, "error": first_page_error}

    # 多个 member 共享同一批新记录：题目信息只补一次，避免同会话内重复 INSERT problems
    problem_info: dict[str, tuple[str, int | None]] = {}
    for rec in new_records:
        problem = rec.get("problem") or {}
        pid = problem.get("pid") or rec.get("pid") or ""
        if not pid:
            continue
        title = problem.get("name") or problem.get("title") or ""
        difficulty = problem.get("difficulty")
        prev_title, prev_diff = problem_info.get(pid, ("", None))
        problem_info[pid] = (
            prev_title or title,
            difficulty if difficulty is not None else prev_diff,
        )
    await _upsert_problems_batch(session, problem_info)
    await session.flush()

    before = sum(len(ids) for ids in known.values())
    for m in members:
        await _ingest_records_batch(session, m, new_records, known[m.id], upsert_problems=False)
        if fetched:
            m.last_submit_at = last_submit
        m.last_sync_at = now
    added = sum(len(ids) for ids in known.values()) - before
    await session.commit()
    return {"fetched": fetched, "added": added, "pages": pages, "error": None}


async def sync_contest(
    client: LuoguClient, session: AsyncSession, team: Team, contest_id: int
) -> Contest:
    """拉取某比赛的提交记录入库，并建立/更新 Contest 行。"""
    contest = await session.scalar(
        select(Contest).where(
            Contest.team_id == team.id, Contest.luogu_contest_id == contest_id
        )
    )
    if contest is None:
        info = await client.get_contest(contest_id)
        name = info.get("name") or f"比赛{contest_id}"
        contest = Contest(
            team_id=team.id,
            luogu_contest_id=contest_id,
            name=name,
            rule_type=info.get("ruleType"),
            start_time=_ts(info.get("startTime")),
            end_time=_ts(info.get("endTime")),
        )
        session.add(contest)
        await session.commit()

    for page in range(1, SYNC_RECORD_PAGE_LIMIT + 1):
        data = await client.get_record_list(contest_id=contest_id, page=page)
        records = data.get("records") or {}
        result = records.get("result") or []
        if not result:
            break
        for rec in result:
            user = rec.get("user") or {}
            uid = user.get("uid")
            if uid is None:
                continue
            member = await session.scalar(
                select(Member).where(
                    Member.team_id == team.id, Member.luogu_uid == uid
                )
            )
            if member is None:
                member = Member(
                    team_id=team.id,
                    luogu_uid=uid,
                    luogu_name=user.get("name") or str(uid),
                )
                session.add(member)
                await session.flush()
            await _ingest_record(session, member, rec, contest)
        if len(result) < 20:
            break
    await session.commit()
    return contest


async def take_snapshots(session: AsyncSession, team: Team) -> int:
    """为团队下每个作业/比赛生成最新成绩快照。返回快照数量。"""
    members = (await session.scalars(select(Member).where(Member.team_id == team.id))).all()
    created = 0

    assignments = (
        await session.scalars(select(Assignment).where(Assignment.team_id == team.id))
    ).all()
    for assignment in assignments:
        ap_rows = (
            await session.scalars(
                select(AssignmentProblem).where(
                    AssignmentProblem.assignment_id == assignment.id
                )
            )
        ).all()
        pids = {row.problem_id: row.score_weight for row in ap_rows}
        if not pids:
            continue
        pid_to_pidstr = {}
        for pid_int in pids:
            prob = await session.get(Problem, pid_int)
            if prob:
                pid_to_pidstr[prob.pid] = pids[pid_int]
        for member in members:
            subs = (
                await session.scalars(
                    select(Submission).where(
                        Submission.member_id == member.id,
                        Submission.pid.in_(list(pid_to_pidstr.keys())),
                    )
                )
            ).all()
            best: dict[str, int] = {}
            for s in subs:
                best[s.pid] = max(best.get(s.pid, 0), s.score)
            total = sum(best.values())
            solved = sum(1 for v in best.values() if v >= 100)
            snapshot = ScoreSnapshot(
                member_id=member.id,
                assignment_id=assignment.id,
                total_score=total,
                solved_count=solved,
                submit_count=len(subs),
            )
            session.add(snapshot)
            created += 1

    contests = (
        await session.scalars(select(Contest).where(Contest.team_id == team.id))
    ).all()
    for contest in contests:
        for member in members:
            subs = (
                await session.scalars(
                    select(Submission).where(
                        Submission.member_id == member.id,
                        Submission.contest_id == contest.id,
                    )
                )
            ).all()
            best: dict[str, int] = {}
            for s in subs:
                best[s.pid] = max(best.get(s.pid, 0), s.score)
            total = sum(best.values())
            solved = sum(1 for v in best.values() if v >= 100)
            snapshot = ScoreSnapshot(
                member_id=member.id,
                contest_id=contest.id,
                total_score=total,
                solved_count=solved,
                submit_count=len(subs),
            )
            session.add(snapshot)
            created += 1

    await session.commit()
    return created


# ---------- 团队比赛与排行榜（兴趣组比赛统计用） ----------


async def sync_team_contest_list(
    client: LuoguClient, session: AsyncSession, team: Team, max_pages: int = 5
) -> int:
    """拉取团队主页的比赛列表入库，返回入库/更新的比赛数。"""
    saved = 0
    for page in range(1, max_pages + 1):
        items = await client.get_team_contests(team.luogu_team_id, page=page)
        if not items:
            break
        for c in items:
            cid = c.get("id")
            if cid is None:
                continue
            existing = await session.scalar(
                select(Contest).where(
                    Contest.team_id == team.id, Contest.luogu_contest_id == cid
                )
            )
            if existing is None:
                existing = Contest(
                    team_id=team.id,
                    luogu_contest_id=cid,
                    name=c.get("name") or f"比赛{cid}",
                )
                session.add(existing)
            else:
                existing.name = c.get("name") or existing.name
            existing.rule_type = c.get("method")
            existing.start_time = _ts(c.get("startTime"))
            existing.end_time = _ts(c.get("endTime"))
            saved += 1
        if len(items) < 20:
            break
    await session.commit()
    return saved


async def sync_contest_scoreboard(
    client: LuoguClient,
    session: AsyncSession,
    team: Team,
    luogu_contest_id: int,
    max_pages: int = 10,
) -> dict:
    """拉取一场比赛的排行榜入库，按 score 降序 / runningTime 升序计算名次。

    返回 {"participants": n, "ranked": m}。
    """
    all_result = []
    total_count = 0
    for page in range(1, max_pages + 1):
        board = await client.get_contest_scoreboard(luogu_contest_id, page=page)
        sb = board.get("scoreboard", {}) if isinstance(board, dict) else {}
        result = sb.get("result") or []
        if page == 1:
            total_count = int(sb.get("count") or len(result))
        if not result:
            break
        all_result.extend(result)
        if len(all_result) >= total_count or len(result) < 50:
            break

    # 计算名次：score 降序，runningTime 升序（0 视为无穷大，即未完成排名靠后）
    def sort_key(r):
        score = int(r.get("score") or 0)
        rt = int(r.get("runningTime") or 0)
        return (-score, rt if rt > 0 else 10**12)

    all_result.sort(key=sort_key)

    # 确保 Contest 行存在（可能只同步排行榜未同步列表）
    contest = await session.scalar(
        select(Contest).where(
            Contest.team_id == team.id,
            Contest.luogu_contest_id == luogu_contest_id,
        )
    )
    if contest is None:
        try:
            info = await client.get_contest(luogu_contest_id)
        except Exception:
            info = {}
        contest = Contest(
            team_id=team.id,
            luogu_contest_id=luogu_contest_id,
            name=info.get("name") or f"比赛{luogu_contest_id}",
            rule_type=info.get("ruleType"),
            start_time=_ts(info.get("startTime")),
            end_time=_ts(info.get("endTime")),
        )
        session.add(contest)
        await session.flush()

    participant_count = total_count or len(all_result)
    prev_key = None
    prev_rank = 0
    for idx, r in enumerate(all_result, start=1):
        user = r.get("user") or {}
        uid = user.get("uid")
        if uid is None:
            continue
        score = int(r.get("score") or 0)
        rt = int(r.get("runningTime") or 0)
        key = sort_key(r)
        # 同分且同时长并列同名次
        rank = prev_rank if key == prev_key else idx
        prev_key, prev_rank = key, rank
        tm = r.get("teamMember") or {}
        real_name = tm.get("realName") or ""
        existing = await session.scalar(
            select(ContestParticipant).where(
                ContestParticipant.contest_id == luogu_contest_id,
                ContestParticipant.uid == uid,
            )
        )
        if existing is None:
            existing = ContestParticipant(
                contest_id=luogu_contest_id, uid=uid
            )
            session.add(existing)
        existing.team_id = team.id
        existing.name = user.get("name") or ""
        existing.real_name = real_name
        existing.rank = rank
        existing.score = score
        existing.running_time = rt
        existing.participant_count = participant_count
        existing.synced_at = datetime.now(timezone.utc)

    contest.scoreboard_synced_at = datetime.now(timezone.utc).replace(tzinfo=None)
    await session.commit()
    return {"participants": len(all_result), "ranked": len(all_result)}


async def sync_team_contests_incremental(
    client: LuoguClient,
    session: AsyncSession,
    team: Team,
    *,
    force: bool = False,
    min_interval_hours: int = 24,
) -> dict:
    """团队比赛增量同步：列表 upsert + 只拉取新增/过期未同步的已结束比赛排行榜。"""
    n_contests = await sync_team_contest_list(client, session, team)
    rows = (
        await session.scalars(select(Contest).where(Contest.team_id == team.id))
    ).all()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    floor = now - timedelta(days=30)
    total_parts = synced = skipped = failed = 0
    for c in rows:
        end = to_utc_naive(c.end_time)
        if end and end > now:
            skipped += 1
            continue
        synced_at = to_utc_naive(c.scoreboard_synced_at)
        start = to_utc_naive(c.start_time)
        # 首次启用增量时，只补近 30 天比赛；更早的历史比赛按需 force=true 全量重拉
        if not force and synced_at is None and (start is None or start < floor):
            skipped += 1
            continue
        if (
            not force
            and synced_at
            and (end is None or synced_at >= end)
            and (now - synced_at).total_seconds() < min_interval_hours * 3600
        ):
            skipped += 1
            continue
        try:
            res = await sync_contest_scoreboard(
                client, session, team, c.luogu_contest_id
            )
            total_parts += res["participants"]
            synced += 1
        except Exception:  # noqa: BLE001 - 单场失败不影响其他
            failed += 1
    return {
        "contests": n_contests,
        "synced": synced,
        "skipped": skipped,
        "participants": total_parts,
        "failed": failed,
    }
