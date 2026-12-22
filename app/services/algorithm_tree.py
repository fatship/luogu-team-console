"""洛谷官方算法分类树（两级：算法大类 -> 具体算法）。

数据来源：洛谷官方标签接口 `/_lfe/tags` 中 type=2（算法）的标签，
按 parent 字段还原的两级结构，共 22 个一级大类、240 个子算法。
数据固化为 app/data/algorithm_tree.json，避免运行时依赖洛谷接口；
如需更新，重新拉取 /_lfe/tags 并覆盖该文件即可。
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

_DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "algorithm_tree.json"


@lru_cache(maxsize=1)
def algorithm_tree() -> list[dict]:
    """返回洛谷官方算法分类树：[{id, name, children:[{id,name}]}]。"""
    with _DATA_FILE.open(encoding="utf-8") as f:
        return json.load(f)


def flat_algorithm_names() -> list[str]:
    """返回所有可选算法节点名称（大类 + 子类），供前端勾选加入分类。"""
    out = []
    for root in algorithm_tree():
        out.append(root["name"])
        out.extend(c["name"] for c in root.get("children", []))
    return out
