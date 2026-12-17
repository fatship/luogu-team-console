"""学生档案服务：把洛谷团队备注解析为姓名 + 班级，并维护 students 表。

备注解析是"尽力而为"：教练填写格式千变万化，这里覆盖常见写法，解析不出的
字段留待教练在工作台手动修正；一旦手动修正过（manual_edited=True），后续
同步只更新账号昵称与原始备注，不再覆盖姓名与班级。
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..luogu.client import LuoguClient
from ..models import Member, Student, Team
from .grade import UNKNOWN as UNKNOWN_GRADE, split_grade_class

UNKNOWN_CLASS = Student.UNKNOWN_CLASS  # "待确定"

# 年级/班级的中文与阿拉伯数字写法
# 注意：先匹配「初一年级/高一年级」这类带"年级"的完整写法，避免只匹配到
# 「一年级」而把前面的「初/高」残留到姓名里（如"张三初一年级20班"）。
_GRADE = r"(?:高[一二三](?:年级)?|初[一二三](?:年级)?|[一二三四五六七八九]年级|\d{1,2}年级|[Kk]\d|[一二三四五六七八九](?=\s*[（(]?\s*\d))"
_CLASS_NUM = r"[\d一二三四五六七八九十]{1,3}"

# 常见模式：高三(1)班 / 高三1班 / 七年级二班 / 高二年二班 / 1班 / A班
_CLASS_PATTERNS = [
    re.compile(rf"({_GRADE}\s*[（(]?\s*{_CLASS_NUM}\s*[)）]?\s*班)"),
    # 教练常省略"班"字：李四高一11 / 王五八(1) / 张三五3
    re.compile(rf"({_GRADE}\s*[（(]?\s*{_CLASS_NUM}\s*[)）]?\s*班?)"),
    re.compile(rf"({_CLASS_NUM}\s*班\s*{_GRADE})"),  # 1班高三（少见）
    re.compile(rf"({_CLASS_NUM}\s*班)"),
]

# 显式标注：班级:高三1班 / 班级=1班 / 班级 高三二班
_EXPLICIT_CLASS = re.compile(rf"班级\s*[:：=]?\s*({_GRADE}\s*[（(]?\s*{_CLASS_NUM}\s*[)）]?\s*班|{_CLASS_NUM}\s*班|[^\s,，;；]{{1,8}})")

# 姓名前缀标注：姓名:张三 / 姓名=张三
_EXPLICIT_NAME = re.compile(
    r"姓\s*名\s*[:：=]?\s*((?!班级)[^\s,，;；:：]{1,16})"
)


def normalize_class(text: str) -> str:
    """规范化班级文本（压缩空格）。"""
    return re.sub(r"\s+", "", text).strip()


def parse_remark(remark: str, fallback_name: str = "") -> tuple[str, str, str]:
    """从团队备注中解析 (姓名, 年级, 班级)。

    支持的写法示例：
      - "高三(1)班 张三"      -> ("张三", "高三", "1班")
      - "张三 六年级4班"       -> ("张三", "六年级", "4班")
      - "班级:高二3班 姓名:李四" -> ("李四", "高二", "3班")
      - "初一(2)班王五"        -> ("王五", "初一", "2班")
      - "张伟"                -> ("张伟", "待确定", "待确定")
      - ""                    -> (fallback_name, "待确定", "待确定")
    解析不到年级 / 班级时对应字段为 "待确定"；解析不到姓名时用 fallback_name（洛谷昵称）。
    """
    raw = (remark or "").strip()
    if not raw:
        return (fallback_name or "", UNKNOWN_GRADE, UNKNOWN_CLASS)

    # 1) 显式标注优先
    name = ""
    m_name = _EXPLICIT_NAME.search(raw)
    if m_name:
        name = m_name.group(1).strip()
        # 显式姓名后面可能跟着班级，去掉纯空白多余
        name = re.sub(r"\s+", " ", name).strip()

    class_name = ""
    m_class = _EXPLICIT_CLASS.search(raw)
    if m_class:
        class_name = normalize_class(m_class.group(1))
        # 若显式标注后面抓到的不是班级（兜底分支），校验一下
        if "班" not in class_name and not re.search(_GRADE, class_name):
            class_name = ""

    # 2) 常规模式识别班级
    if not class_name:
        for pattern in _CLASS_PATTERNS:
            m = pattern.search(raw)
            if m:
                class_name = normalize_class(m.group(1))
                break

    # 3) 姓名：优先显式；否则去掉班级片段后取剩余文本
    if not name:
        rest = raw
        # 先把匹配到的班级片段从文本里去掉
        for pattern in _CLASS_PATTERNS + [_EXPLICIT_CLASS]:
            rest = pattern.sub(" ", rest)
        if m_name:
            rest = _EXPLICIT_NAME.sub(" ", rest)
        # 清理分隔符，取第一段有意义文本
        rest = re.sub(r"[\s,，;；、|/（）()\[\]【】]+", " ", rest).strip()  # 保留 ·（人名间隔号）
        # 若剩余里有像"姓名"这种残留 label，去掉
        rest = re.sub(r"^(姓名|班级)\s*[:：=]?\s*", "", rest).strip()
        name = rest.split(" ")[0] if rest else ""

    if not name:
        name = fallback_name or ""

    # 4) 清理"中文姓名 + 学号/代号/标记"的混合写法：
    #    例如 "周八G202802" -> "周八"、"吴九_小号" -> "吴九"
    #    仅当剥离部分确实像学号/标记（含数字，或以 _ 开头，或方括号备注）时才处理，
    #    避免误伤 "Smith·John" 这类含间隔号的外文姓名。
    m_id = re.search(r"[\[\]【】]", name)
    m_code = re.search(r"[A-Za-z_]?\d[A-Za-z0-9_]*", name)
    m_suffix = re.search(r"_(小号|大号|备用|马甲)", name)
    cut = min([p.start() for p in (m_id, m_code, m_suffix) if p], default=-1)
    if cut > 0:
        cleaned = name[:cut].strip()
        if cleaned and re.search(r"[\u4e00-\u9fa5]", cleaned):
            name = cleaned

    name = name.strip()
    # 保险：若年级被部分剥离，姓名尾部可能残留单字「初/高」
    # （如旧规则把"张三初一年级20班"切成"张三初"）。
    # 仅当备注里确实出现"初一/高一…"且去掉尾字后仍像中文姓名时才处理，
    # 避免误伤「欧阳高」这类真实姓名。
    if re.search(r"(?:初|高)[一二三]", raw):
        m_tail = re.search(r"(初|高)$", name)
        if m_tail and len(name) - 1 >= 2 and re.search(r"[\u4e00-\u9fa5]", name[:-1]):
            pos = raw.find(name)
            after = raw[pos + len(name):] if pos >= 0 else ""
            # 仅当姓名尾部紧跟着"一年级/二年级/高一年级…"这类年级词时才剥离
            if re.match(r"[一二三]?\s*年级", after):
                name = name[:-1].strip()
    if not name:
        name = fallback_name or ""

    if not class_name:
        class_name = UNKNOWN_CLASS

    grade, pure_class = split_grade_class(class_name)
    return (name.strip(), grade, pure_class)


async def sync_students(client: LuoguClient, session: AsyncSession, team: Team) -> dict:
    """基于团队成员备注，创建/更新学生档案。

    返回 {"created": n, "updated": m, "total": t}。
    """
    members = await client.get_team_members(team.luogu_team_id)
    created = 0
    updated = 0
    remark_updated = 0
    name_updated = 0

    for m in members:
        user = m.get("user") or m
        uid = user.get("uid")
        if uid is None:
            continue
        luogu_name = user.get("name") or m.get("name") or str(uid)
        remark = client.member_remark(m)

        member = await session.scalar(
            select(Member).where(Member.team_id == team.id, Member.luogu_uid == uid)
        )
        if member is None:
            member = Member(
                team_id=team.id,
                luogu_uid=uid,
                luogu_name=luogu_name,
                team_nickname=remark,
                role=str(m.get("permission") or m.get("role") or "member"),
            )
            session.add(member)
            await session.flush()

        # 同步账号昵称与原始备注（这些始终以洛谷为准）
        member.luogu_name = luogu_name
        member.team_nickname = remark
        member.last_sync_at = datetime.now(timezone.utc)

        student = await session.scalar(
            select(Student).where(Student.member_id == member.id)
        )
        if student is None:
            name, grade, class_name = parse_remark(remark, luogu_name)
            student = Student(
                team_id=team.id,
                member_id=member.id,
                luogu_uid=uid,
                luogu_name=luogu_name,
                remark=remark,
                name=name,
                grade=grade,
                class_name=class_name,
            )
            session.add(student)
            created += 1
            name_updated += 1
        else:
            old_name = student.name
            old_remark = student.remark
            student.luogu_name = luogu_name
            student.remark = remark
            if old_remark != remark:
                remark_updated += 1
            # 手动改过的姓名/年级/班级不覆盖（含一键升级结果）
            if not student.manual_edited:
                name, grade, class_name = parse_remark(remark, luogu_name)
                # 智能姓名：备注里没解析出真实姓名（只剩昵称）时，
                # 若档案已有真实姓名则保留，避免把「张三」覆写成昵称。
                if name and name != luogu_name:
                    student.name = name
                elif not student.name or student.name == student.luogu_name:
                    student.name = name or luogu_name
                # 年级/班级：只补全仍为「待确定」的字段；学生/教练已确认过的
                # 年级与班级一律保留，不被洛谷备注重新提取覆盖。
                if (
                    student.grade == Student.UNKNOWN_GRADE
                    and grade != Student.UNKNOWN_GRADE
                ):
                    student.grade = grade
                if (
                    student.class_name == UNKNOWN_CLASS
                    and class_name != UNKNOWN_CLASS
                ):
                    student.class_name = class_name
            if student.name != old_name:
                name_updated += 1
            updated += 1

    await session.commit()
    return {
        "created": created,
        "updated": updated,
        "total": created + updated,
        "remarks": remark_updated,
        "names": name_updated,
    }
