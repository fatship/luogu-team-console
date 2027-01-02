"""年级 / 班级解析与一键升级规则。

年级与班级分离存储：
- grade: 标准年级（一年级~六年级 / 初一~初三 / 高一~高三 / 毕业 / 待确定）
- class_name: 纯班级（如 7班、三班 / 待确定）

一键升级链（完整）：
一年级→二年级→三年级→四年级→五年级→六年级→初一→初二→初三→高一→高二→高三→毕业
"""

from __future__ import annotations

import re

UNKNOWN = "待确定"
GRADUATED = "毕业"

# 学生端「确认班级」下拉菜单的标准值（student.html 的 #setupClass / #infoClass）
CANONICAL_CLASSES = frozenset(
    {f"{i}班" for i in range(1, 21)}
    | {"英才1班", "英才2班", "创新1班", "创新2班"}
)

# 完整升级链（顺序即升级方向）
GRADE_CHAIN = [
    "一年级", "二年级", "三年级", "四年级", "五年级", "六年级",
    "初一", "初二", "初三",
    "高一", "高二", "高三",
]

_CN_NUM = {
    "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6,
    "七": 7, "八": 8, "九": 9, "十": 10,
}


def _num_to_grade(ch: str) -> str:
    if ch in _CN_NUM:
        n = _CN_NUM[ch]
    elif ch.isdigit():
        n = int(ch)
    else:
        return UNKNOWN
    return GRADE_CHAIN[n - 1] if 1 <= n <= 6 else UNKNOWN


def _cn_to_int(text: str) -> int | None:
    """解析 1~20 的中文/阿拉伯数字写法；无法识别返回 None。"""
    t = (text or "").strip()
    if t.isdigit():
        return int(t)
    if t in _CN_NUM:
        return _CN_NUM[t]
    if t.startswith("十"):
        rest = t[1:]
        return 10 + (_CN_NUM[rest] if rest in _CN_NUM else 0) if (not rest or rest in _CN_NUM) else None
    if "十" in t:
        a, b = t.split("十", 1)
        if a in _CN_NUM and (not b or b in _CN_NUM):
            return _CN_NUM[a] * 10 + (_CN_NUM[b] if b else 0)
    return None


def canonical_class(text: str) -> str:
    """归一化到学生确认班级下拉菜单的标准写法；无法识别则原样返回，不擅自丢弃。"""
    t = re.sub(r"\s+", "", (text or "")).strip()
    if not t or t == UNKNOWN:
        return UNKNOWN
    if t in CANONICAL_CLASSES:
        return t
    m = re.fullmatch(r"(英才|创新)([0-9一二三四五六七八九十]+)班", t)
    if m:
        n = _cn_to_int(m.group(2))
        if n in (1, 2):
            return f"{m.group(1)}{n}班"
        return t
    m = re.fullmatch(r"([0-9一二三四五六七八九十]+)班", t)
    if m:
        n = _cn_to_int(m.group(1))
        if n is not None and 1 <= n <= 20:
            return f"{n}班"
    return t


def normalize_grade(text: str) -> str:
    """把任意年级写法归一到标准年级；无法识别返回"待确定"。"""
    t = (text or "").strip()
    if not t or t == UNKNOWN:
        return UNKNOWN
    if t == GRADUATED:
        return GRADUATED
    if t in GRADE_CHAIN:
        return t

    # 高中 高一/高二/高三
    m = re.search(r"高([一二三])", t)
    if m:
        return "高" + m.group(1)
    # 初中 初一/初二/初三
    m = re.search(r"初([一二三])", t)
    if m:
        return "初" + m.group(1)
    # 七/八/九年级 -> 初一/初二/初三
    m = re.search(r"([七八九])年级", t)
    if m:
        return {"七": "初一", "八": "初二", "九": "初三"}[m.group(1)]
    # 一~六年级 / 1~6年级
    m = re.search(r"([一二三四五六1-6])年级", t)
    if m:
        return _num_to_grade(m.group(1))
    return UNKNOWN


def split_grade_class(text: str) -> tuple[str, str]:
    """把"五年级7班 / 高一13班 / 五2班 / 8班"等拆成 (标准年级, 纯班级)。"""
    raw = (text or "").strip()
    if not raw or raw == UNKNOWN:
        return (UNKNOWN, UNKNOWN)

    grade: str | None = None
    rest = raw

    # 1) 高中
    m = re.search(r"高([一二三])", rest)
    if m:
        grade = "高" + m.group(1)
        rest = rest[: m.start()] + rest[m.end() :]
    # 2) 初中
    if not grade:
        m = re.search(r"初([一二三])", rest)
        if m:
            grade = "初" + m.group(1)
            rest = rest[: m.start()] + rest[m.end() :]
    # 3) 七/八/九年级
    if not grade:
        m = re.search(r"([七八九])年级", rest)
        if m:
            grade = {"七": "初一", "八": "初二", "九": "初三"}[m.group(1)]
            rest = rest[: m.start()] + rest[m.end() :]
    # 4) 一~六年级 / 1~6年级
    if not grade:
        m = re.search(r"([一二三四五六1-6])年级", rest)
        if m:
            grade = _num_to_grade(m.group(1))
            rest = rest[: m.start()] + rest[m.end() :]
    # 5) 七/八/九年级不带"年级"二字的写法：八(1) / 七2 / 九3班
    if not grade:
        m = re.search(r"([七八九])\s*[（(]?\s*([0-9一二三四五六七八九十]+)\s*[)）]?\s*班?", rest)
        if m:
            grade = {"七": "初一", "八": "初二", "九": "初三"}[m.group(1)]
            rest = m.group(2) + "班" + rest[m.end() :]
    # 6) 小学简写：五2班 / 五一班 / 六8班 / 五3（单字年级直接跟班级，可无"班"字）
    if not grade:
        m = re.match(r"^\s*([一二三四五六])\s*([0-9一二三四五六]+)\s*班?", rest)
        if m:
            grade = _num_to_grade(m.group(1))
            rest = m.group(2) + "班" + rest[m.end() :]

    # 班级：数字 / 中文数字 + 班；教练省略"班"字时补齐
    cm = re.search(r"([0-9一二三四五六七八九十]+)\s*班", rest)
    if cm:
        cls = cm.group(1) + "班"
    else:
        cleaned = re.sub(r"[\s()（）]+", "", rest)
        cls = (cleaned + "班") if re.fullmatch(r"[0-9一二三四五六七八九十]+", cleaned) else (cleaned or UNKNOWN)

    return (grade or UNKNOWN, canonical_class(cls))


def upgrade_grade(grade: str) -> str | None:
    """升一级：返回新年级；高三升为"毕业"；"待确定/毕业"返回 None（不升级）。"""
    g = normalize_grade(grade)
    if g not in GRADE_CHAIN:
        return None
    idx = GRADE_CHAIN.index(g)
    if idx == len(GRADE_CHAIN) - 1:
        return GRADUATED
    return GRADE_CHAIN[idx + 1]


def is_graduated(grade: str) -> bool:
    return normalize_grade(grade) == GRADUATED
