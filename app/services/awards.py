"""CCF 竞赛活动与奖项评级标准（v0.9.0）。

评级依据 CCF 官方活动体系（noi.cn/gynoi/jj/）与各竞赛奖项设置
（noi.cn/hjmd/mdgs/ 相关新闻）。资格类（省选省队、国家集训队、IOI 国家队）
不纳入奖项体系，只统计真正设奖牌或等级证书的竞赛。

等级体系：钻石 > 金牌 > 银牌 > 铜牌 > 铁牌，每档 1~3 星，共 15 级。
"""

from __future__ import annotations

# 奖牌等级，顺序即高低（索引越小越高级）
LEVELS = ("diamond", "gold", "silver", "bronze", "iron")

LEVEL_LABEL = {
    "diamond": "钻石",
    "gold": "金牌",
    "silver": "银牌",
    "bronze": "铜牌",
    "iron": "铁牌",
    "active": "活跃",  # 洛谷公开赛 >1500 名且非 0 分：活跃度表现（非奖牌）
}

LEVEL_EMOJI = {
    "diamond": "💎",
    "gold": "🥇",
    "silver": "🥈",
    "bronze": "🥉",
    "iron": "⚙️",
    "active": "📈",
}

STAR_LABEL = {1: "★", 2: "★★", 3: "★★★"}

OTHER_KEY = "other"

# CSP-J / CSP-S 只认可第二轮（上机认证）成绩，第一轮不作为收集参考
CSP_ROUND_ACTIVITIES = ("csp_j", "csp_s")
FIRST_ROUND_KEYWORDS = ("第一轮", "第1轮", "初赛", "笔试", "入围", "成绩单", "入门级第一轮", "提高级第一轮")
SECOND_ROUND_KEYWORDS = ("第二轮", "第2轮", "复赛", "上机认证")


def is_csp_round_activity(activity: str) -> bool:
    return activity in CSP_ROUND_ACTIVITIES


def first_round_hints(activity: str, *texts: str | None) -> list[str]:
    """从学生说明 / 证书原文件名中找第一轮线索，供教师审批时重点核对。"""
    if not is_csp_round_activity(activity):
        return []
    blob = " ".join(t or "" for t in texts)
    return [k for k in FIRST_ROUND_KEYWORDS if k in blob]


def second_round_hints(activity: str, *texts: str | None) -> list[str]:
    if not is_csp_round_activity(activity):
        return []
    blob = " ".join(t or "" for t in texts)
    return [k for k in SECOND_ROUND_KEYWORDS if k in blob]


def level_rank(level: str, stars: int) -> int:
    """把等级+星级折算为 1~15 的排序分，越大越强。"""
    try:
        idx = LEVELS.index(level)
    except ValueError:
        return 0
    return (len(LEVELS) - idx) * 3 + max(1, min(3, int(stars or 1)))


def rating_label(level: str, stars: int) -> str:
    if not level:
        return "待管理员定级"
    return f"{LEVEL_LABEL.get(level, level)}{STAR_LABEL.get(int(stars or 1), '')}"


