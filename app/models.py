"""领域数据模型（SQLAlchemy 2.0 异步风格）。

覆盖教练工作台的核心实体：
- Team / Member：训练团队与学生成员
- Problem / Assignment / AssignmentProblem：题目与作业（洛谷题单/训练）
- Contest：比赛
- Submission / ScoreSnapshot：提交记录与成绩快照（用于趋势监控）
- MonitorRule / Alert：状态监控规则与预警
- InterestGroup / InterestGroupMember：兴趣组（虚拟班级）及其跨团队学生成员
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Team(Base):
    __tablename__ = "teams"

    id: Mapped[int] = mapped_column(primary_key=True)
    luogu_team_id: Mapped[int] = mapped_column(unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    # 团队归属的管理员账号：不同管理员绑定各自的洛谷账号，各自管理自己的团队。
    owner_admin_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("admins.id"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    # 上次一键升级时间（每个 9 月升级季只允许升级一次，防止误点连升两级）
    last_upgrade_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class Member(Base):
    __tablename__ = "members"

    id: Mapped[int] = mapped_column(primary_key=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)
    luogu_uid: Mapped[int] = mapped_column(index=True)
    luogu_name: Mapped[str] = mapped_column(String(100), default="")
    team_nickname: Mapped[str] = mapped_column(String(100), default="")
    role: Mapped[str] = mapped_column(String(20), default="member")  # member/manager/master
    joined_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    last_submit_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    last_sync_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    # 洛谷官方累计通过题数（user.passedProblemCount），与本地抓取的提交去重口径不同。
    # 0 表示尚未抓到官方数据，展示时回退到本地提交去重值。
    passed_problem_count: Mapped[int] = mapped_column(Integer, default=0, index=True)
    passed_synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    # 退队标记：True 表示该学生已加入"退队名单"，不再计入任何团队统计。
    left_team: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    # 毕业标记：高三升级后转为毕业，同样不计入团队统计。
    graduated: Mapped[bool] = mapped_column(Boolean, default=False, index=True)


class Student(Base):
    """学生档案：把洛谷账号对应到真实学生（姓名 + 班级）。

    一个 Member（洛谷账号）对应一个 Student。姓名/班级优先从洛谷团队备注
    （realName）解析；解析不到班级时填 "待确定"。教练手动修正后 manual_edited
    置 True，后续同步不再覆盖姓名/班级，只更新账号昵称与原始备注。
    """

    __tablename__ = "students"

    UNKNOWN_CLASS = "待确定"
    UNKNOWN_GRADE = "待确定"

    id: Mapped[int] = mapped_column(primary_key=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)
    member_id: Mapped[int] = mapped_column(
        ForeignKey("members.id"), unique=True, index=True
    )
    luogu_uid: Mapped[int] = mapped_column(index=True)
    luogu_name: Mapped[str] = mapped_column(String(100), default="")
    remark: Mapped[str] = mapped_column(String(200), default="")  # 洛谷团队备注原文
    name: Mapped[str] = mapped_column(String(100), default="")  # 解析/编辑后的姓名
    # 年级与班级分离：grade 为标准年级（如"五年级/初一/高一/毕业"），
    # class_name 仅存班级（如"7班/三班"），均为"待确定"表示未识别。
    grade: Mapped[str] = mapped_column(
        String(50), default=UNKNOWN_GRADE, index=True
    )
    class_name: Mapped[str] = mapped_column(
        String(100), default=UNKNOWN_CLASS, index=True
    )  # 班级（不含年级）
    notes: Mapped[str] = mapped_column(Text, default="")  # 教练补充备注
    # 学生展示照片相对路径 uploads/photos/<name>，静态目录挂在 /assets。
    photo: Mapped[str] = mapped_column(String(300), default="")
    manual_edited: Mapped[bool] = mapped_column(Boolean, default=False)
    # 退队标记：与 Member.left_team 同步维护，便于按学生档案直接过滤。
    left_team: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    # 毕业标记：与 Member.graduated 同步维护；高三升级后为 True。
    graduated: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )


class Problem(Base):
    __tablename__ = "problems"

    id: Mapped[int] = mapped_column(primary_key=True)
    pid: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    difficulty: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    tags: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # JSON 字符串列表
    source: Mapped[str] = mapped_column(String(20), default="luogu")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Assignment(Base):
    """作业 / 训练（对应洛谷题单 training）。"""

    __tablename__ = "assignments"

    id: Mapped[int] = mapped_column(primary_key=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)
    luogu_training_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(20), default="training")  # training/contest
    due_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active")  # active/closed
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AssignmentProblem(Base):
    __tablename__ = "assignment_problems"

    id: Mapped[int] = mapped_column(primary_key=True)
    assignment_id: Mapped[int] = mapped_column(ForeignKey("assignments.id"), index=True)
    problem_id: Mapped[int] = mapped_column(ForeignKey("problems.id"), index=True)
    score_weight: Mapped[int] = mapped_column(Integer, default=100)


class Contest(Base):
    __tablename__ = "contests"

    id: Mapped[int] = mapped_column(primary_key=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)
    luogu_contest_id: Mapped[int] = mapped_column(index=True)
    name: Mapped[str] = mapped_column(String(200))
    rule_type: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    start_time: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    end_time: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="synced")
    scoreboard_synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Submission(Base):
    __tablename__ = "submissions"
    # 唯一约束按 (member_id, record_id)：同一学生可能同时属于多个团队，
    # 各团队的 member 行需要各自保存一份提交记录，否则只有一个团队能看到。
    __table_args__ = (
        UniqueConstraint("member_id", "record_id", name="uq_submission_member_record"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id"), index=True)
    problem_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("problems.id"), nullable=True, index=True
    )
    contest_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("contests.id"), nullable=True, index=True
    )
    record_id: Mapped[int] = mapped_column(index=True)
    pid: Mapped[str] = mapped_column(String(20), default="")
    score: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[int] = mapped_column(Integer, default=0)  # 洛谷提交状态码
    status_text: Mapped[str] = mapped_column(String(40), default="")
    language: Mapped[str] = mapped_column(String(20), default="")
    submit_time: Mapped[datetime] = mapped_column(DateTime)
    is_contest: Mapped[bool] = mapped_column(Boolean, default=False)


class ContestParticipant(Base):
    """比赛参赛记录：从洛谷比赛排行榜拉取，记录每位选手的名次与得分。

    用于兴趣组「团队比赛统计」：按名次阶梯赋积分并排名。
    以 (contest_id, uid) 唯一，重复同步时更新。
    """

    __tablename__ = "contest_participants"
    __table_args__ = (
        UniqueConstraint("contest_id", "uid", name="uq_contest_participant"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    contest_id: Mapped[int] = mapped_column(index=True)  # 洛谷比赛 ID
    team_id: Mapped[int] = mapped_column(
        ForeignKey("teams.id"), nullable=True, index=True
    )  # 所属团队（比赛主办/同步来源）
    uid: Mapped[int] = mapped_column(index=True)  # 洛谷用户 UID
    name: Mapped[str] = mapped_column(String(100), default="")  # 洛谷昵称
    real_name: Mapped[str] = mapped_column(String(200), default="")  # 团队备注
    rank: Mapped[int] = mapped_column(Integer, default=0)  # 名次（1 起）
    score: Mapped[int] = mapped_column(Integer, default=0)  # 总分
    running_time: Mapped[int] = mapped_column(Integer, default=0)  # 用时（秒）
    participant_count: Mapped[int] = mapped_column(Integer, default=0)  # 该场参赛总人数
    synced_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ScoreSnapshot(Base):
    """某成员在某作业/比赛上的成绩快照，用于趋势监控。"""

    __tablename__ = "score_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id"), index=True)
    assignment_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("assignments.id"), nullable=True, index=True
    )
    contest_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("contests.id"), nullable=True, index=True
    )
    total_score: Mapped[int] = mapped_column(Integer, default=0)
    solved_count: Mapped[int] = mapped_column(Integer, default=0)
    submit_count: Mapped[int] = mapped_column(Integer, default=0)
    snapshot_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class MonitorRule(Base):
    __tablename__ = "monitor_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(
        String(30)
    )  # no_submit_days / score_below / unsolved_assignments
    threshold: Mapped[int] = mapped_column(Integer, default=0)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Alert(Base):
    __tablename__ = "alerts"

    id: Mapped[int] = mapped_column(primary_key=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id"), index=True)
    rule_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("monitor_rules.id"), nullable=True
    )
    message: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(String(20), default="warning")  # info/warning/danger
    resolved: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class InterestGroup(Base):
    """兴趣组 / 虚拟班级。

    一个兴趣组是从多个洛谷团队里挑选出的学生集合，与真实团队是多对多关系：
    一个学生可加入多个兴趣组，一个兴趣组可包含来自不同团队的学生。
    成员通过 InterestGroupMember 关联到 Student（学生档案），从而复用其
    提交记录、画像、活跃度等全部监控能力。
    """

    __tablename__ = "interest_groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    color: Mapped[str] = mapped_column(String(20), default="#3b82f6")
    # 兴趣组归属创建它的管理员账号，避免跨管理员共享/串看。
    owner_admin_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("admins.id"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )


ROLE_TEACHER = "teacher"
ROLE_SYSADMIN = "admin"
ROLE_LABELS = {ROLE_TEACHER: "内容管理员", ROLE_SYSADMIN: "系统管理员"}


class Admin(Base):
    """本地管理员账号。密码用 PBKDF2 加盐哈希存储。

    role 区分两类账号：
    - teacher（内容管理员）：绑定自己的洛谷凭证，管理自己名下的团队/学生/兴趣组；
    - admin（系统管理员）：管理系统管理员账号的增删，不参与具体教学数据。
    """

    __tablename__ = "admins"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    salt: Mapped[str] = mapped_column(String(64))
    # 管理员账号类型：teacher / admin
    role: Mapped[str] = mapped_column(String(20), default=ROLE_TEACHER, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    password_changed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AdminCredential(Base):
    """管理员账号绑定的洛谷登录凭证（每个管理员独立一份）。

    只保存浏览器 Cookie 中的 __client_id 与 _uid；用于验证该洛谷账号的
    管理员权限、列出其可管理团队、以及以该账号身份调用洛谷接口。
    """

    __tablename__ = "admin_luogu_credentials"

    id: Mapped[int] = mapped_column(primary_key=True)
    admin_id: Mapped[int] = mapped_column(
        ForeignKey("admins.id"), unique=True, index=True
    )
    client_id: Mapped[str] = mapped_column(String(500), default="")
    uid_cookie: Mapped[str] = mapped_column(String(50), default="")
    luogu_uid: Mapped[int] = mapped_column(Integer, default=0, index=True)
    luogu_name: Mapped[str] = mapped_column(String(100), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )


class AdminSession(Base):
    """管理员登录会话：token 存签名 Cookie，服务端记录有效期。"""

    __tablename__ = "admin_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    token: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    admin_id: Mapped[int] = mapped_column(ForeignKey("admins.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class StudentAccount(Base):
    """学生端登录账号。

    首次登录时按洛谷用户名自动创建，初始密码同用户名；首次登录必须
    修改密码并确认班级状态。有管理员权限的账号不走学生端。
    """

    __tablename__ = "student_accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    # 登录账号按洛谷 uid 唯一；student_id 只是找到的首个团队档案。
    luogu_uid: Mapped[int] = mapped_column(Integer, index=True, default=0)
    student_id: Mapped[int] = mapped_column(
        ForeignKey("students.id"), unique=True, index=True
    )
    username: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    salt: Mapped[str] = mapped_column(String(64))
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=True)
    profile_completed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    password_changed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class StudentSession(Base):
    """学生端登录会话。"""

    __tablename__ = "student_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    token: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("student_accounts.id"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ParentAccount(Base):
    """家长账号：绑定到某个学生账号，用于查看该孩子的洛谷学习情况。

    - student_account_id 指向被绑定的学生账号（家长与学生一一多对多，
      一个学生最多可开设 2 个家长账号，上限在服务层校验）；
    - username 是家长自己的登录账号，全局唯一，与洛谷账号无关；
    - 家长登录后只能看到绑定学生的数据。
    """

    __tablename__ = "parent_accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    student_account_id: Mapped[int] = mapped_column(
        ForeignKey("student_accounts.id"), index=True
    )
    username: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    salt: Mapped[str] = mapped_column(String(64))
    # 家长称呼，如"妈妈""爸爸"；relation 用于区分关系
    display_name: Mapped[str] = mapped_column(String(50), default="")
    relation: Mapped[str] = mapped_column(String(20), default="家长")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    password_changed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class ParentSession(Base):
    """家长端登录会话（独立于管理员与学生会话）。"""

    __tablename__ = "parent_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    token: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    parent_id: Mapped[int] = mapped_column(
        ForeignKey("parent_accounts.id"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class InterestGroupMember(Base):
    """兴趣组成员：Student 与 InterestGroup 的关联表。"""

    __tablename__ = "interest_group_members"
    __table_args__ = (
        UniqueConstraint("group_id", "student_id", name="uq_group_student"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(
        ForeignKey("interest_groups.id"), index=True
    )
    # 兴趣组成员按 uid 唯一；同一 uid 在多个团队的档案只算一个人。
    luogu_uid: Mapped[int] = mapped_column(Integer, index=True, default=0)
    student_id: Mapped[int] = mapped_column(
        ForeignKey("students.id"), index=True
    )
    joined_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Award(Base):
    """学生竞赛奖项：学生申报 → 教练审批 → 学生端荣誉展示。

    level 存最终生效等级（审批时可修正），claimed_level 保留学生自报等级。
    status: pending（待审批）/ approved（已通过）/ rejected（已驳回）。
    证书图片存相对路径，文件落在 app/static/uploads/certificates/ 下。
    """

    __tablename__ = "awards"

    # 成果属于"人"，因此以洛谷 uid 为准；student_id 仅保留来源档案用于展示。
    luogu_uid: Mapped[int] = mapped_column(Integer, index=True, default=0)

    LEVEL_DIAMOND = "diamond"
    LEVEL_GOLD = "gold"
    LEVEL_SILVER = "silver"
    LEVEL_BRONZE = "bronze"
    LEVEL_IRON = "iron"
    LEVEL_ORDER = (LEVEL_DIAMOND, LEVEL_GOLD, LEVEL_SILVER, LEVEL_BRONZE, LEVEL_IRON)

    STATUS_PENDING = "pending"
    STATUS_APPROVED = "approved"
    STATUS_REJECTED = "rejected"

    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(
        ForeignKey("students.id"), index=True
    )
    title: Mapped[str] = mapped_column(String(200), default="")  # 竞赛名称（其他竞赛时学生填写）
    # v0.9：竞赛活动 key 与奖项 key（官方活动下拉选择，自动定级）
    activity: Mapped[str] = mapped_column(String(50), default="", index=True)
    award_key: Mapped[str] = mapped_column(String(50), default="")
    # 其他竞赛的展示名称与奖项名称（非 CCF 官方活动）
    custom_name: Mapped[str] = mapped_column(String(200), default="")
    custom_award: Mapped[str] = mapped_column(String(100), default="")
    # 展示用完整奖项名，如「NOIP 一等奖」「CSP-S 一级」
    award_label: Mapped[str] = mapped_column(String(200), default="")
    level: Mapped[str] = mapped_column(String(20), default=LEVEL_BRONZE, index=True)
    stars: Mapped[int] = mapped_column(Integer, default=1)  # 星级 1~3
    claimed_level: Mapped[str] = mapped_column(String(20), default=LEVEL_BRONZE)
    award_date: Mapped[str] = mapped_column(String(20), default="")  # YYYY-MM-DD
    certificate: Mapped[str] = mapped_column(String(300), default="")  # 相对路径
    certificate_original: Mapped[str] = mapped_column(String(200), default="")  # 上传原文件名
    # CSP-J / CSP-S 第二轮声明与教师核对留痕（第一轮成绩不作为收集参考）
    second_round_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    second_round_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str] = mapped_column(Text, default="")  # 学生说明
    status: Mapped[str] = mapped_column(
        String(20), default=STATUS_PENDING, index=True
    )
    review_note: Mapped[str] = mapped_column(Text, default="")  # 审批意见
    reviewed_by: Mapped[str] = mapped_column(String(100), default="")
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )


class LuoguContestAward(Base):
    """洛谷官方 Rated 公开赛（Div.1~4）自动记录。

    数据来源：用户等级分历史 + 比赛排行榜前几页；按 Division 与名次
    自动评为铜牌/铁牌 1~3 星，无需教练审批，直接进学生成果墙。
    """

    __tablename__ = "luogu_contest_awards"
    # 公开赛成绩属于"人"而非团队档案：同一 uid 在同一场比赛只能有一条记录。
    __table_args__ = (
        UniqueConstraint("luogu_uid", "contest_id", name="uq_luogu_contest_uid"),
    )

    LEVEL_BRONZE = "bronze"
    LEVEL_IRON = "iron"

    id: Mapped[int] = mapped_column(primary_key=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"), index=True)
    luogu_uid: Mapped[int] = mapped_column(index=True)
    contest_id: Mapped[int] = mapped_column(index=True)
    contest_name: Mapped[str] = mapped_column(String(300), default="")
    division: Mapped[int] = mapped_column(Integer, default=4)
    rank: Mapped[int] = mapped_column(Integer, default=0)  # 0 表示未进入榜单前 N
    participant_count: Mapped[int] = mapped_column(Integer, default=0)
    score: Mapped[int] = mapped_column(Integer, default=0)
    contest_date: Mapped[str] = mapped_column(String(20), default="")  # YYYY-MM-DD
    level: Mapped[str] = mapped_column(String(20), default=LEVEL_IRON, index=True)
    stars: Mapped[int] = mapped_column(Integer, default=1)
    content_score: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )


class ProblemCategory(Base):
    """学生自定义的题目分类（如「动态规划」「需要复习」）。

    按洛谷 uid 归属：一个账号的分类，跨团队档案都可见。
    预置模板由 is_template 标记，学生可一键启用后再改名/改色/删除。
    """

    __tablename__ = "problem_categories"
    __table_args__ = (
        UniqueConstraint("luogu_uid", "name", name="uq_problem_cat_uid_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    luogu_uid: Mapped[int] = mapped_column(index=True)
    name: Mapped[str] = mapped_column(String(100))
    color: Mapped[str] = mapped_column(String(20), default="#3b82f6")
    icon: Mapped[str] = mapped_column(String(20), default="📁")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_template: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ProblemArchive(Base):
    """学生归档的题目：一道题一段做题感受，可挂到多个分类。

    按洛谷 uid 归属，同一 uid 同一道题只归档一次（唯一约束）。
    标题/难度做快照，避免题目表缺记录时无法显示。
    """

    __tablename__ = "problem_archives"
    __table_args__ = (
        UniqueConstraint("luogu_uid", "pid", name="uq_problem_archive_uid_pid"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    luogu_uid: Mapped[int] = mapped_column(index=True)
    pid: Mapped[str] = mapped_column(String(30), index=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    difficulty: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")  # 做题感受
    solved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)  # 首次完成时间
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )


class ProblemArchiveCode(Base):
    """学生归档题目的代码版本：同一道题可保存多个版本的代码。

    按 archive_id 关联归档、按 luogu_uid 归属学生；version_no 在同一归档内递增。
    """

    __tablename__ = "problem_archive_codes"
    __table_args__ = (
        UniqueConstraint("archive_id", "version_no", name="uq_archive_code_version"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    archive_id: Mapped[int] = mapped_column(
        ForeignKey("problem_archives.id", ondelete="CASCADE"), index=True
    )
    luogu_uid: Mapped[int] = mapped_column(index=True)
    version_no: Mapped[int] = mapped_column(Integer, default=1)
    label: Mapped[str] = mapped_column(String(60), default="")
    language: Mapped[str] = mapped_column(String(20), default="cpp")
    code: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )


class ProblemCategoryLink(Base):
    """归档题目与分类的多对多关联：一道题可属于多个分类。"""

    __tablename__ = "problem_category_links"
    __table_args__ = (
        UniqueConstraint("archive_id", "category_id", name="uq_problem_link"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    archive_id: Mapped[int] = mapped_column(
        ForeignKey("problem_archives.id", ondelete="CASCADE"), index=True
    )
    category_id: Mapped[int] = mapped_column(
        ForeignKey("problem_categories.id", ondelete="CASCADE"), index=True
    )


class GroupRankSnapshot(Base):
    """兴趣组排名历史快照（按洛谷 uid + 兴趣组 + 北京时间自然日唯一）。

    家长查看兴趣组排名时写入当日快照，用于展示排名变化趋势；
    同一天多次查看只更新当日记录，不重复堆积。
    """

    __tablename__ = "group_rank_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "group_id", "luogu_uid", "snapshot_date",
            name="uq_group_rank_snapshot",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(
        ForeignKey("interest_groups.id"), index=True
    )
    luogu_uid: Mapped[int] = mapped_column(Integer, index=True)
    snapshot_date: Mapped[str] = mapped_column(String(10), index=True)  # YYYY-MM-DD
    solved_rank: Mapped[int] = mapped_column(Integer, default=0)
    month_rank: Mapped[int] = mapped_column(Integer, default=0)
    content_rank: Mapped[int] = mapped_column(Integer, default=0)
    contest_rank: Mapped[int] = mapped_column(Integer, default=0)
    member_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )


class AutoSyncConfig(Base):
    """管理员每日自动增量更新配置（按北京时间自然日在时间窗内随机执行）。

    每个管理员独立一份：可开关，可调整每日随机执行的时间窗；
    自动任务只做增量同步（按 record_id 增量提交、成员名册 upsert、本地成绩快照），
    不做全量历史回拉或公开赛榜单重算。
    """

    __tablename__ = "auto_sync_configs"

    id: Mapped[int] = mapped_column(primary_key=True)
    admin_id: Mapped[int] = mapped_column(
        ForeignKey("admins.id"), unique=True, index=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    window_start: Mapped[str] = mapped_column(String(5), default="01:00")
    window_end: Mapped[str] = mapped_column(String(5), default="01:10")
    run_date: Mapped[str] = mapped_column(String(10), default="")  # 北京时间 YYYY-MM-DD
    run_time: Mapped[str] = mapped_column(String(8), default="")  # 当日随机 HH:MM:SS
    last_run_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    last_status: Mapped[str] = mapped_column(String(20), default="")
    last_message: Mapped[str] = mapped_column(Text, default="")
    last_added: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )


class GroupActivity(Base):
    """兴趣组活动与签到。

    日期与时间均按北京时间记录：activity_date=YYYY-MM-DD，start_time=HH:MM。
    status: draft（未开启签到）/ open（签到中）/ closed（签到已结束）。
    """

    __tablename__ = "group_activities"

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(
        ForeignKey("interest_groups.id"), index=True
    )
    title: Mapped[str] = mapped_column(String(200), default="")
    activity_date: Mapped[str] = mapped_column(String(10), index=True)
    start_time: Mapped[str] = mapped_column(String(5), default="")
    duration_minutes: Mapped[int] = mapped_column(Integer, default=90)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    checkin_minutes: Mapped[int] = mapped_column(Integer, default=15)
    checkin_started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    checkin_deadline_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[Optional[int]] = mapped_column(
        ForeignKey("admins.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )


class ActivityCheckin(Base):
    """活动签到明细：按 (activity_id, luogu_uid) 唯一，按人而非按档案去重。

    status: pending（未签到待教师处理）/ present（已签到）/ personal_leave（事假）
            / sick_leave（病假）/ unexcused（未请假）。
    source: student / parent / teacher / system。
    """

    __tablename__ = "activity_checkins"
    __table_args__ = (
        UniqueConstraint(
            "activity_id", "luogu_uid", name="uq_activity_checkin_uid"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    activity_id: Mapped[int] = mapped_column(
        ForeignKey("group_activities.id"), index=True
    )
    luogu_uid: Mapped[int] = mapped_column(Integer, index=True)
    student_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("students.id"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    source: Mapped[str] = mapped_column(String(20), default="system")
    ip_address: Mapped[str] = mapped_column(String(64), default="")
    mac_address: Mapped[str] = mapped_column(String(32), default="")
    checkin_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )


# ============================================================
# 团队管理内容（v0.17.0）：以管理员账号为归属，团队通过关联表挂载
# 移除团队不会删除这些内容，可重新关联到其他团队。
# ============================================================


class LocalProblem(Base):
    """本系统拓展题库：模拟洛谷建题方式，题面与测试数据均存本系统。

    owner_admin_id 决定归属；通过 local_problem_teams 关联到多个团队的团队题库。
    luogu_pid 为推送到洛谷题库后回填的题号，为空表示尚未推送或推送失败。
    """

    __tablename__ = "local_problems"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_admin_id: Mapped[int] = mapped_column(
        ForeignKey("admins.id"), index=True
    )
    title: Mapped[str] = mapped_column(String(200), default="")
    difficulty: Mapped[int] = mapped_column(Integer, default=1)
    background: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str] = mapped_column(Text, default="")
    input_format: Mapped[str] = mapped_column(Text, default="")
    output_format: Mapped[str] = mapped_column(Text, default="")
    # JSON 字符串：[{"input": "...", "output": "..."}]
    examples: Mapped[str] = mapped_column(Text, default="[]")
    hint: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[str] = mapped_column(Text, default="[]")
    time_limit_ms: Mapped[int] = mapped_column(Integer, default=1000)
    memory_limit_mb: Mapped[int] = mapped_column(Integer, default=256)
    source_markdown: Mapped[str] = mapped_column(Text, default="")
    luogu_pid: Mapped[str] = mapped_column(String(30), default="")
    push_error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )


class LocalProblemTeam(Base):
    """自建题目与团队题库的多对多关联。"""

    __tablename__ = "local_problem_teams"
    __table_args__ = (
        UniqueConstraint(
            "problem_id", "team_id", name="uq_local_problem_team"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    problem_id: Mapped[int] = mapped_column(
        ForeignKey("local_problems.id"), index=True
    )
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)


class ProblemTestData(Base):
    """自建题目的本地测试数据（输入/输出文件对，存于 app/storage/testdata/）。"""

    __tablename__ = "problem_test_data"

    id: Mapped[int] = mapped_column(primary_key=True)
    problem_id: Mapped[int] = mapped_column(
        ForeignKey("local_problems.id"), index=True
    )
    case_index: Mapped[int] = mapped_column(Integer, default=1)
    input_path: Mapped[str] = mapped_column(String(300), default="")
    output_path: Mapped[str] = mapped_column(String(300), default="")
    input_name: Mapped[str] = mapped_column(String(200), default="")
    output_name: Mapped[str] = mapped_column(String(200), default="")
    time_limit_ms: Mapped[int] = mapped_column(Integer, default=1000)
    memory_limit_mb: Mapped[int] = mapped_column(Integer, default=256)
    subtask_id: Mapped[int] = mapped_column(Integer, default=0)
    score: Mapped[int] = mapped_column(Integer, default=10)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class TeachingCourse(Base):
    """课程资源：归属管理员，可选关联多个团队。"""

    __tablename__ = "teaching_courses"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_admin_id: Mapped[int] = mapped_column(
        ForeignKey("admins.id"), index=True
    )
    title: Mapped[str] = mapped_column(String(200), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    # JSON 字符串：[team_id, ...]
    team_ids: Mapped[str] = mapped_column(Text, default="[]")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )


class CourseResource(Base):
    """课程下的视频或文件资源。

    kind: video（外链 url 或上传文件）/ file（上传文件）。
    """

    __tablename__ = "course_resources"

    id: Mapped[int] = mapped_column(primary_key=True)
    course_id: Mapped[int] = mapped_column(
        ForeignKey("teaching_courses.id"), index=True
    )
    kind: Mapped[str] = mapped_column(String(20), default="file")
    title: Mapped[str] = mapped_column(String(200), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    url: Mapped[str] = mapped_column(String(1000), default="")
    file_path: Mapped[str] = mapped_column(String(300), default="")
    file_name: Mapped[str] = mapped_column(String(200), default="")
    file_size: Mapped[int] = mapped_column(Integer, default=0)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )


class StandaloneResource(Base):
    """独立文件资源：归属管理员，可选关联多个团队。"""

    __tablename__ = "standalone_resources"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_admin_id: Mapped[int] = mapped_column(
        ForeignKey("admins.id"), index=True
    )
    title: Mapped[str] = mapped_column(String(200), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    file_path: Mapped[str] = mapped_column(String(300), default="")
    file_name: Mapped[str] = mapped_column(String(200), default="")
    file_size: Mapped[int] = mapped_column(Integer, default=0)
    team_ids: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )


class LuoguBankTag(Base):
    """洛谷官方标签快照（来自 /_lfe/tags）。

    type: 1=区域 2=算法 3=来源 4=年份 5=特殊题目 6=其他；
    parent 为空表示一级标签。
    """

    __tablename__ = "luogu_bank_tags"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), default="")
    type: Mapped[int] = mapped_column(Integer, default=2, index=True)
    parent: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )


class LuoguBankProblem(Base):
    """洛谷公开题库题目本地缓存（当前同步「入门与面试」B 类题库）。

    难度 difficulty 为洛谷官方 ProblemDifficulty 0~8；
    标签通过 luogu_bank_problem_tags 关联，供分类检索与后续推荐使用。
    """

    __tablename__ = "luogu_bank_problems"

    id: Mapped[int] = mapped_column(primary_key=True)
    pid: Mapped[str] = mapped_column(String(30), unique=True, index=True)
    type: Mapped[str] = mapped_column(String(10), default="B", index=True)
    name: Mapped[str] = mapped_column(String(300), default="")
    difficulty: Mapped[int] = mapped_column(Integer, default=0, index=True)
    full_score: Mapped[int] = mapped_column(Integer, default=100)
    total_submit: Mapped[int] = mapped_column(Integer, default=0)
    total_accepted: Mapped[int] = mapped_column(Integer, default=0)
    flag: Mapped[int] = mapped_column(Integer, default=5)
    provider_name: Mapped[str] = mapped_column(String(100), default="")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )


class LuoguBankProblemTag(Base):
    """公开题库题目与洛谷官方标签的关联。"""

    __tablename__ = "luogu_bank_problem_tags"
    __table_args__ = (
        UniqueConstraint("problem_id", "tag_id", name="uq_bank_problem_tag"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    problem_id: Mapped[int] = mapped_column(
        ForeignKey("luogu_bank_problems.id"), index=True
    )
    tag_id: Mapped[int] = mapped_column(
        ForeignKey("luogu_bank_tags.id"), index=True
    )


class LuoguBankMeta(Base):
    """公开题库同步元信息（键值对）。"""

    __tablename__ = "luogu_bank_meta"

    key: Mapped[str] = mapped_column(String(50), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )
