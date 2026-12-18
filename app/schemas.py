"""API 输入/输出模型（Pydantic v2）。"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict


class TeamOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    luogu_team_id: int
    name: str
    description: str


class MemberOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    luogu_uid: int
    luogu_name: str
    team_nickname: str
    role: str
    last_submit_at: Optional[datetime] = None
    last_sync_at: Optional[datetime] = None


class StudentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    member_id: int
    luogu_uid: int
    luogu_name: str
    remark: str
    name: str
    grade: str = "待确定"
    class_name: str
    notes: str
    manual_edited: bool
    # 关联的学生活跃度（由 API 补充，见 routes.list_students）
    last_submit_at: Optional[datetime] = None
    # 最近一次「洛谷官方题库提交」时间（排除 U/T 私有题库与比赛提交）
    last_active_at: Optional[datetime] = None
    active_days: Optional[int] = None  # 距最近一次题库提交的天数
    practice_status: str = ""  # active / improve / passive / none
    practice_label: str = ""  # 积极 / 待提升 / 消极练习 / 无自主练习
    solved_count: int = 0
    solved_30d: int = 0  # 近30天完成题目数（去重、AC/满分）
    solved_180d: int = 0  # 近180天完成题目数
    solved_month: int = 0  # 本月（北京时间自然月）完成题目数
    left_team: bool = False
    graduated: bool = False


class ProblemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    pid: str
    title: str
    difficulty: Optional[int] = None
    tags: Optional[str] = None


class AssignmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    luogu_training_id: Optional[int] = None
    title: str
    description: str
    kind: str
    due_at: Optional[datetime] = None
    status: str


class ContestOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    luogu_contest_id: int
    name: str
    rule_type: Optional[int] = None
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    status: str


class SubmissionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    pid: str
    score: int
    status_text: str
    language: str
    submit_time: datetime
    is_contest: bool


class AlertOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    member_id: int
    message: str
    severity: str
    resolved: bool
    created_at: datetime


# ===== 创建类请求体 =====


class CreateAssignmentIn(BaseModel):
    title: str
    description: str = ""
    kind: str = "training"  # training(题单/作业) 或 contest(比赛)
    due_at: Optional[datetime] = None
    pids: list[str] = []  # 作业包含的题目 pid 列表


class CreateContestIn(BaseModel):
    name: str
    rule_type: int = 4  # 1=ACM, 4=IOI 等，见洛谷文档
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    pids: list[str] = []
    scores: dict[str, int] = {}  # pid -> 分值


class CreateProblemIn(BaseModel):
    title: str
    difficulty: int = 1
    description: str = ""
    input_format: str = ""
    output_format: str = ""
    example_input: str = ""
    example_output: str = ""


class AddProblemsIn(BaseModel):
    pids: list[str]


class SearchProblemIn(BaseModel):
    keyword: str = ""
    page: int = 1


class CreateRuleIn(BaseModel):
    name: str
    kind: str  # no_submit_days / score_below / unsolved_assignments
    threshold: int = 0


class UpdateStudentIn(BaseModel):
    name: Optional[str] = None
    grade: Optional[str] = None
    class_name: Optional[str] = None
    notes: Optional[str] = None


class MessageOut(BaseModel):
    ok: bool
    message: str
    data: Optional[dict] = None


# ===== 团队管理 =====


class TeamOutWithCount(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    luogu_team_id: int
    name: str
    description: str
    member_count: int = 0
    student_count: int = 0
    active_count: int = 0  # 近14天有提交的人数
    left_count: int = 0  # 退队名单人数（不计入上述统计）
    graduated_count: int = 0  # 毕业学生数（不计入上述统计）


class CreateTeamIn(BaseModel):
    luogu_team_id: int
    name: Optional[str] = None
    description: str = ""


# ===== 兴趣组（虚拟班级） =====


class InterestGroupOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str
    color: str
    member_count: int = 0
    team_count: int = 0
    created_at: Optional[datetime] = None


class GroupMemberOut(BaseModel):
    """兴趣组选人条目：同一个洛谷账号（uid）只算一个人。

    一个 uid 可能在多个团队各有一条学生档案，这里用代表档案展示，
    其余档案与团队通过 student_ids / team_ids / team_names 附带。
    """

    student_id: int
    luogu_uid: int
    luogu_name: str
    name: str
    grade: str = "待确定"
    class_name: str
    team_id: int
    luogu_team_id: int
    team_name: str
    student_ids: list[int] = []
    team_ids: list[int] = []
    team_names: list[str] = []
    solved_count: int = 0
    last_submit_at: Optional[datetime] = None
    idle_days: Optional[int] = None
    active: bool = True
    left_team: bool = False
    graduated: bool = False


class RetireIn(BaseModel):
    """加入/移出退队名单的请求体。student_ids 为学生档案 id 列表，left_team 为目标状态。"""
    student_ids: list[int]
    left_team: bool = True


class CreateGroupIn(BaseModel):
    name: str
    description: str = ""
    color: str = "#3b82f6"
    student_ids: list[int] = []


class UpdateGroupIn(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    color: Optional[str] = None
    student_ids: Optional[list[int]] = None


class ContestSyncIn(BaseModel):
    """同步指定团队的比赛列表与排行榜。contest_ids 为空则同步该团队全部比赛。"""
    contest_ids: list[int] = []


# ===== 年级升级 =====


class UpgradeIn(BaseModel):
    """一键升年级请求。student_ids 为空表示当前团队全部可升级学生。"""

    student_ids: list[int] | None = None
    confirm: bool = False
    force: bool = False  # 同一升级季内重复执行时需显式开启（防止误点连升两级）