# 竞赛活动定义：key / 名称 / 奖项列表（key, 名称, 等级, 星级）
# 官方活动一律下拉选择；奖项由活动唯一确定并自动赋予等级与星级。
COMPETITIONS: list[dict] = [
    {
        "key": "csp_j",
        "label": "CSP-J（入门组）",
        "note": "CCF 非专业级软件能力认证入门组，按成绩评一级/二级/三级能力等级；本系统只认可第二轮（上机认证）成绩，第一轮成绩不作为收集参考",
        "awards": [
            {"key": "level1", "label": "一级", "level": "silver", "stars": 2},
            {"key": "level2", "label": "二级", "level": "bronze", "stars": 2},
            {"key": "level3", "label": "三级", "level": "iron", "stars": 2},
        ],
    },
    {
        "key": "csp_s",
        "label": "CSP-S（提高组）",
        "note": "CCF 非专业级软件能力认证提高组，按成绩评一级/二级/三级能力等级；本系统只认可第二轮（上机认证）成绩，第一轮成绩不作为收集参考",
        "awards": [
            {"key": "level1", "label": "一级", "level": "gold", "stars": 2},
            {"key": "level2", "label": "二级", "level": "silver", "stars": 2},
            {"key": "level3", "label": "三级", "level": "bronze", "stars": 1},
        ],
    },
    {
        "key": "gesp",
        "label": "GESP（CCF 编程能力等级认证）",
        "note": "CCF 编程能力等级认证，一级最低、八级最高；八级等值 CSP-S 二级（银牌★★），七级介于 CSP-S 三级与二级之间（银牌★），六级接近 CSP-J 一级（铜牌★★★），其余级别依次递减",
        "awards": [
            {"key": "level1", "label": "一级", "level": "iron", "stars": 1},
            {"key": "level2", "label": "二级", "level": "iron", "stars": 2},
            {"key": "level3", "label": "三级", "level": "iron", "stars": 3},
            {"key": "level4", "label": "四级", "level": "bronze", "stars": 1},
            {"key": "level5", "label": "五级", "level": "bronze", "stars": 2},
            {"key": "level6", "label": "六级", "level": "bronze", "stars": 3},
            {"key": "level7", "label": "七级", "level": "silver", "stars": 1},
            {"key": "level8", "label": "八级", "level": "silver", "stars": 2},
        ],
    },
    {
        "key": "noip",
        "label": "NOIP（全国青少年信息学奥林匹克联赛）",
        "note": "全国性联赛，设一等奖/二等奖/三等奖",
        "awards": [
            {"key": "first", "label": "一等奖", "level": "gold", "stars": 3},
            {"key": "second", "label": "二等奖", "level": "silver", "stars": 2},
            {"key": "third", "label": "三等奖", "level": "bronze", "stars": 2},
        ],
    },
    {
        "key": "noi",
        "label": "NOI（全国青少年信息学奥林匹克竞赛）",
        "note": "全国最高水平竞赛，设金牌/银牌/铜牌",
        "awards": [
            {"key": "gold", "label": "金牌", "level": "diamond", "stars": 3},
            {"key": "silver", "label": "银牌", "level": "diamond", "stars": 2},
            {"key": "bronze", "label": "铜牌", "level": "diamond", "stars": 1},
        ],
    },
    {
        "key": "noi_camp",
        "label": "NOI 夏令营（同题同场成绩证明）",
        "note": "与 NOI 同期同题，按金银铜分数线发成绩证明（无奖牌）",
        "awards": [
            {"key": "gold_line", "label": "金牌线成绩证明", "level": "gold", "stars": 3},
            {"key": "silver_line", "label": "银牌线成绩证明", "level": "gold", "stars": 2},
            {"key": "bronze_line", "label": "铜牌线成绩证明", "level": "gold", "stars": 1},
        ],
    },
    {
        "key": "noi_team",
        "label": "NOI 团体对抗赛",
        "note": "以省为单位组队的团体对抗赛，设一等奖/二等奖/三等奖",
        "awards": [
            {"key": "first", "label": "一等奖", "level": "silver", "stars": 3},
            {"key": "second", "label": "二等奖", "level": "silver", "stars": 2},
            {"key": "third", "label": "三等奖", "level": "bronze", "stars": 2},
        ],
    },
    {
        "key": "girls",
        "label": "NOI 女生竞赛",
        "note": "使用 NOIP 试卷，按参赛女选手总数 10%/20%/30% 评一/二/三等奖",
        "awards": [
            {"key": "first", "label": "一等奖", "level": "silver", "stars": 2},
            {"key": "second", "label": "二等奖", "level": "bronze", "stars": 2},
            {"key": "third", "label": "三等奖", "level": "iron", "stars": 2},
        ],
    },
    {
        "key": "apio",
        "label": "APIO（亚洲与太平洋地区信息学奥林匹克）",
        "note": "亚洲太平洋地区区域性国际赛事，中国赛区由 CCF 组织，设金银铜牌",
        "awards": [
            {"key": "gold", "label": "金牌", "level": "gold", "stars": 3},
            {"key": "silver", "label": "银牌", "level": "gold", "stars": 2},
            {"key": "bronze", "label": "铜牌", "level": "gold", "stars": 1},
        ],
    },
    {
        "key": "ioi",
        "label": "IOI（国际信息学奥林匹克）",
        "note": "国际最高级别赛事，设金银铜牌；国家队选拔资格不纳入评级",
        "awards": [
            {"key": "gold", "label": "金牌", "level": "diamond", "stars": 3},
            {"key": "silver", "label": "银牌", "level": "diamond", "stars": 2},
            {"key": "bronze", "label": "铜牌", "level": "diamond", "stars": 1},
        ],
    },
    {
        "key": OTHER_KEY,
        "label": "其他竞赛",
        "note": "非 CCF 官方竞赛，需填写竞赛名称和奖项名称，等级由管理员审批时确定",
        "awards": [],
    },
]

