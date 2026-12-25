"""把本系统拓展题库中的题目推送到洛谷题库。

题目始终先保存在本系统（题面 + 测试数据均在本系统），推送洛谷只是
「自动分配题号」的增强步骤；失败时保留本地题目与错误信息，可随时重试。
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ..models import LocalProblem
from . import luogu_credentials as credential_service


async def push_problem_to_luogu(
    session: AsyncSession, admin_id: int, problem: LocalProblem
) -> tuple[bool, str]:
    """返回 (是否成功, 洛谷 PID 或错误原因)。"""
    try:
        client = await credential_service.client_for_admin(session, admin_id)
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)[:300]

    try:
        try:
            examples = json.loads(problem.examples or "[]")
        except (TypeError, ValueError):
            examples = []
        if not isinstance(examples, list):
            examples = []
        examples = [
            {"input": str(e.get("input") or ""), "output": str(e.get("output") or "")}
            for e in examples
            if isinstance(e, dict)
        ]
        res: dict[str, Any] = await client.create_problem(
            title=problem.title or "未命名题目",
            difficulty=max(1, min(5, int(problem.difficulty or 1))),
            description=problem.description or "",
            input_format=problem.input_format or "",
            output_format=problem.output_format or "",
            examples=examples,
        )
        pid = str(res.get("pid") or "").strip()
        if not pid:
            return False, "洛谷未返回题目 PID"
        return True, pid
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)[:300]
    finally:
        await client.close()
