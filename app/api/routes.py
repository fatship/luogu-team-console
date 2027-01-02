"""REST API 路由。"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import async_session
from ..version import APP_UPDATED_AT, APP_VERSION
from ..luogu.client import LuoguClient, LuoguAuthError
from ..services import awards as award_service
from ..services import content_score as content_score_service
from ..services import luogu_contests as luogu_contest_service
from ..models import (
    Alert,
    Award,
    Assignment,
    AssignmentProblem,
    Contest,
    ContestParticipant,
    InterestGroup,
    InterestGroupMember,
    LocalProblemTeam,
    Member,
    MonitorRule,
    ParentAccount,
    Problem,
    ScoreSnapshot,
    Student,
    StudentAccount,
    Submission,
    Team,
)
from ..schemas import (
    AddProblemsIn,
    AlertOut,
    AwardOut,
    AwardReviewIn,
    AssignmentOut,
    ContestOut,
    CreateAssignmentIn,
    CreateContestIn,
    CreateGroupIn,
    CreateProblemIn,
    ContestSyncIn,
    CreateRuleIn,
    CreateTeamIn,
    GroupMemberOut,
    InterestGroupOut,
    MemberOut,
    MessageOut,
    ProblemOut,
    RetireIn,
    SearchProblemIn,
    StudentOut,
    SubmissionOut,
    TeamOut,
    TeamOutWithCount,
    UpdateGroupIn,
    UpdateStudentIn,
    UpgradeIn,
)
from ..services import (
    auth as auth_service,
    grade as grade_service,
    groups as group_service,
    luogu_credentials as credential_service,
    monitor,
    profile as profile_service,
    scoring as scoring_service,
    students as student_service,
    sync,
)
from ..services.clock import china_month_start_utc
from ..services.status import evaluate_practice_status

router = APIRouter(prefix="/api")

# 当前请求的团队 / 管理员上下文：由中间件注入。
CURRENT_TEAM_ID: ContextVar[Optional[int]] = ContextVar(
    "current_team_id", default=None
)
CURRENT_ADMIN_ID: ContextVar[Optional[int]] = ContextVar(
    "current_admin_id", default=None
)


def _team_ctx() -> Optional[int]:
    return CURRENT_TEAM_ID.get()


def _admin_id() -> int:
    return int(CURRENT_ADMIN_ID.get() or 0)


async def get_session() -> AsyncSession:
    async with async_session() as session:
        yield session


async def _client(session: AsyncSession, admin_id: Optional[int] = None) -> LuoguClient:
    """按当前管理员（或显式指定管理员）绑定的洛谷凭证创建客户端。"""
    aid = admin_id if admin_id is not None else (CURRENT_ADMIN_ID.get() or 0)
    try:
        return await credential_service.client_for_admin(session, aid)
    except LuoguAuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


async def _get_team(session: AsyncSession, team_id: Optional[int] = None) -> Team:
    """解析当前管理员名下的团队。

    显式 team_id 必须归当前管理员，否则 403；未显式指定时优先用请求
    上下文 ?team_id=，其次当前管理员名下 luogu_team_id 最小的团队。
    """
    admin_id = _admin_id()
    if not admin_id:
        raise HTTPException(status_code=401, detail="未登录管理员")
    if team_id:
        team = await session.scalar(
            select(Team).where(
                Team.luogu_team_id == team_id,
                Team.owner_admin_id == admin_id,
            )
        )
        if team is None:
            raise HTTPException(
                status_code=403, detail="该团队不存在或不属于当前管理员账号"
            )
        return team

    ctx_tid = _team_ctx()
    if ctx_tid:
        team = await session.scalar(
            select(Team).where(
                Team.luogu_team_id == ctx_tid,
                Team.owner_admin_id == admin_id,
            )
        )
        if team is not None:
            return team
        # 请求上下文里是其他管理员名下的团队：明确拒绝，不返回自己别的团队数据
        other_exists = await session.scalar(
            select(Team.id).where(Team.luogu_team_id == ctx_tid)
        )
        if other_exists is not None:
            raise HTTPException(
                status_code=403, detail="该团队不属于当前管理员账号，无权访问"
            )
    team = await session.scalar(
        select(Team)
        .where(Team.owner_admin_id == admin_id)
        .order_by(Team.luogu_team_id)
        .limit(1)
    )
    if team is None:
        raise HTTPException(
            status_code=400,
            detail="当前管理员账号名下还没有团队，请先到「团队管理」添加团队",
        )
    return team


async def _resolve_team_id(session: AsyncSession, team_id: Optional[int] = None) -> int:
    """解析当前管理员名下的洛谷团队 ID（用于归属校验与比较）。"""
    return (await _get_team(session, team_id)).luogu_team_id


async def _get_group(session: AsyncSession, group_id: int) -> InterestGroup:
    """读取当前管理员名下的兴趣组；其他管理员的兴趣组一律视为不存在。"""
    g = await session.scalar(
        select(InterestGroup).where(
            InterestGroup.id == group_id,
            InterestGroup.owner_admin_id == _admin_id(),
        )
    )
    if g is None:
        raise HTTPException(status_code=404, detail="兴趣组不存在")
    return g


async def _validate_group_students(
    session: AsyncSession, student_ids: list[int]
) -> list[int]:
    """兴趣组成员只能挑选当前管理员名下团队的学生。"""
    if not student_ids:
        return []
    ids = list(dict.fromkeys(int(x) for x in student_ids))
    rows = await session.execute(
        select(Student.id)
        .join(Team, Student.team_id == Team.id)
        .where(Student.id.in_(ids), Team.owner_admin_id == _admin_id())
    )
    allowed = {int(r[0]) for r in rows.all()}
    if len(allowed) != len(ids):
        raise HTTPException(
            status_code=403, detail="包含不属于当前管理员所管理团队的学生"
        )
    return ids


async def _resolve_problem(session: AsyncSession, pid: str) -> Problem:
    problem = await session.scalar(select(Problem).where(Problem.pid == pid))
    if problem is None:
        problem = Problem(pid=pid, title=pid)
        session.add(problem)
        await session.flush()
    return problem


# ---------- 基础 ----------


@router.get("/health")
async def health() -> dict:
    return {"ok": True, "service": "luogu-coach-workbench"}


@router.get("/config")
async def config(session: AsyncSession = Depends(get_session)) -> dict:
    """当前管理员的基础配置：绑定的洛谷账号与名下团队（不共享全局凭证）。"""
    admin_id = _admin_id()
    cred = await credential_service.get_credential(session, admin_id)
    teams = (
        await session.scalars(
            select(Team)
            .where(Team.owner_admin_id == admin_id)
            .order_by(Team.luogu_team_id)
        )
    ).all()
    current = None
    ctx_tid = _team_ctx()
    if ctx_tid:
        current = next((t for t in teams if t.luogu_team_id == ctx_tid), None)
    if current is None and teams:
        current = teams[0]
    return {
        "team_id": current.luogu_team_id if current else 0,
        "default_team_id": teams[0].luogu_team_id if teams else 0,
        "team_ids": [t.luogu_team_id for t in teams],
        "has_credentials": bool(cred and cred.client_id and cred.uid_cookie),
        "luogu_uid": cred.luogu_uid if cred else 0,
        "luogu_name": cred.luogu_name if cred else "",
        "team": TeamOut.model_validate(current).model_dump() if current else None,
    }


# ---------- 同步 ----------


@router.post("/sync/members", response_model=MessageOut)
async def sync_members(session: AsyncSession = Depends(get_session)) -> MessageOut:
    client = await _client(session)
    try:
        team = await _get_team(session)
        count = await sync.sync_members(client, session, team)
        # 同步成员时顺带维护学生档案（从团队备注解析姓名/班级）
        stud = await student_service.sync_students(client, session, team)
        # 洛谷团队中已删除的人自动加入退队名单（不删历史数据，可恢复）
        left = await sync.mark_missing_members_left(client, session, team)
        msg = f"已同步 {count} 名成员，学生档案新建 {stud['created']} / 更新 {stud['updated']}"
        if left["marked"]:
            msg += f"；自动标记退队 {left['marked']} 人：{'、'.join(left['names'])}"
        elif left["skipped_reason"]:
            msg += f"；{left['skipped_reason']}"
        return MessageOut(
            ok=True,
            message=msg,
            data={"count": count, **stud, "left_marked": left["marked"]},
        )
    except (LuoguAuthError, Exception) as e:  # noqa: BLE001
        return MessageOut(ok=False, message=f"同步失败：{e}")
    finally:
        await client.close()


@router.post("/sync/students", response_model=MessageOut)
async def sync_students(session: AsyncSession = Depends(get_session)) -> MessageOut:
    """仅根据洛谷团队备注重建/更新学生档案（不改提交数据）。"""
    client = await _client(session)
    try:
        team = await _get_team(session)
        stud = await student_service.sync_students(client, session, team)
        return MessageOut(
            ok=True,
            message=(
                f"学生档案：新建 {stud['created']}，更新 {stud['updated']}；"
                f"备注变化 {stud['remarks']}，姓名更新 {stud['names']}"
                "（手动修正过的档案不覆盖）"
            ),
            data=stud,
        )
    except (LuoguAuthError, Exception) as e:  # noqa: BLE001
        return MessageOut(ok=False, message=f"同步失败：{e}")
    finally:
        await client.close()


@router.post("/sync/submissions", response_model=MessageOut)
async def sync_submissions(
    uid: Optional[int] = None,
    active_days: Optional[int] = None,
    session: AsyncSession = Depends(get_session),
) -> MessageOut:
    """同步练习状态。uid 优先（单个学生）；否则按 active_days 活跃度筛选；都不传则全量。"""
    client = await _client(session)
    try:
        team = await _get_team(session)
        q = select(Member).where(Member.team_id == team.id, Member.left_team.is_(False), Member.graduated.is_(False))
        if uid is not None:
            q = q.where(Member.luogu_uid == uid)
        members = (await session.scalars(q)).all()

        # 活跃度过滤：uid 指定单个学生时忽略，只同步最近 active_days 天有提交的学生
        if uid is None and active_days:
            now = datetime.utcnow()
            kept = []
            for m in members:
                last = m.last_submit_at
                if last is None:
                    continue
                cmp = last.replace(tzinfo=None) if last.tzinfo else last
                if (now - cmp).days <= active_days:
                    kept.append(m)
            members = kept

        import asyncio

        total = 0
        succeeded = 0
        failed: list[str] = []
        for i, m in enumerate(members):
            if i:  # 请求之间留 0.3s 间隔，降低触发洛谷限流的概率
                await asyncio.sleep(0.3)
            try:
                total += await sync.sync_member_submissions(client, session, m)
                succeeded += 1
            except Exception:  # noqa: BLE001 - 单个学生失败不中断整批
                failed.append(m.luogu_name or str(m.luogu_uid))
        # 标签补全改为按学生画像时按需进行（避免全量补全耗时过久）
        if uid is not None:
            scope = f"学生 {members[0].luogu_name}" if members else "该学生"
        elif active_days:
            scope = f"近{active_days}天活跃学生"
        else:
            scope = "全部学生"
        msg = f"已同步{scope}{succeeded}/{len(members)} 人，共 {total} 条近期提交。"
        if failed:
            msg += f" 失败 {len(failed)} 人（{', '.join(failed[:5])}）"
        return MessageOut(
            ok=True,
            message=msg,
            data={"count": total, "members": len(members), "succeeded": succeeded, "failed": failed},
        )
    except (LuoguAuthError, Exception) as e:  # noqa: BLE001
        return MessageOut(ok=False, message=f"同步失败：{e}")
    finally:
        await client.close()


@router.post("/sync/contest", response_model=MessageOut)
async def sync_contest(
    contest_id: int, session: AsyncSession = Depends(get_session)
) -> MessageOut:
    client = await _client(session)
    try:
        team = await _get_team(session)
        contest = await sync.sync_contest(client, session, team, contest_id)
        return MessageOut(
            ok=True,
            message=f"已同步比赛《{contest.name}》",
            data={"contest_id": contest.id},
        )
    except (LuoguAuthError, Exception) as e:  # noqa: BLE001
        return MessageOut(ok=False, message=f"同步失败：{e}")
    finally:
        await client.close()


@router.post("/sync/snapshots", response_model=MessageOut)
async def make_snapshots(session: AsyncSession = Depends(get_session)) -> MessageOut:
    try:
        team = await _get_team(session)
        count = await sync.take_snapshots(session, team)
        return MessageOut(ok=True, message=f"已生成 {count} 条成绩快照", data={"count": count})
    except Exception as e:  # noqa: BLE001
        return MessageOut(ok=False, message=f"生成失败：{e}")


@router.post("/monitor/evaluate", response_model=MessageOut)
async def evaluate(session: AsyncSession = Depends(get_session)) -> MessageOut:
    try:
        team = await _get_team(session)
        count = await monitor.evaluate_rules(session, team)
        return MessageOut(ok=True, message=f"生成 {count} 条预警", data={"count": count})
    except Exception as e:  # noqa: BLE001
        return MessageOut(ok=False, message=f"评估失败：{e}")


# ---------- 查询 ----------


@router.get("/students", response_model=list[StudentOut])
async def list_students(session: AsyncSession = Depends(get_session)) -> list:
    """学生档案列表，按班级、姓名排序，附带最近提交时间与解题数。"""
    team = await _get_team(session)
    rows = (
        await session.scalars(
            select(Student).where(Student.team_id == team.id, Student.left_team.is_(False), Student.graduated.is_(False))
        )
    ).all()

    member_ids = [s.member_id for s in rows]
    last_submit: dict[int, object] = {}
    last_active: dict[int, object] = {}
    solved: dict[int, int] = {}
    solved_windows: dict[int, dict[int, int]] = {30: {}, 180: {}}
    month_solved: dict[int, int] = {}
    if member_ids:
        from sqlalchemy import func

        ls = await session.execute(
            select(Member.id, func.max(Submission.submit_time))
            .join(Submission, Submission.member_id == Member.id)
            .where(Member.id.in_(member_ids))
            .group_by(Member.id)
        )
        last_submit = {r[0]: r[1] for r in ls.all()}

        # 最近一次「洛谷官方题库提交」：排除 U/T 私有题库与比赛提交
        la = await session.execute(
            select(Member.id, func.max(Submission.submit_time))
            .join(Submission, Submission.member_id == Member.id)
            .where(
                Member.id.in_(member_ids),
                Submission.pid != "",
                ~Submission.pid.startswith("U"),
                ~Submission.pid.startswith("T"),
                Submission.is_contest.is_(False),
                Submission.contest_id.is_(None),
            )
            .group_by(Member.id)
        )
        for r in la.all():
            last = r[1]
            if last:
                last_active[r[0]] = last.replace(tzinfo=None) if last.tzinfo else last

        sc = await session.execute(
            select(Submission.member_id, func.count())
            .where(
                Submission.member_id.in_(member_ids),
                Submission.score >= 100,
            )
            .group_by(Submission.member_id)
        )
        solved = {r[0]: r[1] for r in sc.all()}

        # 洛谷官方累计通过题数（用户主页 passedProblemCount），优先于本地提交去重
        passed = {
            r[0]: r[1]
            for r in (
                await session.execute(
                    select(Member.id, Member.passed_problem_count).where(
                        Member.id.in_(member_ids),
                        Member.passed_problem_count > 0,
                    )
                )
            ).all()
        }

        # 本月（北京时间自然月）完成题目数，口径与兴趣组学习概览一致
        month_start = china_month_start_utc()
        ms = await session.execute(
            select(
                Submission.member_id,
                func.count(func.distinct(Submission.pid)),
            )
            .where(
                Submission.member_id.in_(member_ids),
                Submission.submit_time >= month_start,
                Submission.pid != "",
                (Submission.score >= 100) | (Submission.status == 12),
            )
            .group_by(Submission.member_id)
        )
        month_solved = {r[0]: int(r[1]) for r in ms.all()}

        # 近 30 / 180 天完成题目数：去重 pid，AC 或满分（与画像口径一致）
        now = datetime.utcnow()
        for days in (30, 180):
            win = await session.execute(
                select(
                    Submission.member_id,
                    func.count(func.distinct(Submission.pid)),
                )
                .where(
                    Submission.member_id.in_(member_ids),
                    Submission.submit_time >= now - timedelta(days=days),
                    Submission.pid != "",
                    (Submission.score >= 100) | (Submission.status == 12),
                )
                .group_by(Submission.member_id)
            )
            solved_windows[days] = {r[0]: int(r[1]) for r in win.all()}

    result = []
    now = datetime.utcnow()
    # 成员管理页按「本月已解题」从多到少呈现，同数再按班级/姓名排
    ordered = sorted(
        rows,
        key=lambda x: (-month_solved.get(x.member_id, 0), x.class_name, x.name),
    )
    for s in ordered:
        out = StudentOut.model_validate(s)
        out.last_submit_at = last_submit.get(s.member_id)
        active = last_active.get(s.member_id)
        out.last_active_at = active
        if active:
            out.active_days = max(0, (now - active).days)
        ps = evaluate_practice_status(active, now)
        out.practice_status = ps["status"]
        out.practice_label = ps["label"]
        out.solved_count = passed.get(s.member_id) or solved.get(s.member_id, 0)
        out.solved_30d = solved_windows[30].get(s.member_id, 0)
        out.solved_180d = solved_windows[180].get(s.member_id, 0)
        out.solved_month = month_solved.get(s.member_id, 0)
        result.append(out)
    return result


@router.post("/students/{student_id}/reset-password", response_model=MessageOut)
async def reset_student_password(
    student_id: int, session: AsyncSession = Depends(get_session)
) -> MessageOut:
    """管理员重置学生密码为洛谷用户名，并强制下次登录修改密码 + 确认班级。"""
    team = await _get_team(session)
    student = await session.scalar(
        select(Student).where(Student.id == student_id, Student.team_id == team.id)
    )
    if student is None:
        raise HTTPException(status_code=404, detail="学生不存在")
    if not student.luogu_name:
        raise HTTPException(status_code=400, detail="该学生没有洛谷用户名，无法重置")

    account = await session.scalar(
        select(StudentAccount).where(StudentAccount.student_id == student_id)
    )
    if account is None:
        from sqlalchemy.exc import IntegrityError

        parent_same = await session.scalar(
            select(ParentAccount.id).where(
                func.lower(ParentAccount.username) == student.luogu_name.lower()
            )
        )
        if parent_same:
            raise HTTPException(
                status_code=400,
                detail=f"用户名 {student.luogu_name} 已被家长账号使用，请先处理重名",
            )
        password_hash, salt = auth_service.hash_password(student.luogu_name)
        account = StudentAccount(
            student_id=student_id,
            username=student.luogu_name,
            password_hash=password_hash,
            salt=salt,
            must_change_password=True,
            profile_completed=False,
        )
        session.add(account)
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            raise HTTPException(status_code=400, detail="该洛谷用户名已有账号，请先处理重名")

    password_hash, salt = auth_service.hash_password(student.luogu_name)
    account.password_hash = password_hash
    account.salt = salt
    account.must_change_password = True
    account.profile_completed = False
    account.password_changed_at = datetime.utcnow()
    await session.commit()
    await auth_service.delete_student_sessions(session, account.id)
    return MessageOut(
        ok=True,
        message=(
            f"已重置 {student.luogu_name} 的密码为洛谷用户名；"
            "该学生下次登录需强制修改密码并确认班级"
        ),
    )


@router.get("/students/classes", response_model=list[dict])
async def list_classes(session: AsyncSession = Depends(get_session)) -> list:
    """按班级分组统计学生数量。"""
    from sqlalchemy import func

    team = await _get_team(session)
    rows = await session.execute(
        select(Student.class_name, func.count())
        .where(Student.team_id == team.id, Student.left_team.is_(False), Student.graduated.is_(False))
        .group_by(Student.class_name)
        .order_by(Student.class_name)
    )
    return [{"class_name": r[0], "count": r[1]} for r in rows.all()]


@router.get("/students/profiles", response_model=dict)
async def student_profiles(session: AsyncSession = Depends(get_session)) -> dict:
    """全部学生的练习画像（难度分布/算法标签/擅长算法），key 为 uid。"""
    team = await _get_team(session)
    profiles = await profile_service.build_team_profiles(session, team)
    # 用 luogu_uid 作 key，便于前端按学生 ID 关联
    by_uid = {}
    for member_id, prof in profiles.items():
        member = await session.get(Member, member_id)
        if member:
            by_uid[str(member.luogu_uid)] = prof
    total_tags: dict[str, int] = {}
    for prof in profiles.values():
        for tag, c in prof["tags"].items():
            total_tags[tag] = total_tags.get(tag, 0) + c
    return {
        "profiles": by_uid,
        "tag_summary": dict(sorted(total_tags.items(), key=lambda x: -x[1])),
    }


@router.get("/students/{uid}/profile", response_model=dict)
async def student_profile(uid: int, session: AsyncSession = Depends(get_session)) -> dict:
    """单个学生的练习画像。缺失的题目标签会按需补全（首次稍慢，之后走缓存）。"""
    team = await _get_team(session)
    member = await session.scalar(
        select(Member).where(
            Member.team_id == team.id,
            Member.luogu_uid == uid,
            Member.left_team.is_(False), Member.graduated.is_(False),
        )
    )
    if not member:
        raise HTTPException(status_code=404, detail="成员不存在")
    client = await _client(session)
    try:
        return await profile_service.build_profile(session, member, client)
    finally:
        await client.close()


@router.get("/students/{uid}/content-score", response_model=dict)
async def student_content_score(uid: int, session: AsyncSession = Depends(get_session)) -> dict:
    """管理端查看单个学生的内容评分（证书 / 组内比赛 / 洛谷公开赛）。"""
    team = await _get_team(session)
    student = await session.scalar(
        select(Student).where(
            Student.team_id == team.id,
            Student.luogu_uid == uid,
            Student.left_team.is_(False),
        )
    )
    if student is None:
        raise HTTPException(status_code=404, detail="学生不存在")
    return await content_score_service.student_content_score(session, student)


def _blank_luogu_sync_status() -> dict:
    return {
        "running": False,
        "total": 0,
        "done": 0,
        "contests": 0,
        "downloaded": 0,
        "skipped": 0,
        "current_index": 0,
        "contest_total": 0,
        "current_contest": "",
        "note": "",
        "created": 0,
        "updated": 0,
        "removed": 0,
        "rating_fixed": 0,
        "failed": 0,
        "message": "尚未同步",
    }


# 每个管理员独立的后台同步进度（不同管理员互不阻塞、互不串看）
_LUOGU_SYNC_STATUS: dict[int, dict] = {}


def _sync_status_for(admin_id: int) -> dict:
    return _LUOGU_SYNC_STATUS.setdefault(int(admin_id), _blank_luogu_sync_status())


async def _run_luogu_sync(
    team_id: int, months: int = 0, scope: str = "", admin_id: int = 0
) -> None:
    """后台按比赛驱动批量同步，避免 HTTP 请求长时间挂起。

    从官方比赛列表拉取范围内所有**已结束** Div 赛；已有名次的学生不再重复查询，
    进度（当前比赛/比赛进度/跳过数）实时写入状态接口供前端展示。
    """
    status = _sync_status_for(admin_id)
    status.update(
        running=True, total=0, done=0, contests=0, downloaded=0, skipped=0,
        current_index=0, contest_total=0, current_contest="", note="正在发现比赛",
        created=0, updated=0, removed=0, rating_fixed=0, failed=0, message="同步中",
    )
    _floor, label = luogu_contest_service.resolve_scope(scope, months)
    async with async_session() as session:
        students = list(
            (
                await session.scalars(
                    select(Student).where(
                        Student.team_id == team_id,
                        Student.left_team.is_(False),
                        Student.graduated.is_(False),
                    )
                )
            ).all()
        )
        status["total"] = len(students)
        client = None
        try:
            client = await _client(session, admin_id)
            result = await luogu_contest_service.sync_students_luogu_contests(
                client, session, students, months=months, scope=scope,
                progress=lambda patch: status.update(patch),
            )
            status["contests"] = int(result.get("contests") or 0)
            status["downloaded"] = int(result.get("downloaded") or 0)
            status["skipped"] = int(result.get("skipped") or 0)
            status["created"] = int(result.get("created") or 0)
            status["updated"] = int(result.get("updated") or 0)
            status["removed"] = int(result.get("removed") or 0)
            status["rating_fixed"] = int(result.get("rating_fixed") or 0)
            status["done"] = len(students)
        except Exception as exc:
            status["failed"] = 1
            status["message"] = f"同步失败：{str(exc)[:120]}"
            status["note"] = status["message"]
        finally:
            if client is not None:
                await client.close()
            status["running"] = False
    if not status["failed"]:
        status["message"] = (
            f"{label}同步完成：共 {status['contests']} 场已结束比赛，"
            f"查询榜单 {status['downloaded']} 场、跳过已有名次 {status['skipped']} 场；"
            f"{status['done']} 名学生，新增 {status['created']} 条、更新 {status['updated']} 条、"
            f"清理 {status['removed']} 条、修正评级 {status['rating_fixed']} 条"
        )
        status["note"] = status["message"]


@router.get("/content-scores/team", response_model=dict)
async def team_content_scores(session: AsyncSession = Depends(get_session)) -> dict:
    """团队内容评分排名：按证书 / 组内比赛 / 洛谷公开赛汇总排序。"""
    team = await _get_team(session)
    students = (
        await session.scalars(
            select(Student).where(
                Student.team_id == team.id,
                Student.left_team.is_(False),
                Student.graduated.is_(False),
            )
        )
    ).all()
    rows = await content_score_service.team_content_scores(session, list(students))
    return {"team": team.name, "rows": rows, "count": len(rows)}


@router.post("/luogu-contests/sync", response_model=MessageOut)
async def sync_luogu_contests(
    background_tasks: BackgroundTasks,
    months: int = 0,
    scope: str = "",
    session: AsyncSession = Depends(get_session),
) -> MessageOut:
    """批量同步当前团队学生的洛谷公开赛成绩（后台按比赛驱动）。

    默认 scope=incremental（近 30 天增量，已有名次自动跳过）；
    也保留 month/quarter/year/3years 与 months=1/3/12/36 供历史回补。
    """
    admin_id = _admin_id()
    status = _sync_status_for(admin_id)
    if status.get("running"):
        return MessageOut(ok=False, message="已有同步任务在运行")
    months = max(0, min(36, months))
    scope = scope if scope in luogu_contest_service.SCOPE_LABEL else "incremental"
    team = await _get_team(session)
    background_tasks.add_task(_run_luogu_sync, team.id, months, scope, admin_id)
    return MessageOut(ok=True, message="已启动后台同步，可在状态接口查看进度")


@router.get("/luogu-contests/sync/status", response_model=dict)
async def luogu_sync_status() -> dict:
    """查看当前管理员的后台同步进度。"""
    return dict(_sync_status_for(_admin_id()))


# ================================================================
# 兴趣组：洛谷官方比赛参与
# ================================================================


@router.get("/groups/{group_id}/luogu-contests", response_model=dict)
async def group_luogu_contests(
    group_id: int, session: AsyncSession = Depends(get_session)
) -> dict:
    """兴趣组学生参加洛谷官方 Rated 公开赛的情况。"""
    await _get_group(session, group_id)
    return await group_service.group_official_contests(session, group_id)


async def _run_group_luogu_sync(
    group_id: int, months: int = 0, scope: str = "", admin_id: int = 0
) -> None:
    """后台同步兴趣组学生的洛谷官方比赛成绩（按比赛驱动，完整榜单）。

    与团队同步共用当前管理员的进度状态：只同步已结束比赛，已有名次不重复查询。
    """
    status = _sync_status_for(admin_id)
    status.update(
        running=True, total=0, done=0, contests=0, downloaded=0, skipped=0,
        current_index=0, contest_total=0, current_contest="", note="正在发现比赛",
        created=0, updated=0, removed=0, rating_fixed=0, failed=0, message="同步中",
    )
    _floor, label = luogu_contest_service.resolve_scope(scope, months)
    async with async_session() as session:
        people = await group_service.get_group_students(session, group_id)
        # 同一 uid 在各团队都可能有档案，全部同步，避免统计页只看到其中一份记录。
        student_ids = sorted({
            sid for p in people for sid in (p.get("all_student_ids") or p["student_ids"])
        })
        students = list(
            (
                await session.scalars(
                    select(Student).where(Student.id.in_(student_ids))
                )
            ).all()
        )
        status["total"] = len(students)
        client = None
        try:
            client = await _client(session, admin_id)
            result = await luogu_contest_service.sync_students_luogu_contests(
                client, session, students, months=months, scope=scope,
                progress=lambda patch: status.update(patch),
            )
            status["contests"] = int(result.get("contests") or 0)
            status["downloaded"] = int(result.get("downloaded") or 0)
            status["skipped"] = int(result.get("skipped") or 0)
            status["created"] = int(result.get("created") or 0)
            status["updated"] = int(result.get("updated") or 0)
            status["removed"] = int(result.get("removed") or 0)
            status["rating_fixed"] = int(result.get("rating_fixed") or 0)
            status["done"] = len(students)
        except Exception as exc:
            status["failed"] = 1
            status["message"] = f"同步失败：{str(exc)[:120]}"
            status["note"] = status["message"]
        finally:
            if client is not None:
                await client.close()
            status["running"] = False
    if not status["failed"]:
        status["message"] = (
            f"{label}同步完成：共 {status['contests']} 场已结束比赛，"
            f"查询榜单 {status['downloaded']} 场、跳过已有名次 {status['skipped']} 场；"
            f"{status['done']} 名学生，新增 {status['created']} 条、更新 {status['updated']} 条、"
            f"清理 {status['removed']} 条、修正评级 {status['rating_fixed']} 条"
        )
        status["note"] = status["message"]


@router.post("/groups/{group_id}/luogu-contests/sync", response_model=MessageOut)
async def sync_group_luogu_contests(
    group_id: int,
    background_tasks: BackgroundTasks,
    months: int = 0,
    scope: str = "",
    session: AsyncSession = Depends(get_session),
) -> MessageOut:
    """后台批量同步兴趣组学生的洛谷官方比赛成绩。

    scope=month/quarter/year/3years；兼容 months=1/3/12/36，0 表示不限。
    """
    admin_id = _admin_id()
    status = _sync_status_for(admin_id)
    if status.get("running"):
        return MessageOut(ok=False, message="已有同步任务在运行")
    await _get_group(session, group_id)
    months = max(0, min(36, months))
    scope = scope if scope in luogu_contest_service.SCOPE_LABEL else ""
    background_tasks.add_task(_run_group_luogu_sync, group_id, months, scope, admin_id)
    return MessageOut(ok=True, message="已启动后台同步，可在状态接口查看进度")


@router.get("/notices", response_model=dict)
async def home_notices(
    low_days: int = 7, min_solved: int = 3, session: AsyncSession = Depends(get_session)
) -> dict:
    """首页提示：待确认班级的新学生 + 低练习状态学生。"""
    team = await _get_team(session)
    return await profile_service.home_notices(session, team, low_days, min_solved)


@router.get("/stats/activity", response_model=dict)
async def activity_stats(
    days: int = 90,
    class_name: Optional[str] = None,
    uid: Optional[int] = None,
    active_days: Optional[int] = None,
    session: AsyncSession = Depends(get_session),
) -> dict:
    """做题时间统计：每日趋势、星期/时段分布、成员排行。active_days 为全局活跃度过滤。"""
    team = await _get_team(session)
    return await profile_service.activity_stats(session, team, days, class_name, uid, active_days)


@router.put("/students/{student_id}", response_model=MessageOut)
async def update_student(
    student_id: int,
    body: UpdateStudentIn,
    session: AsyncSession = Depends(get_session),
) -> MessageOut:
    """教练手动修正学生姓名/年级/班级/备注。修正后同步不再覆盖这些字段。"""
    student = await session.get(Student, student_id)
    if not student:
        raise HTTPException(status_code=404, detail="学生档案不存在")
    if body.name is not None:
        student.name = body.name.strip()
    if body.grade is not None:
        grade = grade_service.normalize_grade(body.grade)
        student.grade = grade
        # 手动设为"毕业"或改回在读，同步维护毕业状态
        graduated = grade_service.is_graduated(grade)
        student.graduated = graduated
        member = await session.get(Member, student.member_id)
        if member:
            member.graduated = graduated
    if body.class_name is not None:
        student.class_name = grade_service.canonical_class(
            body.class_name.strip() or Student.UNKNOWN_CLASS
        )
    if body.notes is not None:
        student.notes = body.notes
    student.manual_edited = True
    await session.commit()
    return MessageOut(ok=True, message="学生档案已更新", data={"id": student_id})


# ================================================================
# 年级 / 班级与一键升级
# ================================================================


def _as_naive(dt: datetime | None) -> datetime | None:
    """SQLite 读回的时间可能为 naive，也可能带时区，统一成 naive UTC。"""
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt


def _upgrade_season_start(now: datetime | None = None) -> datetime:
    """9 月升级季的起点：9 月至次年 8 月算同一季。"""
    now = now or datetime.utcnow()
    year = now.year if now.month >= 9 else now.year - 1
    return datetime(year, 9, 1)


def _already_upgraded(team: Team) -> bool:
    last = _as_naive(team.last_upgrade_at)
    return bool(last and last >= _upgrade_season_start())


@router.get("/grades/upgrade-preview")
async def upgrade_preview(session: AsyncSession = Depends(get_session)) -> dict:
    """预览当前团队的一键升级结果（不写库）。"""
    team = await _get_team(session)
    rows = await session.execute(
        select(Student, Member)
        .join(Member, Student.member_id == Member.id)
        .where(
            Student.team_id == team.id,
            Student.left_team.is_(False),
            Student.graduated.is_(False),
        )
        .order_by(Student.grade, Student.class_name, Student.name)
    )
    plans = []
    summary: dict[str, int] = {}
    for stu, _ in rows.all():
        next_grade = grade_service.upgrade_grade(stu.grade)
        if not next_grade:
            continue
        plans.append({
            "student_id": stu.id,
            "name": stu.name or stu.luogu_name,
            "luogu_uid": stu.luogu_uid,
            "grade": stu.grade,
            "class_name": stu.class_name,
            "next_grade": next_grade,
            "will_graduate": next_grade == grade_service.GRADUATED,
        })
        key = f"{stu.grade} → {next_grade}"
        summary[key] = summary.get(key, 0) + 1
    return {
        "team_id": team.luogu_team_id,
        "total": len(plans),
        "graduating": sum(1 for p in plans if p["will_graduate"]),
        "already_upgraded": _already_upgraded(team),
        "last_upgrade_at": (
            team.last_upgrade_at.isoformat() if team.last_upgrade_at else None
        ),
        "unchanged": True,
        "summary": summary,
        "plans": plans,
    }


@router.post("/grades/upgrade", response_model=MessageOut)
async def upgrade_grades(
    body: UpgradeIn, session: AsyncSession = Depends(get_session)
) -> MessageOut:
    """一键升年级。高三 → 毕业（并从统计中排除）。需 confirm=True 才执行。"""
    if not body.confirm:
        return MessageOut(ok=False, message="请先确认升级预览，再执行升级")
    team = await _get_team(session)
    if _already_upgraded(team) and not body.force:
        return MessageOut(
            ok=False,
            message="本升级季已执行过升级，为避免连升两级已阻止。如确需重升，请使用 force=true。",
        )
    q = (
        select(Student, Member)
        .join(Member, Student.member_id == Member.id)
        .where(
            Student.team_id == team.id,
            Student.left_team.is_(False),
            Student.graduated.is_(False),
        )
    )
    if body.student_ids:
        q = q.where(Student.id.in_(body.student_ids))
    rows = (await session.execute(q)).all()

    upgraded = 0
    graduated = 0
    summary: dict[str, int] = {}
    for stu, member in rows:
        next_grade = grade_service.upgrade_grade(stu.grade)
        if not next_grade:
            continue
        key = f"{stu.grade} → {next_grade}"
        summary[key] = summary.get(key, 0) + 1
        stu.grade = next_grade
        # 升级结果视为已确认档案，后续同步不再用旧备注覆盖年级/班级
        stu.manual_edited = True
        if next_grade == grade_service.GRADUATED:
            stu.graduated = True
            member.graduated = True
            graduated += 1
        else:
            upgraded += 1
    team.last_upgrade_at = datetime.utcnow()
    await session.commit()
    msg = f"已升级 {upgraded} 人"
    if graduated:
        msg += f"，{graduated} 人毕业并移出统计范围"
    return MessageOut(
        ok=True,
        message=msg,
        data={"upgraded": upgraded, "graduated": graduated, "summary": summary},
    )


@router.get("/members", response_model=list[MemberOut])
async def list_members(session: AsyncSession = Depends(get_session)) -> list:
    team = await _get_team(session)
    members = (
        await session.scalars(
            select(Member).where(Member.team_id == team.id, Member.left_team.is_(False), Member.graduated.is_(False))
        )
    ).all()
    return [MemberOut.model_validate(m) for m in members]


@router.get("/members/{uid}/submissions", response_model=list[SubmissionOut])
async def member_submissions(
    uid: int, limit: int = 50, session: AsyncSession = Depends(get_session)
) -> list:
    team = await _get_team(session)
    member = await session.scalar(
        select(Member).where(
            Member.team_id == team.id,
            Member.luogu_uid == uid,
            Member.left_team.is_(False), Member.graduated.is_(False),
        )
    )
    if not member:
        raise HTTPException(status_code=404, detail="成员不存在")
    subs = (
        await session.scalars(
            select(Submission)
            .where(Submission.member_id == member.id)
            .order_by(Submission.submit_time.desc())
            .limit(limit)
        )
    ).all()
    return [SubmissionOut.model_validate(s) for s in subs]


@router.get("/assignments", response_model=list[AssignmentOut])
async def list_assignments(session: AsyncSession = Depends(get_session)) -> list:
    team = await _get_team(session)
    rows = (
        await session.scalars(select(Assignment).where(Assignment.team_id == team.id))
    ).all()
    return [AssignmentOut.model_validate(a) for a in rows]


@router.get("/contests", response_model=list[ContestOut])
async def list_contests(session: AsyncSession = Depends(get_session)) -> list:
    team = await _get_team(session)
    rows = (
        await session.scalars(select(Contest).where(Contest.team_id == team.id))
    ).all()
    return [ContestOut.model_validate(c) for c in rows]


@router.get("/monitor/alerts", response_model=list[AlertOut])
async def list_alerts(
    only_unresolved: bool = True, session: AsyncSession = Depends(get_session)
) -> list:
    team = await _get_team(session)
    members = (
        await session.scalars(
            select(Member).where(Member.team_id == team.id, Member.left_team.is_(False), Member.graduated.is_(False))
        )
    ).all()
    member_ids = [m.id for m in members]
    stmt = select(Alert).where(Alert.member_id.in_(member_ids))
    if only_unresolved:
        stmt = stmt.where(Alert.resolved.is_(False))
    stmt = stmt.order_by(Alert.created_at.desc())
    rows = (await session.scalars(stmt)).all()
    return [AlertOut.model_validate(a) for a in rows]


@router.get("/dashboard")
async def dashboard(session: AsyncSession = Depends(get_session)) -> dict:
    team = await _get_team(session)
    members = (
        await session.scalars(
            select(Member).where(Member.team_id == team.id, Member.left_team.is_(False), Member.graduated.is_(False))
        )
    ).all()
    alerts = (
        await session.scalars(
            select(Alert).where(
                Alert.member_id.in_([m.id for m in members]), Alert.resolved.is_(False)
            )
        )
    ).all()
    assignments = (
        await session.scalars(select(Assignment).where(Assignment.team_id == team.id))
    ).all()
    contests = (
        await session.scalars(select(Contest).where(Contest.team_id == team.id))
    ).all()
    student_rows = (
        await session.scalars(
            select(Student).where(Student.team_id == team.id, Student.left_team.is_(False), Student.graduated.is_(False))
        )
    ).all()
    unknown_class = sum(1 for s in student_rows if s.class_name == Student.UNKNOWN_CLASS)
    return {
        "team": TeamOut.model_validate(team).model_dump(),
        "member_count": len(members),
        "student_count": len(student_rows),
        "unknown_class_count": unknown_class,
        "alert_count": len(alerts),
        "assignment_count": len(assignments),
        "contest_count": len(contests),
        "alerts": [AlertOut.model_validate(a).model_dump() for a in alerts[:10]],
    }


# ---------- 写：作业 / 比赛 / 题目 ----------


@router.post("/assignments", response_model=MessageOut)
async def create_assignment(
    body: CreateAssignmentIn, session: AsyncSession = Depends(get_session)
) -> MessageOut:
    client = await _client(session)
    try:
        team = await _get_team(session)
        luogu_training_id = None
        if body.pids and body.kind == "training":
            res = await client.create_training(body.title, body.description)
            luogu_training_id = res.get("id")
            if luogu_training_id:
                await client.add_training_problems(luogu_training_id, body.pids)
        assignment = Assignment(
            team_id=team.id,
            luogu_training_id=luogu_training_id,
            title=body.title,
            description=body.description,
            kind=body.kind,
            due_at=body.due_at,
        )
        session.add(assignment)
        await session.flush()
        for pid in body.pids:
            problem = await _resolve_problem(session, pid)
            session.add(
                AssignmentProblem(assignment_id=assignment.id, problem_id=problem.id)
            )
        await session.commit()
        return MessageOut(ok=True, message="作业已创建", data={"id": assignment.id})
    except (LuoguAuthError, Exception) as e:  # noqa: BLE001
        return MessageOut(ok=False, message=f"创建失败：{e}")
    finally:
        await client.close()


@router.post("/assignments/{assignment_id}/add_problems", response_model=MessageOut)
async def add_problems(
    assignment_id: int, body: AddProblemsIn, session: AsyncSession = Depends(get_session)
) -> MessageOut:
    client = await _client(session)
    try:
        assignment = await session.get(Assignment, assignment_id)
        if not assignment:
            raise HTTPException(status_code=404, detail="作业不存在")
        if assignment.luogu_training_id and body.pids:
            await client.add_training_problems(assignment.luogu_training_id, body.pids)
        for pid in body.pids:
            problem = await _resolve_problem(session, pid)
            exists = await session.scalar(
                select(AssignmentProblem).where(
                    AssignmentProblem.assignment_id == assignment_id,
                    AssignmentProblem.problem_id == problem.id,
                )
            )
            if not exists:
                session.add(
                    AssignmentProblem(
                        assignment_id=assignment_id, problem_id=problem.id
                    )
                )
        await session.commit()
        return MessageOut(ok=True, message=f"已添加 {len(body.pids)} 题")
    except (LuoguAuthError, Exception) as e:  # noqa: BLE001
        return MessageOut(ok=False, message=f"添加失败：{e}")
    finally:
        await client.close()


@router.post("/contests", response_model=MessageOut)
async def create_contest(
    body: CreateContestIn, session: AsyncSession = Depends(get_session)
) -> MessageOut:
    client = await _client(session)
    try:
        team = await _get_team(session)
        start = int(body.start_time.timestamp()) if body.start_time else None
        end = int(body.end_time.timestamp()) if body.end_time else None
        res = await client.create_contest(body.name, body.rule_type, start, end)
        contest_id = res.get("id")
        if not contest_id:
            return MessageOut(ok=False, message="洛谷未返回比赛 ID，可能参数不完整")
        if body.pids:
            scores = {pid: body.scores.get(pid, 100) for pid in body.pids}
            await client.edit_contest_problems(contest_id, body.pids, scores)
        contest = Contest(
            team_id=team.id,
            luogu_contest_id=contest_id,
            name=body.name,
            rule_type=body.rule_type,
            start_time=body.start_time,
            end_time=body.end_time,
        )
        session.add(contest)
        await session.commit()
        return MessageOut(
            ok=True, message=f"比赛已创建（洛谷 ID {contest_id}）", data={"luogu_id": contest_id}
        )
    except (LuoguAuthError, Exception) as e:  # noqa: BLE001
        return MessageOut(ok=False, message=f"创建失败：{e}")
    finally:
        await client.close()


@router.post("/problems", response_model=MessageOut)
async def create_problem(
    body: CreateProblemIn, session: AsyncSession = Depends(get_session)
) -> MessageOut:
    client = await _client(session)
    try:
        res = await client.create_problem(
            title=body.title,
            difficulty=body.difficulty,
            description=body.description,
            input_format=body.input_format,
            output_format=body.output_format,
            example_input=body.example_input,
            example_output=body.example_output,
        )
        pid = res.get("pid")
        if not pid:
            return MessageOut(ok=False, message="洛谷未返回题目 PID")
        await _resolve_problem(session, pid)
        await session.commit()
        return MessageOut(ok=True, message=f"题目已创建（{pid}）", data={"pid": pid})
    except (LuoguAuthError, Exception) as e:  # noqa: BLE001
        return MessageOut(ok=False, message=f"创建失败：{e}")
    finally:
        await client.close()


@router.post("/problems/search", response_model=dict)
async def search_problems(
    body: SearchProblemIn, session: AsyncSession = Depends(get_session)
) -> dict:
    client = await _client(session)
    try:
        data = await client.search_problems(body.keyword, body.page)
        problems = data.get("problems") or []
        result = []
        for p in problems:
            result.append(
                {
                    "pid": p.get("pid"),
                    "title": p.get("title"),
                    "difficulty": p.get("difficulty"),
                }
            )
        return {"ok": True, "count": len(result), "problems": result}
    except (LuoguAuthError, Exception) as e:  # noqa: BLE001
        return {"ok": False, "message": str(e), "problems": []}
    finally:
        await client.close()


# ---------- 监控规则 ----------


@router.post("/rules", response_model=MessageOut)
async def create_rule(
    body: CreateRuleIn, session: AsyncSession = Depends(get_session)
) -> MessageOut:
    team = await _get_team(session)
    rule = MonitorRule(
        team_id=team.id, name=body.name, kind=body.kind, threshold=body.threshold
    )
    session.add(rule)
    await session.commit()
    return MessageOut(ok=True, message="规则已创建", data={"id": rule.id})


@router.get("/rules", response_model=list)
async def list_rules(session: AsyncSession = Depends(get_session)) -> list:
    team = await _get_team(session)
    rows = (
        await session.scalars(select(MonitorRule).where(MonitorRule.team_id == team.id))
    ).all()
    return [
        {"id": r.id, "name": r.name, "kind": r.kind, "threshold": r.threshold, "enabled": r.enabled}
        for r in rows
    ]


# ================================================================
# 团队管理：账号下的多个洛谷团队
# ================================================================


async def _team_card(session: AsyncSession, team: Team) -> dict:
    """构造团队卡片：成员数 / 学生档案数 / 近14天活跃数。"""
    from sqlalchemy import func as _func

    member_count = await session.scalar(
        select(_func.count()).where(
            Member.team_id == team.id, Member.left_team.is_(False), Member.graduated.is_(False)
        )
    )
    student_count = await session.scalar(
        select(_func.count()).where(
            Student.team_id == team.id, Student.left_team.is_(False), Student.graduated.is_(False)
        )
    )
    left_count = await session.scalar(
        select(_func.count()).where(
            Student.team_id == team.id, Student.left_team.is_(True)
        )
    )
    graduated_count = await session.scalar(
        select(_func.count()).where(
            Student.team_id == team.id, Student.graduated.is_(True)
        )
    )
    now = datetime.utcnow()
    cutoff = now - timedelta(days=14)
    active = await session.scalar(
        select(_func.count())
        .where(
            Member.team_id == team.id,
            Member.left_team.is_(False), Member.graduated.is_(False),
            Member.last_submit_at >= cutoff,
        )
    )
    return {
        "id": team.id,
        "luogu_team_id": team.luogu_team_id,
        "name": team.name,
        "description": team.description,
        "member_count": int(member_count or 0),
        "student_count": int(student_count or 0),
        "active_count": int(active or 0),
        "left_count": int(left_count or 0),
        "graduated_count": int(graduated_count or 0),
    }


@router.get("/teams", response_model=list[TeamOutWithCount])
async def list_teams(session: AsyncSession = Depends(get_session)) -> list:
    """当前管理员名下的团队列表（不同管理员互不可见对方的团队）。"""
    teams = (
        await session.scalars(
            select(Team)
            .where(Team.owner_admin_id == _admin_id())
            .order_by(Team.luogu_team_id)
        )
    ).all()
    return [await _team_card(session, t) for t in teams]


@router.post("/teams", response_model=MessageOut)
async def add_team(
    body: CreateTeamIn, session: AsyncSession = Depends(get_session)
) -> MessageOut:
    """添加一个当前管理员洛谷账号有管理员权限的团队。

    先校验当前管理员已绑定洛谷凭证，再用该凭证拉取 /user/mine/team，
    只有 type>=2（管理员/创建者）的团队才允许纳入管理；一个团队同时只能
    归属一个管理员账号，避免不同管理员管理同一团队。
    """
    admin_id = _admin_id()
    existing = await session.scalar(
        select(Team).where(Team.luogu_team_id == body.luogu_team_id)
    )
    if existing:
        if existing.owner_admin_id == admin_id:
            return MessageOut(ok=False, message=f"团队 {body.luogu_team_id} 已在管理中")
        return MessageOut(
            ok=False,
            message=f"团队 {body.luogu_team_id} 已由其他管理员账号管理，不能重复添加",
        )
    try:
        client = await _client(session)
    except HTTPException as exc:
        return MessageOut(ok=False, message=str(exc.detail))
    try:
        user, managed = await client.get_identity_and_managed_teams()
    except Exception as exc:  # noqa: BLE001
        return MessageOut(
            ok=False, message=f"校验洛谷团队权限失败：{str(exc)[:120]}"
        )
    finally:
        await client.close()

    item = next((t for t in managed if int(t["id"]) == body.luogu_team_id), None)
    if item is None:
        who = user.get("name") or user.get("uid") or "当前绑定账号"
        return MessageOut(
            ok=False,
            message=(
                f"绑定的洛谷账号（{who}）没有团队 {body.luogu_team_id} 的管理员权限，无法添加。"
                "只能添加该洛谷账号在「我管理的团队」中具有管理员/创建者权限的团队。"
            ),
        )
    team = Team(
        luogu_team_id=body.luogu_team_id,
        name=(body.name or "").strip() or item.get("name") or f"团队{body.luogu_team_id}",
        description=body.description,
        owner_admin_id=admin_id,
    )
    session.add(team)
    await session.commit()
    return MessageOut(
        ok=True,
        message=f"团队 {body.luogu_team_id} 已添加，请到「更新操作」同步团队成员",
        data={"luogu_team_id": body.luogu_team_id, "id": team.id},
    )


@router.post("/teams/{luogu_team_id}/sync", response_model=MessageOut)
async def sync_team(
    luogu_team_id: int, session: AsyncSession = Depends(get_session)
) -> MessageOut:
    """同步指定团队的成员与学生档案。"""
    client = await _client(session)
    try:
        team = await _get_team(session, luogu_team_id)
        count = await sync.sync_members(client, session, team)
        stud = await student_service.sync_students(client, session, team)
        left = await sync.mark_missing_members_left(client, session, team)
        msg = (
            f"团队 {luogu_team_id}：同步 {count} 名成员，"
            f"学生档案新建 {stud['created']} / 更新 {stud['updated']}"
        )
        if left["marked"]:
            msg += f"；自动标记退队 {left['marked']} 人：{'、'.join(left['names'])}"
        elif left["skipped_reason"]:
            msg += f"；{left['skipped_reason']}"
        return MessageOut(
            ok=True,
            message=msg,
            data={"count": count, **stud, "left_marked": left["marked"]},
        )
    except (LuoguAuthError, Exception) as e:  # noqa: BLE001
        return MessageOut(ok=False, message=f"同步失败：{e}")
    finally:
        await client.close()


@router.delete("/teams/{luogu_team_id}", response_model=MessageOut)
async def remove_team(
    luogu_team_id: int, session: AsyncSession = Depends(get_session)
) -> MessageOut:
    """从管理中移除团队（连同其成员/学生/作业等数据）。兴趣组成员会一并清理。"""
    team = await session.scalar(
        select(Team).where(
            Team.luogu_team_id == luogu_team_id,
            Team.owner_admin_id == _admin_id(),
        )
    )
    if not team:
        return MessageOut(ok=False, message="团队不存在或不属于当前管理员账号")
    from sqlalchemy import delete as _delete

    # 兴趣组中属于本团队的学生先移除
    stu_ids = (
        await session.scalars(select(Student.id).where(Student.team_id == team.id))
    ).all()
    member_ids = (
        await session.scalars(select(Member.id).where(Member.team_id == team.id))
    ).all()
    if stu_ids:
        await session.execute(
            _delete(InterestGroupMember).where(
                InterestGroupMember.student_id.in_(stu_ids)
            )
        )
    # 依赖成员的子表
    if member_ids:
        await session.execute(
            _delete(Alert).where(Alert.member_id.in_(member_ids))
        )
        await session.execute(
            _delete(ScoreSnapshot).where(ScoreSnapshot.member_id.in_(member_ids))
        )
        await session.execute(
            _delete(Submission).where(Submission.member_id.in_(member_ids))
        )
        await session.execute(
            _delete(Student).where(Student.member_id.in_(member_ids))
        )
    # 作业/比赛相关
    assignment_ids = (
        await session.scalars(select(Assignment.id).where(Assignment.team_id == team.id))
    ).all()
    if assignment_ids:
        await session.execute(
            _delete(AssignmentProblem).where(
                AssignmentProblem.assignment_id.in_(assignment_ids)
            )
        )
        await session.execute(
            _delete(ScoreSnapshot).where(
                ScoreSnapshot.assignment_id.in_(assignment_ids)
            )
        )
    contest_ids = (
        await session.scalars(select(Contest.id).where(Contest.team_id == team.id))
    ).all()
    if contest_ids:
        await session.execute(
            _delete(ScoreSnapshot).where(ScoreSnapshot.contest_id.in_(contest_ids))
        )
    await session.execute(
        _delete(Assignment).where(Assignment.team_id == team.id)
    )
    await session.execute(_delete(Contest).where(Contest.team_id == team.id))
    await session.execute(
        _delete(MonitorRule).where(MonitorRule.team_id == team.id)
    )
    # v0.17.0：仅解除题库与团队的关联，管理员名下的题目与测试数据完整保留
    await session.execute(_delete(LocalProblemTeam).where(LocalProblemTeam.team_id == team.id))
    await session.execute(_delete(Member).where(Member.team_id == team.id))
    await session.execute(_delete(Student).where(Student.team_id == team.id))
    await session.delete(team)
    await session.commit()
    return MessageOut(ok=True, message=f"团队 {luogu_team_id} 已移除")


# ================================================================
# 退队名单：名单内学生不计入任何团队统计
# ================================================================


@router.get("/retired", response_model=list[GroupMemberOut])
async def list_retired(session: AsyncSession = Depends(get_session)) -> list:
    """当前团队的退队名单（含最近提交/解题数，便于教练核对）。"""
    from sqlalchemy import func as _func

    team = await _get_team(session)
    rows = await session.execute(
        select(Student, Member, Team)
        .join(Member, Student.member_id == Member.id)
        .join(Team, Student.team_id == Team.id)
        .where(Student.team_id == team.id, Student.left_team.is_(True))
        .order_by(Student.class_name, Student.name)
    )
    triples = rows.all()
    member_ids = [m.id for _, m, _ in triples]
    solved_map: dict[int, int] = {}
    if member_ids:
        sc = await session.execute(
            select(Submission.member_id, _func.count(_func.distinct(Submission.pid)))
            .where(
                Submission.member_id.in_(member_ids),
                (Submission.score >= 100) | (Submission.status == 12),
                Submission.pid != "",
            )
            .group_by(Submission.member_id)
        )
        solved_map = {r[0]: int(r[1]) for r in sc.all()}

    now = datetime.utcnow()
    result = []
    for stu, mem, team_row in triples:
        last = mem.last_submit_at
        if last and last.tzinfo:
            last = last.astimezone(timezone.utc).replace(tzinfo=None)
        idle = (now - last).days if last else None
        result.append({
            "student_id": stu.id,
            "luogu_uid": stu.luogu_uid,
            "luogu_name": stu.luogu_name,
            "name": stu.name or stu.luogu_name,
            "grade": stu.grade,
            "class_name": stu.class_name,
            "graduated": stu.graduated,
            "team_id": team_row.id,
            "luogu_team_id": team_row.luogu_team_id,
            "team_name": team_row.name,
            "solved_count": solved_map.get(mem.id, 0),
            "last_submit_at": last.isoformat() if last else None,
            "idle_days": idle,
            "active": idle is not None and idle <= 14,
            "left_team": True,
        })
    return result


@router.post("/retired", response_model=MessageOut)
async def update_retired(
    body: RetireIn, session: AsyncSession = Depends(get_session)
) -> MessageOut:
    """批量加入/移出退队名单。left_team=True 加入，False 恢复。同步维护 Student 与 Member。"""
    if not body.student_ids:
        return MessageOut(ok=False, message="未指定学生")
    students = (
        await session.scalars(select(Student).where(Student.id.in_(body.student_ids)))
    ).all()
    if not students:
        return MessageOut(ok=False, message="未找到这些学生档案")
    member_ids = [s.member_id for s in students]
    for s in students:
        s.left_team = body.left_team
    if member_ids:
        members = (
            await session.scalars(select(Member).where(Member.id.in_(member_ids)))
        ).all()
        for m in members:
            m.left_team = body.left_team
    await session.commit()
    action = "加入退队名单" if body.left_team else "恢复在队"
    return MessageOut(
        ok=True,
        message=f"已将 {len(students)} 名学生{action}",
        data={"count": len(students), "left_team": body.left_team},
    )


# ================================================================
# 全局学生池：建兴趣组时跨团队挑选学生
# ================================================================


@router.get("/students/all", response_model=list[GroupMemberOut])
async def list_all_students(session: AsyncSession = Depends(get_session)) -> list:
    """所有已管理团队的学生，按洛谷 uid 合并（同一账号只出现一条），用于挑选兴趣组成员。"""
    from sqlalchemy import func as _func

    rows = await session.execute(
        select(Student, Member, Team)
        .join(Member, Student.member_id == Member.id)
        .join(Team, Student.team_id == Team.id)
        .where(
            Team.owner_admin_id == _admin_id(),
            Student.left_team.is_(False),
            Student.graduated.is_(False),
        )
        .order_by(Team.luogu_team_id, Student.class_name, Student.name)
    )
    all_rows = rows.all()
    # uid -> 档案列表；代表档案优先手动修正 / 信息完整的
    by_uid: dict[int, list] = defaultdict(list)
    for stu, mem, team in all_rows:
        by_uid[stu.luogu_uid].append((stu, mem, team))

    member_ids = [mem.id for _, mem, _ in all_rows]
    # uid -> 官方累计通过题数（同一 uid 取各团队 member 行中的最大值）
    official_by_uid: dict[int, int] = {}
    for uid, items in by_uid.items():
        vals = [int(m.passed_problem_count or 0) for _, m, _ in items]
        official_by_uid[uid] = max(vals) if vals else 0
    # uid -> 全部提交过的题目（pid 去重）；同一账号跨团队只算一次
    solved_by_uid: dict[int, set] = defaultdict(set)
    last_by_uid: dict[int, datetime] = {}
    if member_ids:
        member_uid = {mem.id: uid for uid, items in by_uid.items() for _, mem, _ in items}
        sc = await session.execute(
            select(Submission.member_id, Submission.pid, Submission.submit_time)
            .where(
                Submission.member_id.in_(member_ids),
                (Submission.score >= 100) | (Submission.status == 12),
                Submission.pid != "",
            )
        )
        for mid, pid, submit_time in sc.all():
            uid = member_uid.get(mid)
            if uid is None:
                continue
            solved_by_uid[uid].add(pid)
            if submit_time:
                t = (
                    submit_time.astimezone(timezone.utc).replace(tzinfo=None)
                    if submit_time.tzinfo else submit_time
                )
                if uid not in last_by_uid or t > last_by_uid[uid]:
                    last_by_uid[uid] = t

    now = datetime.utcnow()
    result = []
    for uid, items in by_uid.items():
        stu = group_service._best_student([s for s, _, _ in items])
        # 代表团队：代表档案所在团队
        rep_team = next(t for s, _, t in items if s.id == stu.id)
        # 最后提交时间取该 uid 全部成员中的最大值（含未 AC 的最近提交）
        last = last_by_uid.get(uid)
        if last is None:
            for _, m, _ in items:
                lm = m.last_submit_at
                if lm:
                    lm = lm.astimezone(timezone.utc).replace(tzinfo=None) if lm.tzinfo else lm
                    if last is None or lm > last:
                        last = lm
        idle = (now - last).days if last else None
        result.append({
            "student_id": stu.id,
            "student_ids": [s.id for s, _, _ in items],
            "luogu_uid": uid,
            "luogu_name": stu.luogu_name,
            "name": stu.name or stu.luogu_name,
            "grade": stu.grade,
            "class_name": stu.class_name,
            "graduated": stu.graduated,
            "team_id": rep_team.id,
            "luogu_team_id": rep_team.luogu_team_id,
            "team_name": "、".join(dict.fromkeys(t.name for _, _, t in items)),
            "team_ids": [t.id for _, _, t in items],
            "team_names": list(dict.fromkeys(t.name for _, _, t in items)),
            "solved_count": official_by_uid.get(uid, 0) or len(solved_by_uid.get(uid, ())),
            "last_submit_at": last.isoformat() if last else None,
            "idle_days": idle,
            "active": idle is not None and idle <= 14,
        })
    return result


# ================================================================
# 兴趣组（虚拟班级）
# ================================================================


async def _group_out(session: AsyncSession, g: InterestGroup) -> dict:
    # 按洛谷 uid 归并：同一账号在多个团队各有一份档案，只算一个人
    people = await group_service.get_group_students(session, g.id)
    team_ids = {team.id for p in people for _, team in p["teams"]}
    return {
        "id": g.id,
        "name": g.name,
        "description": g.description,
        "color": g.color,
        "member_count": len(people),
        "team_count": len(team_ids),
        "created_at": g.created_at.isoformat() if g.created_at else None,
    }


@router.get("/groups", response_model=list[InterestGroupOut])
async def list_groups(session: AsyncSession = Depends(get_session)) -> list:
    groups = (
        await session.scalars(
            select(InterestGroup)
            .where(InterestGroup.owner_admin_id == _admin_id())
            .order_by(InterestGroup.id)
        )
    ).all()
    return [await _group_out(session, g) for g in groups]


@router.post("/groups", response_model=MessageOut)
async def create_group(
    body: CreateGroupIn, session: AsyncSession = Depends(get_session)
) -> MessageOut:
    student_ids = await _validate_group_students(session, body.student_ids)
    g = InterestGroup(
        name=body.name.strip(),
        description=body.description,
        color=body.color,
        owner_admin_id=_admin_id(),
    )
    session.add(g)
    await session.flush()
    count = await group_service.replace_group_members(
        session, g.id, student_ids
    )
    await session.commit()
    return MessageOut(
        ok=True,
        message=f"兴趣组「{g.name}」已创建，含 {count} 名学生",
        data={"id": g.id, "member_count": count},
    )


@router.get("/groups/{group_id}", response_model=dict)
async def get_group(
    group_id: int, session: AsyncSession = Depends(get_session)
) -> dict:
    g = await _get_group(session, group_id)
    out = await _group_out(session, g)
    people = await group_service.get_group_students(session, group_id)
    out["members"] = [
        {
            "student_id": p["student"].id,
            "student_ids": p["student_ids"],
            "luogu_uid": p["uid"],
            "luogu_name": p["student"].luogu_name,
            "name": p["student"].name or p["student"].luogu_name,
            "grade": p["student"].grade,
            "class_name": p["student"].class_name,
            "graduated": p["student"].graduated,
            "luogu_team_id": p["team"].luogu_team_id,
            "team_name": "、".join(t.name for _, t in p["teams"]),
            "team_ids": [t.id for _, t in p["teams"]],
            "team_names": [t.name for _, t in p["teams"]],
        }
        for p in people
    ]
    return out


@router.put("/groups/{group_id}", response_model=MessageOut)
async def update_group(
    group_id: int,
    body: UpdateGroupIn,
    session: AsyncSession = Depends(get_session),
) -> MessageOut:
    g = await _get_group(session, group_id)
    if body.name is not None:
        g.name = body.name.strip()
    if body.description is not None:
        g.description = body.description
    if body.color is not None:
        g.color = body.color
    count = None
    if body.student_ids is not None:
        student_ids = await _validate_group_students(session, body.student_ids)
        count = await group_service.replace_group_members(
            session, group_id, student_ids
        )
    await session.commit()
    msg = f"兴趣组「{g.name}」已更新"
    if count is not None:
        msg += f"，现有 {count} 名学生"
    return MessageOut(ok=True, message=msg, data={"id": group_id})


@router.delete("/groups/{group_id}", response_model=MessageOut)
async def delete_group(
    group_id: int, session: AsyncSession = Depends(get_session)
) -> MessageOut:
    from sqlalchemy import delete as _delete

    g = await _get_group(session, group_id)
    await session.execute(
        _delete(InterestGroupMember).where(InterestGroupMember.group_id == group_id)
    )
    await session.delete(g)
    await session.commit()
    return MessageOut(ok=True, message=f"兴趣组「{g.name}」已删除")


@router.get("/groups/{group_id}/dashboard", response_model=dict)
async def group_dashboard(
    group_id: int,
    low_days: int = 14,
    session: AsyncSession = Depends(get_session),
) -> dict:
    """虚拟班级学习状态总览：跨团队聚合做题数、活跃度、难度、算法、趋势。"""
    g = await _get_group(session, group_id)
    data = await group_service.group_summary(session, group_id, low_days=low_days)
    data["group"] = await _group_out(session, g)
    return data


# ================================================================
# 团队比赛统计（兴趣组积分排名用）
# ================================================================


@router.post("/contests/sync", response_model=MessageOut)
async def sync_contests(
    body: ContestSyncIn | None = None,
    session: AsyncSession = Depends(get_session),
) -> MessageOut:
    """同步当前团队的比赛列表与排行榜。

    contest_ids 为空：同步团队全部比赛（列表 + 每场排行榜）；
    指定 contest_ids：只同步这些比赛的排行榜。
    """
    client = await _client(session)
    try:
        team = await _get_team(session)
        ids = body.contest_ids if body else []
        if ids:
            total_parts = 0
            for cid in ids:
                res = await sync.sync_contest_scoreboard(client, session, team, cid)
                total_parts += res["participants"]
            return MessageOut(
                ok=True,
                message=f"已同步 {len(ids)} 场比赛排行榜，共 {total_parts} 条参赛记录",
                data={"contests": len(ids), "participants": total_parts},
            )
        # 默认增量：列表 upsert + 只拉取新增/未同步的已结束比赛排行榜
        res = await sync.sync_team_contests_incremental(
            client, session, team, force=bool(body.force) if body else False
        )
        msg = (
            f"团队 {team.luogu_team_id}：共 {res['contests']} 场比赛，"
            f"新同步 {res['synced']} 场、{res['participants']} 条参赛记录，"
            f"跳过 {res['skipped']} 场已同步/未结束比赛"
        )
        if res["failed"]:
            msg += f"，{res['failed']} 场排行榜拉取失败"
        return MessageOut(ok=True, message=msg, data=res)
    except (LuoguAuthError, Exception) as e:  # noqa: BLE001
        return MessageOut(ok=False, message=f"同步失败：{e}")
    finally:
        await client.close()


@router.get("/contests/synced", response_model=list[dict])
async def list_synced_contests(session: AsyncSession = Depends(get_session)) -> list:
    """已入库的比赛列表（当前团队），含参赛记录数。"""
    from sqlalchemy import func as _func

    team = await _get_team(session)
    rows = await session.execute(
        select(Contest, _func.count(ContestParticipant.id))
        .outerjoin(
            ContestParticipant,
            ContestParticipant.contest_id == Contest.luogu_contest_id,
        )
        .where(Contest.team_id == team.id)
        .group_by(Contest.id)
        .order_by(Contest.start_time.desc())
    )
    return [
        {
            "id": c.id,
            "luogu_contest_id": c.luogu_contest_id,
            "name": c.name,
            "start_time": c.start_time.isoformat() if c.start_time else None,
            "participant_count": int(n or 0),
        }
        for c, n in rows.all()
    ]


@router.get("/groups/{group_id}/contests", response_model=dict)
async def group_contest_stats(
    group_id: int, session: AsyncSession = Depends(get_session)
) -> dict:
    """兴趣组团队比赛统计：积分总榜、成员明细、参赛比赛清单。"""
    await _get_group(session, group_id)
    return await scoring_service.group_contest_stats(session, group_id)


@router.post("/groups/{group_id}/contests/sync", response_model=MessageOut)
async def sync_group_contests(
    group_id: int, session: AsyncSession = Depends(get_session)
) -> MessageOut:
    """同步兴趣组涉及的所有团队（组员所属团队）的比赛列表与排行榜。"""
    await _get_group(session, group_id)
    # 组内学生所属团队（仅同步当前管理员名下的团队）
    rows = await session.execute(
        select(Team)
        .join(Student, Student.team_id == Team.id)
        .join(InterestGroupMember, InterestGroupMember.student_id == Student.id)
        .where(
            InterestGroupMember.group_id == group_id,
            Team.owner_admin_id == _admin_id(),
            Student.left_team.is_(False),
            Student.graduated.is_(False),
        )
        .distinct()
    )
    teams = rows.scalars().all()
    if not teams:
        return MessageOut(ok=False, message="兴趣组暂无成员")

    client = await _client(session)
    try:
        total_contests = 0
        total_parts = 0
        failed = 0
        for team in teams:
            total_contests += await sync.sync_team_contest_list(client, session, team)
            contest_rows = (
                await session.scalars(
                    select(Contest).where(Contest.team_id == team.id)
                )
            ).all()
            for c in contest_rows:
                try:
                    res = await sync.sync_contest_scoreboard(
                        client, session, team, c.luogu_contest_id
                    )
                    total_parts += res["participants"]
                except Exception:  # noqa: BLE001
                    failed += 1
        return MessageOut(
            ok=True,
            message=f"同步 {len(teams)} 个团队、{total_contests} 场比赛，{total_parts} 条参赛记录"
            + (f"，{failed} 场失败" if failed else ""),
            data={"teams": len(teams), "contests": total_contests, "participants": total_parts},
        )
    except (LuoguAuthError, Exception) as e:  # noqa: BLE001
        return MessageOut(ok=False, message=f"同步失败：{e}")
    finally:
        await client.close()


@router.get("/version")
async def get_version() -> dict:
    """前端页脚展示用的版本号与更新日期（需登录）。"""
    return {"version": APP_VERSION, "updated_at": APP_UPDATED_AT}


# ---------- 竞赛奖项管理 ----------
# 库内 certificate 存的是相对路径 uploads/certificates/<name>，
# 静态目录挂在 /assets，因此这里只需拼 /assets/，避免路径重复导致 404。
AWARD_CERT_URL_PREFIX = "/assets/"


def _award_admin_dict(award: Award, student: Student, team: Team) -> dict:
    return {
        "id": award.id,
        "luogu_uid": int(award.luogu_uid or 0),
        "student_id": award.student_id,
        "title": award.title,
        "activity": award.activity,
        "award_key": award.award_key,
        "custom_name": award.custom_name,
        "custom_award": award.custom_award,
        "award_label": award.award_label,
        "activity_label": (
            award.custom_name
            if award.activity == award_service.OTHER_KEY and award.custom_name
            else award_service.activity_label(award.activity)
        ),
        "rating_label": award_service.rating_label(award.level, award.stars),
        "level": award.level,
        "stars": award.stars,
        "claimed_level": award.claimed_level,
        "award_date": award.award_date,
        "certificate": (AWARD_CERT_URL_PREFIX + award.certificate) if award.certificate else "",
        "certificate_original": award.certificate_original or "",
        "second_round_confirmed": bool(award.second_round_confirmed),
        "second_round_verified": bool(award.second_round_verified),
        "first_round_hints": award_service.first_round_hints(
            award.activity, award.note, award.certificate_original
        ),
        "note": award.note,
        "status": award.status,
        "review_note": award.review_note,
        "reviewed_by": award.reviewed_by,
        "reviewed_at": award.reviewed_at.isoformat() if award.reviewed_at else None,
        "created_at": award.created_at.isoformat() if award.created_at else None,
        "student_name": student.name,
        "student_grade": student.grade,
        "student_class": student.class_name,
        "luogu_name": student.luogu_name,
        "team_id": team.luogu_team_id if team else 0,
    }


@router.get("/awards", response_model=list[AwardOut])
async def list_awards(
    status: Optional[str] = None,
    team_id: Optional[int] = None,
    session: AsyncSession = Depends(get_session),
) -> list[dict]:
    """当前团队的奖项列表，待审批优先（按 uid 归并，跨团队档案不重复）。"""
    team = await _get_team(session, team_id)
    students = (
        await session.scalars(
            select(Student).where(
                Student.team_id == team.id,
                Student.left_team.is_(False),
                Student.graduated.is_(False),
            )
        )
    ).all()
    rep: dict[int, Student] = {}
    for s in students:
        rep.setdefault(int(s.luogu_uid or 0), s)
    uids = [u for u in rep if u]
    if not uids:
        return []
    query = select(Award).where(Award.luogu_uid.in_(uids))
    if status:
        query = query.where(Award.status == status)
    awards = (await session.scalars(query)).all()
    rows = [(a, rep[a.luogu_uid], team) for a in awards if a.luogu_uid in rep]
    order = {"pending": 0, "rejected": 1, "approved": 2}
    rows = sorted(rows, key=lambda r: (order.get(r[0].status, 9), -r[0].id))
    return [_award_admin_dict(a, s, t) for a, s, t in rows]


@router.get("/awards/certificates")
async def approved_certificates(
    group_by: str = award_service.CATEGORY_ACTIVITY,
    level: Optional[str] = None,
    keyword: str = "",
    team_id: Optional[int] = None,
    session: AsyncSession = Depends(get_session),
) -> dict:
    """已通过审核的证书分类展示（管理端证书墙）。

    仅返回 status=approved 且带证书图片的奖项；支持按竞赛活动 / 奖牌等级 /
    班级分组，可按等级筛选、按学生或奖项名搜索。成果属于「人」，因此仍按
    当前团队在队学生的 uid 归并，跨团队档案不会重复出现。
    """
    if group_by not in award_service.CATEGORY_KEYS:
        group_by = award_service.CATEGORY_ACTIVITY
    team = await _get_team(session, team_id)
    students = (
        await session.scalars(
            select(Student).where(
                Student.team_id == team.id,
                Student.left_team.is_(False),
                Student.graduated.is_(False),
            )
        )
    ).all()
    rep: dict[int, Student] = {}
    for s in students:
        rep.setdefault(int(s.luogu_uid or 0), s)
    uids = [u for u in rep if u]
    empty = {
        "ok": True, "total": 0, "students": 0, "group_by": group_by,
        "level": level or "", "keyword": keyword, "groups": [],
        "levels": [
            {"key": lv, "label": award_service.LEVEL_LABEL[lv], "count": 0}
            for lv in award_service.LEVELS
        ],
        "categories": [
            {"key": k, "label": award_service.CATEGORY_LABELS[k]}
            for k in award_service.CATEGORY_KEYS
        ],
    }
    if not uids:
        return empty
    rows = (
        await session.scalars(
            select(Award).where(
                Award.luogu_uid.in_(uids),
                Award.status == Award.STATUS_APPROVED,
                Award.certificate != "",
            )
        )
    ).all()
    rows = [a for a in rows if (a.certificate or "").strip()]
    empty["levels"] = [
        {"key": lv, "label": award_service.LEVEL_LABEL[lv],
         "count": sum(1 for a in rows if a.level == lv)}
        for lv in award_service.LEVELS
    ]
    if level in award_service.LEVELS:
        rows = [a for a in rows if a.level == level]
    else:
        level = None
    kw = (keyword or "").strip().lower()
    items: list[dict] = []
    for a in rows:
        s = rep.get(int(a.luogu_uid or 0))
        if s is None:
            continue
        d = _award_admin_dict(a, s, team)
        if kw and kw not in " ".join(
            [d["student_name"], d["luogu_name"], d["award_label"],
             d["activity_label"], d["student_class"]]
        ).lower():
            continue
        key, label = award_service.certificate_category(
            activity=a.activity, level=a.level,
            class_name=s.class_name, group_by=group_by,
        )
        d["category_key"] = key
        d["category_label"] = label
        items.append(d)

    def _sort_key(d: dict):
        try:
            dt = int((d.get("award_date") or "").replace("-", "") or 0)
        except ValueError:
            dt = 0
        return (
            -award_service.level_rank(d["level"], d["stars"]),
            -dt,
            d.get("student_name") or "",
        )

    items.sort(key=_sort_key)
    buckets: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for d in items:
        buckets[(d["category_key"], d["category_label"])].append(d)
    groups = [
        {"key": k, "label": label, "count": len(its), "items": its}
        for (k, label), its in sorted(
            buckets.items(),
            key=lambda kv: award_service.category_sort_key(kv[0][0], group_by),
        )
    ]
    return {
        **empty,
        "total": len(items),
        "students": len({d["luogu_uid"] for d in items}),
        "level": level or "",
        "groups": groups,
    }


@router.post("/awards/{award_id}/review", response_model=MessageOut)
async def review_award(
    award_id: int,
    payload: AwardReviewIn,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> MessageOut:
    """审批奖项：approve 时可修正等级，reject 时填写意见。"""
    award = await session.scalar(select(Award).where(Award.id == award_id))
    if award is None:
        raise HTTPException(status_code=404, detail="奖项不存在")
    if award.status != Award.STATUS_PENDING:
        raise HTTPException(status_code=400, detail="该奖项已审批")
    uid = int(award.luogu_uid or 0)
    if uid:
        team = await session.scalar(
            select(Team)
            .join(Student, Student.team_id == Team.id)
            .where(Student.luogu_uid == uid, Team.owner_admin_id == _admin_id())
        )
    else:
        student = await session.scalar(select(Student).where(Student.id == award.student_id))
        team = (
            await session.scalar(
                select(Team).where(
                    Team.id == student.team_id, Team.owner_admin_id == _admin_id()
                )
            )
            if student else None
        )
    if team is None:
        raise HTTPException(status_code=403, detail="无权审批其他管理员团队的奖项")
    action = (payload.action or "").strip()
    note = (payload.review_note or "").strip()
    if action == "approve":
        if payload.level:
            if payload.level not in Award.LEVEL_ORDER:
                raise HTTPException(status_code=400, detail="奖项等级无效")
            award.level = payload.level
        if payload.stars is not None:
            if payload.stars not in (1, 2, 3):
                raise HTTPException(status_code=400, detail="星级只能是 1、2 或 3")
            award.stars = payload.stars
        if not award.level:
            raise HTTPException(status_code=400, detail="请先为该奖项指定等级")
        if not award.stars:
            award.stars = 1
        if award_service.is_csp_round_activity(award.activity):
            if not payload.second_round_verified:
                raise HTTPException(
                    status_code=400,
                    detail="请先打开证书核对为 CSP-J / CSP-S 第二轮（上机认证）成绩，再勾选核对确认",
                )
            award.second_round_verified = True
        else:
            award.second_round_verified = False
        award.status = Award.STATUS_APPROVED
        award.review_note = note
    elif action == "reject":
        award.status = Award.STATUS_REJECTED
        award.review_note = note or "未通过审批"
    else:
        raise HTTPException(status_code=400, detail="审批动作无效")
    award.reviewed_by = request.state.admin or ""
    award.reviewed_at = datetime.utcnow()
    await session.commit()
    return MessageOut(ok=True, message="审批完成")


@router.delete("/awards/{award_id}", response_model=MessageOut)
async def delete_award(
    award_id: int,
    session: AsyncSession = Depends(get_session),
) -> MessageOut:
    """管理员删除奖项（含证书文件）。"""
    award = await session.scalar(select(Award).where(Award.id == award_id))
    if award is None:
        raise HTTPException(status_code=404, detail="奖项不存在")
    student = await session.scalar(select(Student).where(Student.id == award.student_id))
    team = (
        await session.scalar(
            select(Team).where(
                Team.id == student.team_id, Team.owner_admin_id == _admin_id()
            )
        )
        if student
        else None
    )
    if team is None:
        raise HTTPException(status_code=403, detail="无权操作其他管理员团队的奖项")
    cert = award.certificate
    await session.delete(award)
    await session.commit()
    if cert:
        path = Path(__file__).resolve().parent.parent / "static" / cert
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
    return MessageOut(ok=True, message="奖项已删除")
