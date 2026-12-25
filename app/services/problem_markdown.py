"""洛谷风格题面 Markdown 解析：直接粘贴整题 Markdown 生成结构化题目。

支持常见洛谷题面结构：
    # P1000 题目标题
    ## 题目背景
    ...
    ## 题目描述
    ...
    ## 输入格式
    ...
    ## 输出格式
    ...
    ## 样例 #1
    ### 样例输入 #1
    ```text
    1 2
    ```
    ### 样例输出 #1
    ```text
    3
    ```
    ## 提示
    ...

同时兼容「输入 #1 / 输出 #1」「**输入 #1**」以及无子标题时的连续代码块成对解析。
"""

from __future__ import annotations

import re
from typing import Any

_SECTION_MAP = {
    "题目背景": "background",
    "背景": "background",
    "题目描述": "description",
    "描述": "description",
    "输入格式": "input_format",
    "输出格式": "output_format",
    "提示": "hint",
    "说明": "hint",
    "数据范围": "hint",
}

_DIFFICULTY_WORDS = {
    "入门": 1,
    "普及-": 2,
    "普及": 3,
    "普及+/提高-": 4,
    "提高": 4,
    "提高+/省选-": 5,
    "省选": 5,
    "NOI": 5,
}

_FENCE = re.compile(r"```[^\n]*\n(.*?)```", re.S)
_H2 = re.compile(r"^##\s+(.+?)\s*$", re.M)
_H1 = re.compile(r"^#\s+(.+?)\s*$", re.M)
_LABEL = re.compile(r"^(?:###|\*\*|__)?\s*(样例)?(输入|输出)\s*(?:#?\s*(\d+))?\s*(?:\*\*|__)?\s*$", re.M)


def _clean(text: str) -> str:
    return (text or "").strip()


def _split_sections(md: str) -> dict[str, str]:
    """按 ## 标题切分题面，返回 {小节名: 内容}。"""
    matches = list(_H2.finditer(md))
    sections: dict[str, str] = {}
    if not matches:
        return sections
    head = md[: matches[0].start()].strip()
    if head:
        sections["_head"] = head
    for i, m in enumerate(matches):
        name = _clean(m.group(1))
        end = matches[i + 1].start() if i + 1 < len(matches) else len(md)
        sections[name] = md[m.end() : end].strip()
    return sections


def _parse_examples(sample_text: str) -> list[dict[str, str]]:
    """从样例小节中提取 [{input, output}]。"""
    results: list[dict[str, str]] = []
    if not sample_text:
        return results

    # 方式一：按「输入 #n / 输出 #n」标签定位后取紧随其后的代码块
    labels = list(_LABEL.finditer(sample_text))
    if labels:
        ins: dict[int, str] = {}
        outs: dict[int, str] = {}
        for i, m in enumerate(labels):
            side = "input" if m.group(2) == "输入" else "output"
            idx = int(m.group(3) or 1)
            tail = sample_text[m.end() : (labels[i + 1].start() if i + 1 < len(labels) else len(sample_text))]
            fence = _FENCE.search(tail)
            if fence:
                val = fence.group(1).strip("\n")
                (ins if side == "input" else outs)[idx] = val
        for idx in sorted(set(ins) | set(outs)):
            if ins.get(idx) or outs.get(idx):
                results.append({"input": ins.get(idx, ""), "output": outs.get(idx, "")})
        if results:
            return results

    # 方式二：无标签时，按代码块顺序两两配对
    blocks = [b.group(1).strip("\n") for b in _FENCE.finditer(sample_text)]
    for i in range(0, len(blocks) - 1, 2):
        results.append({"input": blocks[i], "output": blocks[i + 1]})
    if len(blocks) % 2 == 1:
        results.append({"input": blocks[-1], "output": ""})
    return results


def _parse_difficulty(md: str) -> int:
    m = re.search(r"难度\s*[:：]\s*([^\n，,。]+)", md)
    if not m:
        return 1
    raw = m.group(1).strip()
    if raw.isdigit():
        return max(1, min(5, int(raw)))
    for word, val in _DIFFICULTY_WORDS.items():
        if word in raw:
            return val
    return 1


def _parse_tags(md: str) -> list[str]:
    m = re.search(r"标签\s*[:：]\s*([^\n]+)", md)
    if not m:
        return []
    return [t.strip() for t in re.split(r"[,，、\s]+", m.group(1).strip()) if t.strip()]


def parse_problem_markdown(markdown: str, title_override: str = "") -> dict[str, Any]:
    """解析整题 Markdown，返回可直接入库的题目字段。"""
    md = (markdown or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not md:
        raise ValueError("请粘贴完整的题目 Markdown 代码")

    sections = _split_sections(md)
    data: dict[str, Any] = {
        "title": _clean(title_override),
        "difficulty": _parse_difficulty(md),
        "background": "",
        "description": "",
        "input_format": "",
        "output_format": "",
        "hint": "",
        "examples": [],
        "tags": _parse_tags(md),
        "time_limit_ms": 1000,
        "memory_limit_mb": 256,
        "source_markdown": md,
        "warnings": [],
    }

    # 标题：优先取首个 # 标题，去掉题号前缀
    h1 = _H1.search(md)
    if not data["title"] and h1:
        raw_title = _clean(h1.group(1))
        data["title"] = re.sub(r"^(?:\[?[PBU]\d+\]?\s*)+", "", raw_title).strip() or raw_title
    if not data["title"]:
        data["title"] = "未命名题目"

    # 常规小节
    sample_chunks: list[str] = []
    for name, body in sections.items():
        if name == "_head":
            continue
        key = _SECTION_MAP.get(name)
        if key:
            data[key] = _clean(body)
        elif "样例" in name or "示例" in name:
            sample_chunks.append(body)

    if sample_chunks:
        data["examples"] = _parse_examples("\n\n".join(sample_chunks))
    elif not data["description"]:
        # 没有 ## 标题时，把全文放进题目描述，仍尝试提取样例块
        data["description"] = md
        data["examples"] = _parse_examples(md)

    # 时间与内存限制
    mt = re.search(r"时间限制\s*[:：]\s*(\d+)\s*(ms|s)", md, re.I)
    if mt:
        data["time_limit_ms"] = int(mt.group(1)) * (1000 if mt.group(2).lower() == "s" else 1)
    mm = re.search(r"内存限制\s*[:：]\s*(\d+)\s*(MB|GB|KB)", md, re.I)
    if mm:
        unit = mm.group(2).upper()
        data["memory_limit_mb"] = int(mm.group(1)) * (1024 if unit == "GB" else 1)

    if not data["description"]:
        data["warnings"].append("未识别到「## 题目描述」小节，请检查 Markdown 格式")
    if not data["examples"]:
        data["warnings"].append("未识别到样例，可在创建后手动补充")
    return data