COMPETITION_MAP = {c["key"]: c for c in COMPETITIONS}


# 其他竞赛的通用奖项下拉选项（等级由管理员定）
OTHER_AWARD_OPTIONS = [
    "一等奖", "二等奖", "三等奖",
    "金牌", "银牌", "铜牌",
    "特等奖", "优秀奖", "参与奖",
    "其他",
]


def lookup_rating(activity: str, award_key: str) -> tuple[str, int]:
    """按活动+奖项查自动评级；找不到时返回空等级（其他竞赛需管理员定级）。"""
    comp = COMPETITION_MAP.get(activity)
    if not comp or activity == OTHER_KEY:
        return "", 0
    for award in comp["awards"]:
        if award["key"] == award_key:
            return award["level"], award["stars"]
    return "", 0


def activity_label(activity: str) -> str:
    comp = COMPETITION_MAP.get(activity)
    return comp["label"] if comp else activity


def award_label(activity: str, award_key: str) -> str:
    comp = COMPETITION_MAP.get(activity)
    if not comp:
        return award_key
    for award in comp["awards"]:
        if award["key"] == award_key:
            return award["label"]
    return award_key


# ---------- 证书分类展示（v0.19.0） ----------
# 管理端证书墙与学生端荣誉证书画廊共用同一套分类口径。
CATEGORY_ACTIVITY = "activity"
CATEGORY_LEVEL = "level"
CATEGORY_CLASS = "class"
CATEGORY_KEYS = (CATEGORY_ACTIVITY, CATEGORY_LEVEL, CATEGORY_CLASS)
CATEGORY_LABELS = {
    CATEGORY_ACTIVITY: "竞赛活动",
    CATEGORY_LEVEL: "奖牌等级",
    CATEGORY_CLASS: "班级",
}
ACTIVITY_ORDER = {c["key"]: i for i, c in enumerate(COMPETITIONS)}


def certificate_category(
    *,
    activity: str = "",
    level: str = "",
    class_name: str = "",
    group_by: str = CATEGORY_ACTIVITY,
) -> tuple[str, str]:
    """返回证书所属分类的 (key, 展示名)。

    按竞赛活动时以官方活动体系为准，「其他竞赛」统一归为一类（学生自填的
    竞赛名放在卡片副标题里，不再拆成零散分组）；按奖牌等级 / 班级时直接取值。
    """
    if group_by == CATEGORY_LEVEL:
        return level or "unknown", LEVEL_LABEL.get(level, "未定级")
    if group_by == CATEGORY_CLASS:
        name = (class_name or "").strip() or "待确定"
        return name, name
    comp = COMPETITION_MAP.get(activity or "")
    if comp:
        return comp["key"], comp["label"]
    return OTHER_KEY, COMPETITION_MAP[OTHER_KEY]["label"]


def category_sort_key(key: str, group_by: str) -> tuple[int, str]:
    if group_by == CATEGORY_ACTIVITY:
        return (ACTIVITY_ORDER.get(key, 999), key)
    if group_by == CATEGORY_LEVEL:
        try:
            return (LEVELS.index(key), key)
        except ValueError:
            return (999, key)
    # 班级：数字班在前，其余按名称
    import re

    m = re.match(r"^(\d+)", key)
    return (int(m.group(1)) if m else 9999, key)
