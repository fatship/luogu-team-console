"""团队管理内容 API（v0.17.0）：拓展题库、测试数据与教学资源。

关键约定：所有内容以「管理员账号」为归属（owner_admin_id），团队只是
多对多关联；移除团队不会删除题目与资源，可随时重新关联到其他团队。
"""

from __future__ import annotations

import io
import json
import re
import shutil
import uuid
import zipfile
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import async_session
from ..models import (
    CourseResource,
    LocalProblem,
    LocalProblemTeam,
    ProblemTestData,
    StandaloneResource,
    TeachingCourse,
    Team,
)
from ..services import luogu_bank as bank_service
from ..services import problem_markdown as md_service
from ..services import problem_push as push_service

router = APIRouter(prefix="/api/team-content", tags=["team-content"])

STORAGE_DIR = Path(__file__).resolve().parent.parent / "storage"
TESTDATA_DIR = STORAGE_DIR / "testdata"
RESOURCE_DIR = STORAGE_DIR / "resources"

_ALLOWED_RES_EXT = {
    ".pdf", ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx",
    ".zip", ".rar", ".7z", ".png", ".jpg", ".jpeg", ".gif", ".webp",
    ".svg", ".mp4", ".webm", ".mov", ".mkv", ".mp3", ".wav",
    ".txt", ".md", ".py", ".cpp", ".c", ".h", ".json", ".csv", ".sql", ".ipynb",
}
_MAX_RES_BYTES = 50 * 1024 * 1024
_MAX_TEST_BYTES = 5 * 1024 * 1024
_MAX_ZIP_BYTES = 50 * 1024 * 1024
_MAX_ZIP_ENTRIES = 120

# 本系统统一采用的洛谷题目设置（对应「题目设置」页最后三项，暂不可选其他值）
FIXED_PROBLEM_SETTINGS = {
    "allowDataDownload": False,
    "allowDataDownload_label": "关闭",
    "showScore": True,
    "showScore_label": "显示分数（OI 模式）",
    "flag": 0,
    "flag_label": "隐藏",
    "scoringStrategy": {"type": 0, "name": "加和"},
    "subtask_id_default": 0,
}


@router.get("/settings-defaults")
async def settings_defaults() -> dict:
    """前端「题目设置」固定项说明。"""
    return {"ok": True, "settings": FIXED_PROBLEM_SETTINGS}


async def get_session() -> AsyncSession:
    async with async_session() as session:
        yield session


def _admin(request: Request) -> int:
    return int(getattr(request.state, "admin_id", 0) or 0)


def _json_list(raw: str | None) -> list:
    try:
        v = json.loads(raw or "[]")
        return v if isinstance(v, list) else []
    except (TypeError, ValueError):
        return []


def _to_json_list(items: list) -> str:
    return json.dumps(items, ensure_ascii=False)


async def _validate_team_ids(
    session: AsyncSession, admin_id: int, team_ids: list[int]
) -> list[int]:
    if not team_ids:
        return []
    owned = set(
        (await session.scalars(select(Team.id).where(Team.owner_admin_id == admin_id))).all()
    )
    result: list[int] = []
    for tid in team_ids:
        try:
            t = int(tid)
        except (TypeError, ValueError):
            continue
        if t in owned and t not in result:
            result.append(t)
    return result


def _safe_rel(relative: str) -> Optional[Path]:
    """把库内相对路径解析为 STORAGE_DIR 下的安全绝对路径。"""
    if not relative:
        return None
    p = (STORAGE_DIR / relative).resolve()
    try:
        p.relative_to(STORAGE_DIR.resolve())
    except ValueError:
        return None
    return p


def _remove_rel(relative: str) -> None:
    p = _safe_rel(relative)
    if p is not None:
        try:
            p.unlink(missing_ok=True)
        except OSError:
            pass


async def _save_upload(upload: UploadFile, subdir: str, max_bytes: int) -> tuple[str, str, int]:
    name = Path(upload.filename or "").name
    ext = Path(name).suffix.lower()
    if ext not in _ALLOWED_RES_EXT:
        raise HTTPException(status_code=400, detail=f"不支持的文件类型：{ext or '未知'}")
    data = await upload.read()
    if not data:
        raise HTTPException(status_code=400, detail="文件内容为空")
    if len(data) > max_bytes:
        raise HTTPException(status_code=400, detail=f"文件不能超过 {max_bytes // 1024 // 1024}MB")
    folder = STORAGE_DIR / subdir
    folder.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}{ext}"
    (folder / stored_name).write_bytes(data)
    return f"{subdir}/{stored_name}", name, len(data)


def _human_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / 1024 / 1024:.1f} MB"


# ============================================================
# 拓展题库：本系统自建题目
# ============================================================


class ProblemIn(BaseModel):
    title: str = ""
    difficulty: int = 1
    background: str = ""
    description: str = ""
    input_format: str = ""
    output_format: str = ""
    examples: list[dict[str, str]] = []
    hint: str = ""
    tags: list[str] = []
    time_limit_ms: int = 1000
    memory_limit_mb: int = 256
    team_ids: list[int] = []
    auto_push: bool = False


def _problem_dict(p: LocalProblem, team_ids: list[int], case_count: int) -> dict:
    return {
        "id": p.id,
        "title": p.title,
        "difficulty": p.difficulty,
        "background": p.background,
        "description": p.description,
        "input_format": p.input_format,
        "output_format": p.output_format,
        "examples": _json_list(p.examples),
        "hint": p.hint,
        "tags": _json_list(p.tags),
        "time_limit_ms": p.time_limit_ms,
        "memory_limit_mb": p.memory_limit_mb,
        "source_markdown": p.source_markdown,
        "luogu_pid": p.luogu_pid,
        "push_error": p.push_error,
        "team_ids": team_ids,
        "testcase_count": case_count,
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "updated_at": p.updated_at.isoformat() if p.updated_at else None,
    }


async def _problem_team_ids(session: AsyncSession, pid: int) -> list[int]:
    return list(
        (await session.scalars(select(LocalProblemTeam.team_id).where(LocalProblemTeam.problem_id == pid))).all()
    )


async def _set_problem_teams(
    session: AsyncSession, pid: int, team_ids: list[int]
) -> None:
    await session.execute(delete(LocalProblemTeam).where(LocalProblemTeam.problem_id == pid))
    for tid in team_ids:
        session.add(LocalProblemTeam(problem_id=pid, team_id=tid))


async def _load_problem(session: AsyncSession, admin_id: int, pid: int) -> LocalProblem:
    p = await session.scalar(
        select(LocalProblem).where(LocalProblem.id == pid, LocalProblem.owner_admin_id == admin_id)
    )
    if p is None:
        raise HTTPException(status_code=404, detail="题目不存在或无权访问")
    return p


async def _problems_payload(session: AsyncSession, admin_id: int) -> list[dict]:
    rows = (
        await session.scalars(
            select(LocalProblem).where(LocalProblem.owner_admin_id == admin_id).order_by(LocalProblem.id.desc())
        )
    ).all()
    links = (
        await session.scalars(
            select(LocalProblemTeam).where(
                LocalProblemTeam.problem_id.in_([p.id for p in rows])
            )
        )
    ).all() if rows else []
    by_problem: dict[int, list[int]] = {}
    for link in links:
        by_problem.setdefault(link.problem_id, []).append(link.team_id)
    cases = (
        await session.scalars(
            select(ProblemTestData).where(ProblemTestData.problem_id.in_([p.id for p in rows]))
        )
    ).all() if rows else []
    case_counts: dict[int, int] = {}
    for c in cases:
        case_counts[c.problem_id] = case_counts.get(c.problem_id, 0) + 1
    return [
        _problem_dict(p, by_problem.get(p.id, []), case_counts.get(p.id, 0))
        for p in rows
    ]


@router.get("/problems")
async def list_problems(
    request: Request, session: AsyncSession = Depends(get_session)
) -> dict:
    return {"ok": True, "items": await _problems_payload(session, _admin(request))}


@router.post("/problems")
async def create_problem(
    body: ProblemIn, request: Request, session: AsyncSession = Depends(get_session)
) -> dict:
    admin_id = _admin(request)
    if not body.title.strip():
        raise HTTPException(status_code=400, detail="请填写题目标题")
    team_ids = await _validate_team_ids(session, admin_id, body.team_ids)
    p = LocalProblem(
        owner_admin_id=admin_id,
        title=body.title.strip(),
        difficulty=max(1, min(5, int(body.difficulty or 1))),
        background=body.background,
        description=body.description,
        input_format=body.input_format,
        output_format=body.output_format,
        examples=_to_json_list(body.examples),
        hint=body.hint,
        tags=_to_json_list(body.tags),
        time_limit_ms=max(100, int(body.time_limit_ms or 1000)),
        memory_limit_mb=max(16, int(body.memory_limit_mb or 256)),
    )
    session.add(p)
    await session.flush()
    await _set_problem_teams(session, p.id, team_ids)
    await session.commit()
    push_msg = ""
    if body.auto_push:
        ok, pid_or_err = await push_service.push_problem_to_luogu(session, admin_id, p)
        if ok:
            p.luogu_pid = pid_or_err
            p.push_error = ""
            push_msg = f"已自动推送至洛谷题库（{pid_or_err}）"
        else:
            p.push_error = pid_or_err
            push_msg = f"已保存到本系统，但推送洛谷失败：{pid_or_err}"
        await session.commit()
    return {"ok": True, "message": "题目已创建" + (f"；{push_msg}" if push_msg else ""), "id": p.id}


@router.post("/problems/import-markdown")
async def import_markdown(
    body: dict, request: Request, session: AsyncSession = Depends(get_session)
) -> dict:
    admin_id = _admin(request)
    markdown = str(body.get("markdown") or "")
    try:
        parsed = md_service.parse_problem_markdown(markdown, str(body.get("title") or ""))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if body.get("dry_run"):
        return {"ok": True, "parsed": parsed, "dry_run": True, "push_message": "解析完成，已填入题面表单"}
    team_ids = await _validate_team_ids(session, admin_id, body.get("team_ids") or [])
    p = LocalProblem(
        owner_admin_id=admin_id,
        title=parsed["title"],
        difficulty=parsed["difficulty"],
        background=parsed["background"],
        description=parsed["description"],
        input_format=parsed["input_format"],
        output_format=parsed["output_format"],
        examples=_to_json_list(parsed["examples"]),
        hint=parsed["hint"],
        tags=_to_json_list(parsed["tags"]),
        time_limit_ms=parsed["time_limit_ms"],
        memory_limit_mb=parsed["memory_limit_mb"],
        source_markdown=parsed["source_markdown"],
    )
    session.add(p)
    await session.flush()
    await _set_problem_teams(session, p.id, team_ids)
    await session.commit()

    pushed = False
    push_message = "已保存到本系统题库（未推送洛谷）"
    if body.get("auto_push", True):
        ok, pid_or_err = await push_service.push_problem_to_luogu(session, admin_id, p)
        if ok:
            p.luogu_pid = pid_or_err
            p.push_error = ""
            pushed = True
            push_message = f"已自动分配至洛谷题库：{pid_or_err}"
        else:
            p.push_error = pid_or_err
            push_message = f"本地已保存，洛谷推送失败（可重试）：{pid_or_err}"
        await session.commit()

    return {
        "ok": True,
        "id": p.id,
        "pushed": pushed,
        "push_message": push_message,
        "parsed": parsed,
        "items": await _problems_payload(session, admin_id),
    }


@router.put("/problems/{pid}")
async def update_problem(
    pid: int, body: ProblemIn, request: Request, session: AsyncSession = Depends(get_session)
) -> dict:
    admin_id = _admin(request)
    p = await _load_problem(session, admin_id, pid)
    if not body.title.strip():
        raise HTTPException(status_code=400, detail="请填写题目标题")
    p.title = body.title.strip()
    p.difficulty = max(1, min(5, int(body.difficulty or 1)))
    p.background = body.background
    p.description = body.description
    p.input_format = body.input_format
    p.output_format = body.output_format
    p.examples = _to_json_list(body.examples)
    p.hint = body.hint
    p.tags = _to_json_list(body.tags)
    p.time_limit_ms = max(100, int(body.time_limit_ms or 1000))
    p.memory_limit_mb = max(16, int(body.memory_limit_mb or 256))
    team_ids = await _validate_team_ids(session, admin_id, body.team_ids)
    await _set_problem_teams(session, pid, team_ids)
    await session.commit()
    return {"ok": True, "message": "题目已更新"}


@router.delete("/problems/{pid}")
async def delete_problem(
    pid: int, request: Request, session: AsyncSession = Depends(get_session)
) -> dict:
    admin_id = _admin(request)
    p = await _load_problem(session, admin_id, pid)
    cases = (
        await session.scalars(select(ProblemTestData).where(ProblemTestData.problem_id == pid))
    ).all()
    for c in cases:
        _remove_rel(c.input_path)
        _remove_rel(c.output_path)
    await session.execute(delete(ProblemTestData).where(ProblemTestData.problem_id == pid))
    await session.execute(delete(LocalProblemTeam).where(LocalProblemTeam.problem_id == pid))
    await session.delete(p)
    await session.commit()
    folder = TESTDATA_DIR / str(pid)
    if folder.exists():
        shutil.rmtree(folder, ignore_errors=True)
    return {"ok": True, "message": "题目及本地测试数据已删除"}


@router.post("/problems/{pid}/push-luogu")
async def push_problem(
    pid: int, request: Request, session: AsyncSession = Depends(get_session)
) -> dict:
    admin_id = _admin(request)
    p = await _load_problem(session, admin_id, pid)
    ok, pid_or_err = await push_service.push_problem_to_luogu(session, admin_id, p)
    if ok:
        p.luogu_pid = pid_or_err
        p.push_error = ""
        await session.commit()
        return {"ok": True, "pid": pid_or_err, "message": f"已分配至洛谷题库（{pid_or_err}）"}
    p.push_error = pid_or_err
    await session.commit()
    return {"ok": False, "message": f"推送失败：{pid_or_err}"}


# ============================================================
# 题目测试数据（存本系统，按管理员鉴权下载）
# ============================================================


def _size_of(rel: str) -> int:
    p = _safe_rel(rel)
    return p.stat().st_size if p and p.exists() else 0


def _case_dict(c: ProblemTestData) -> dict:
    return {
        "id": c.id,
        "case_index": c.case_index,
        "input_name": c.input_name,
        "output_name": c.output_name,
        "input_size": _size_of(c.input_path),
        "output_size": _size_of(c.output_path),
        "time_limit_ms": int(c.time_limit_ms or 1000),
        "memory_limit_mb": int(c.memory_limit_mb or 256),
        "subtask_id": int(c.subtask_id or 0),
        "score": int(c.score if c.score is not None else 10),
    }


def _clamp_case_settings(
    time_limit_ms: int, memory_limit_mb: int, subtask_id: int, score: int
) -> tuple[int, int, int, int]:
    return (
        max(100, min(600000, int(time_limit_ms or 1000))),
        max(16, min(1024, int(memory_limit_mb or 256))),
        max(0, min(100, int(subtask_id or 0))),
        max(0, min(1000, int(score or 0))),
    )


def _parse_config_yml(raw: bytes) -> dict[str, dict[str, str]]:
    """解析洛谷 config.yml（无需 PyYAML）：键为 001.in 等输入文件名。"""
    cfg: dict[str, dict[str, str]] = {}
    cur: Optional[str] = None
    for line in raw.decode("utf-8", "replace").splitlines():
        if not line.strip() or line.strip().startswith("#"):
            continue
        if not line[:1].isspace():
            m = re.match(r"^([^\s:]+)\s*:\s*(.*)$", line)
            if m:
                cur = m.group(1).strip()
                cfg[cur] = {}
        elif cur is not None:
            m = re.match(r"^\s+([A-Za-z]+)\s*:\s*([^\s#]+)", line)
            if m:
                cfg[cur][m.group(1).lower()] = m.group(2).strip()
    return cfg


def _extract_zip_pairs(data: bytes) -> tuple[list[dict], dict[str, dict[str, str]]]:
    """解析洛谷测试数据 zip：扁平 .in/.out 文件 + 可选 config.yml。"""
    if len(data) > _MAX_ZIP_BYTES:
        raise HTTPException(status_code=400, detail="zip 压缩包不能超过 50MB")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise HTTPException(status_code=400, detail="不是有效的 zip 压缩包") from exc
    with zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if len(infos) > _MAX_ZIP_ENTRIES:
            raise HTTPException(status_code=400, detail="压缩包内文件不能超过 120 个")
        by_base: dict[str, dict[str, tuple[str, bytes]]] = {}
        config: dict[str, dict[str, str]] = {}
        for info in infos:
            name = Path(info.filename.replace("\\", "/")).name
            if "/" in info.filename or "\\" in info.filename or name in ("", ".", ".."):
                raise HTTPException(status_code=400, detail="zip 内不能包含文件夹，请直接压缩 .in/.out 文件")
            content = zf.read(info)
            if len(content) > _MAX_TEST_BYTES:
                raise HTTPException(status_code=400, detail=f"单个测试数据文件不能超过 5MB：{name}")
            if name.lower() == "config.yml":
                config = _parse_config_yml(content)
                continue
            ext = Path(name).suffix.lower()
            if ext not in (".in", ".out"):
                continue
            slot = "input" if ext == ".in" else "output"
            base = Path(name).stem
            by_base.setdefault(base, {})[slot] = (name, content)
    pairs = []
    for base in sorted(by_base.keys()):
        slots = by_base[base]
        in_item = slots.get("input")
        out_item = slots.get("output")
        if not in_item or not out_item:
            raise HTTPException(status_code=400, detail=f"测试点 {base} 缺少成对的 .in / .out 文件")
        cfg = config.get(in_item[0]) or config.get(f"{base}.in") or {}
        pairs.append({
            "input_name": in_item[0], "input_data": in_item[1],
            "output_name": out_item[0], "output_data": out_item[1],
            "config": cfg,
        })
    if not pairs:
        raise HTTPException(status_code=400, detail="压缩包内未找到成对的 .in / .out 测试数据")
    return pairs, config


@router.get("/problems/{pid}/testdata")
async def list_testdata(
    pid: int, request: Request, session: AsyncSession = Depends(get_session)
) -> dict:
    await _load_problem(session, _admin(request), pid)
    cases = (
        await session.scalars(
            select(ProblemTestData).where(ProblemTestData.problem_id == pid).order_by(ProblemTestData.case_index)
        )
    ).all()
    return {
        "ok": True,
        "items": [_case_dict(c) for c in cases],
        "settings": FIXED_PROBLEM_SETTINGS,
    }


@router.post("/problems/{pid}/testdata")
async def upload_testdata(
    pid: int,
    files: list[UploadFile] = File(...),
    time_limit_ms: int = Form(1000),
    memory_limit_mb: int = Form(256),
    subtask_id: int = Form(0),
    score: int = Form(10),
    request: Request = None,
    session: AsyncSession = Depends(get_session),
) -> dict:
    admin_id = _admin(request)
    await _load_problem(session, admin_id, pid)
    if not files:
        raise HTTPException(status_code=400, detail="请选择测试数据文件")
    default_time, default_mem, default_sub, default_score = _clamp_case_settings(
        time_limit_ms, memory_limit_mb, subtask_id, score
    )

    folder = TESTDATA_DIR / str(pid)
    folder.mkdir(parents=True, exist_ok=True)
    existing = (
        await session.scalars(select(ProblemTestData).where(ProblemTestData.problem_id == pid))
    ).all()
    start_idx = len(existing) + 1

    # 单个 zip：按洛谷规范解压 .in/.out 与 config.yml
    if len(files) == 1 and Path(files[0].filename or "").suffix.lower() == ".zip":
        pairs, _ = _extract_zip_pairs(await files[0].read())
        added = 0
        for offset, item in enumerate(pairs):
            idx = start_idx + offset
            cfg = item["config"]
            t = int(cfg.get("timelimit", default_time) or default_time)
            # 洛谷 config.yml 的 memoryLimit 单位是 KB
            mem_kb = int(cfg.get("memorylimit", default_mem * 1024) or default_mem * 1024)
            mem = max(1, round(mem_kb / 1024))
            sub = int(cfg.get("subtaskid", default_sub) or default_sub)
            sc = int(cfg.get("score", default_score) or default_score)
            t, mem, sub, sc = _clamp_case_settings(t, mem, sub, sc)
            in_fn = f"{idx:03d}_{uuid.uuid4().hex}.in"
            out_fn = f"{idx:03d}_{uuid.uuid4().hex}.out"
            (folder / in_fn).write_bytes(item["input_data"])
            (folder / out_fn).write_bytes(item["output_data"])
            session.add(ProblemTestData(
                problem_id=pid, case_index=idx,
                input_path=f"testdata/{pid}/{in_fn}", output_path=f"testdata/{pid}/{out_fn}",
                input_name=item["input_name"], output_name=item["output_name"],
                time_limit_ms=t, memory_limit_mb=mem, subtask_id=sub, score=sc,
            ))
            added += 1
        await session.commit()
        return {"ok": True, "message": f"已从 zip 导入 {added} 组测试数据", "items": [
            _case_dict(c) for c in (await session.scalars(
                select(ProblemTestData).where(ProblemTestData.problem_id == pid).order_by(ProblemTestData.case_index)
            )).all()
        ]}

    # 多个 .in / .out 文件：同名配对，未配对的按顺序两两配对
    by_base: dict[str, dict[str, UploadFile]] = {}
    loose: list[UploadFile] = []
    for f in files:
        name = Path(f.filename or "").name
        ext = Path(name).suffix.lower()
        if ext in (".in", ".out"):
            slot = "input" if ext == ".in" else "output"
            base = Path(name).stem
            if base:
                by_base.setdefault(base, {})[slot] = f
                continue
        loose.append(f)
    pairs: list[tuple[Optional[UploadFile], Optional[UploadFile]]] = []
    for slots in by_base.values():
        if "input" in slots or "output" in slots:
            pairs.append((slots.get("input"), slots.get("output")))
    for i in range(0, len(loose) - 1, 2):
        pairs.append((loose[i], loose[i + 1]))
    if len(loose) % 2 == 1:
        pairs.append((loose[-1], None))
    if not pairs:
        raise HTTPException(status_code=400, detail="未识别到有效的测试数据文件（支持 .in/.out 或 zip 压缩包）")

    added = 0
    for offset, (inp, outp) in enumerate(pairs):
        idx = start_idx + offset
        in_rel = out_rel = ""
        in_name = out_name = ""
        if inp is not None:
            data = await inp.read()
            if len(data) > _MAX_TEST_BYTES:
                raise HTTPException(status_code=400, detail="单个测试数据文件不能超过 5MB")
            fn = f"{idx:03d}_{uuid.uuid4().hex}.in"
            (folder / fn).write_bytes(data)
            in_rel, in_name = f"testdata/{pid}/{fn}", Path(inp.filename or "").name
        if outp is not None:
            data = await outp.read()
            if len(data) > _MAX_TEST_BYTES:
                raise HTTPException(status_code=400, detail="单个测试数据文件不能超过 5MB")
            fn = f"{idx:03d}_{uuid.uuid4().hex}.out"
            (folder / fn).write_bytes(data)
            out_rel, out_name = f"testdata/{pid}/{fn}", Path(outp.filename or "").name
        session.add(ProblemTestData(
            problem_id=pid, case_index=idx,
            input_path=in_rel, output_path=out_rel,
            input_name=in_name, output_name=out_name,
            time_limit_ms=default_time, memory_limit_mb=default_mem,
            subtask_id=default_sub, score=default_score,
        ))
        added += 1
    await session.commit()
    return {"ok": True, "message": f"已添加 {added} 组测试数据", "items": [
        _case_dict(c) for c in (await session.scalars(
            select(ProblemTestData).where(ProblemTestData.problem_id == pid).order_by(ProblemTestData.case_index)
        )).all()
    ]}


class CaseSettingsIn(BaseModel):
    time_limit_ms: int = 1000
    memory_limit_mb: int = 256
    subtask_id: int = 0
    score: int = 10


@router.put("/problems/{pid}/testdata/batch")
async def batch_update_testdata(
    pid: int, body: CaseSettingsIn,
    request: Request, session: AsyncSession = Depends(get_session),
) -> dict:
    """一键填充：把时间/空间/子任务/分值应用到全部测试点。"""
    await _load_problem(session, _admin(request), pid)
    cases = (
        await session.scalars(select(ProblemTestData).where(ProblemTestData.problem_id == pid))
    ).all()
    vals = _clamp_case_settings(
        body.time_limit_ms, body.memory_limit_mb, body.subtask_id, body.score
    )
    for c in cases:
        c.time_limit_ms, c.memory_limit_mb, c.subtask_id, c.score = vals
    await session.commit()
    return {"ok": True, "message": f"已一键填充 {len(cases)} 个测试点", "count": len(cases)}


@router.put("/problems/{pid}/testdata/{case_id}")
async def update_testdata_case(
    pid: int, case_id: int, body: CaseSettingsIn,
    request: Request, session: AsyncSession = Depends(get_session),
) -> dict:
    """修改单个测试点的时间/空间/子任务/分值。"""
    await _load_problem(session, _admin(request), pid)
    c = await session.scalar(
        select(ProblemTestData).where(ProblemTestData.id == case_id, ProblemTestData.problem_id == pid)
    )
    if c is None:
        raise HTTPException(status_code=404, detail="测试点不存在")
    c.time_limit_ms, c.memory_limit_mb, c.subtask_id, c.score = _clamp_case_settings(
        body.time_limit_ms, body.memory_limit_mb, body.subtask_id, body.score
    )
    await session.commit()
    return {"ok": True, "message": "测试点设置已保存", "item": _case_dict(c)}


@router.get("/problems/{pid}/testdata/export-zip")
async def export_luogu_zip(
    pid: int, request: Request, session: AsyncSession = Depends(get_session)
):
    """生成洛谷可直接上传的 zip（扁平 .in/.out + config.yml，含各测试点配置）。"""
    await _load_problem(session, _admin(request), pid)
    cases = (
        await session.scalars(
            select(ProblemTestData).where(ProblemTestData.problem_id == pid).order_by(ProblemTestData.case_index)
        )
    ).all()
    if not cases:
        raise HTTPException(status_code=400, detail="请先上传测试数据")

    buf = io.BytesIO()
    cfg_lines = []
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for i, c in enumerate(cases, start=1):
            in_name = f"{i:03d}.in"
            out_name = f"{i:03d}.out"
            in_path = _safe_rel(c.input_path)
            out_path = _safe_rel(c.output_path)
            if in_path and in_path.exists():
                zf.write(in_path, arcname=in_name)
            if out_path and out_path.exists():
                zf.write(out_path, arcname=out_name)
            t, mem, sub, sc = _clamp_case_settings(
                c.time_limit_ms, c.memory_limit_mb, c.subtask_id, c.score
            )
            cfg_lines.extend([
                f"{in_name}:",
                f"  timeLimit: {t}",
                f"  memoryLimit: {mem * 1024}",  # 洛谷 config.yml 单位为 KB
                f"  subtaskId: {sub}",
                f"  score: {sc}",
                "  isPretest: false",
            ])
        zf.writestr("config.yml", "\n".join(cfg_lines) + "\n")
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="problem_{pid}_luogu.zip"'},
    )


@router.delete("/problems/{pid}/testdata/{case_id}")
async def delete_testdata(
    pid: int, case_id: int, request: Request, session: AsyncSession = Depends(get_session)
) -> dict:
    await _load_problem(session, _admin(request), pid)
    c = await session.scalar(
        select(ProblemTestData).where(ProblemTestData.id == case_id, ProblemTestData.problem_id == pid)
    )
    if c is None:
        raise HTTPException(status_code=404, detail="测试点不存在")
    _remove_rel(c.input_path)
    _remove_rel(c.output_path)
    await session.delete(c)
    await session.commit()
    return {"ok": True, "message": "测试点已删除"}


@router.get("/problems/{pid}/testdata/{case_id}/{side}")
async def download_testdata(
    pid: int, case_id: int, side: str, request: Request,
    session: AsyncSession = Depends(get_session),
):
    await _load_problem(session, _admin(request), pid)
    c = await session.scalar(
        select(ProblemTestData).where(ProblemTestData.id == case_id, ProblemTestData.problem_id == pid)
    )
    if c is None or side not in ("input", "output"):
        raise HTTPException(status_code=404, detail="测试点不存在")
    rel = c.input_path if side == "input" else c.output_path
    path = _safe_rel(rel)
    fname = c.input_name if side == "input" else c.output_name
    if path is None or not path.exists():
        raise HTTPException(status_code=404, detail="测试数据文件不存在")
    return FileResponse(path, filename=fname or path.name)


# ============================================================
# 教学资源管理：课程资源（视频 + 文件）与独立文件资源
# ============================================================


class CourseIn(BaseModel):
    title: str = ""
    description: str = ""
    team_ids: list[int] = []
    sort_order: int = 0


async def _load_course(session: AsyncSession, admin_id: int, cid: int) -> TeachingCourse:
    c = await session.scalar(
        select(TeachingCourse).where(TeachingCourse.id == cid, TeachingCourse.owner_admin_id == admin_id)
    )
    if c is None:
        raise HTTPException(status_code=404, detail="课程不存在或无权访问")
    return c


def _course_dict(c: TeachingCourse, resources: list[CourseResource]) -> dict:
    return {
        "id": c.id,
        "title": c.title,
        "description": c.description,
        "team_ids": _json_list(c.team_ids),
        "sort_order": c.sort_order,
        "resources": [_resource_dict(r) for r in resources],
        "created_at": c.created_at.isoformat() if c.created_at else None,
    }


def _resource_dict(r: CourseResource | StandaloneResource) -> dict:
    return {
        "id": r.id,
        "title": r.title,
        "description": r.description,
        "kind": getattr(r, "kind", "file"),
        "url": getattr(r, "url", ""),
        "file_name": r.file_name,
        "file_size": r.file_size,
        "file_size_text": _human_size(r.file_size) if r.file_size else "",
        "team_ids": _json_list(r.team_ids) if hasattr(r, "team_ids") else [],
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


async def _courses_payload(session: AsyncSession, admin_id: int) -> list[dict]:
    rows = (
        await session.scalars(
            select(TeachingCourse).where(TeachingCourse.owner_admin_id == admin_id).order_by(TeachingCourse.sort_order, TeachingCourse.id)
        )
    ).all()
    res_rows = (
        await session.scalars(
            select(CourseResource).where(CourseResource.course_id.in_([c.id for c in rows])).order_by(CourseResource.sort_order, CourseResource.id)
        )
    ).all() if rows else []
    by_course: dict[int, list[CourseResource]] = {}
    for r in res_rows:
        by_course.setdefault(r.course_id, []).append(r)
    return [_course_dict(c, by_course.get(c.id, [])) for c in rows]


@router.get("/courses")
async def list_courses(
    request: Request, session: AsyncSession = Depends(get_session)
) -> dict:
    return {"ok": True, "items": await _courses_payload(session, _admin(request))}


@router.post("/courses")
async def create_course(
    body: CourseIn, request: Request, session: AsyncSession = Depends(get_session)
) -> dict:
    admin_id = _admin(request)
    if not body.title.strip():
        raise HTTPException(status_code=400, detail="请填写课程名称")
    team_ids = await _validate_team_ids(session, admin_id, body.team_ids)
    c = TeachingCourse(
        owner_admin_id=admin_id, title=body.title.strip(),
        description=body.description,
        team_ids=_to_json_list(team_ids), sort_order=int(body.sort_order or 0),
    )
    session.add(c)
    await session.commit()
    return {"ok": True, "message": "课程已添加", "id": c.id}


@router.put("/courses/{cid}")
async def update_course(
    cid: int, body: CourseIn, request: Request, session: AsyncSession = Depends(get_session)
) -> dict:
    admin_id = _admin(request)
    c = await _load_course(session, admin_id, cid)
    if not body.title.strip():
        raise HTTPException(status_code=400, detail="请填写课程名称")
    c.title = body.title.strip()
    c.description = body.description
    c.team_ids = _to_json_list(await _validate_team_ids(session, admin_id, body.team_ids))
    c.sort_order = int(body.sort_order or 0)
    await session.commit()
    return {"ok": True, "message": "课程已更新"}


@router.delete("/courses/{cid}")
async def delete_course(
    cid: int, request: Request, session: AsyncSession = Depends(get_session)
) -> dict:
    admin_id = _admin(request)
    c = await _load_course(session, admin_id, cid)
    rows = (await session.scalars(select(CourseResource).where(CourseResource.course_id == cid))).all()
    for r in rows:
        _remove_rel(r.file_path)
    await session.execute(delete(CourseResource).where(CourseResource.course_id == cid))
    await session.delete(c)
    await session.commit()
    return {"ok": True, "message": "课程及其资源已删除"}


async def _load_course_resource(
    session: AsyncSession, admin_id: int, cid: int, rid: int
) -> CourseResource:
    await _load_course(session, admin_id, cid)
    r = await session.scalar(
        select(CourseResource).where(CourseResource.id == rid, CourseResource.course_id == cid)
    )
    if r is None:
        raise HTTPException(status_code=404, detail="课程资源不存在")
    return r


@router.post("/courses/{cid}/resources")
async def add_course_resource(
    cid: int,
    kind: str = Form("file"),
    title: str = Form(""),
    description: str = Form(""),
    url: str = Form(""),
    file: Optional[UploadFile] = File(None),
    request: Request = None,
    session: AsyncSession = Depends(get_session),
) -> dict:
    admin_id = _admin(request)
    await _load_course(session, admin_id, cid)
    kind = "video" if kind == "video" else "file"
    if not title.strip():
        raise HTTPException(status_code=400, detail="请填写资源名称")
    file_path = file_name = ""
    file_size = 0
    if file is not None and file.filename:
        file_path, file_name, file_size = await _save_upload(
            file, f"resources/{admin_id}", _MAX_RES_BYTES
        )
    elif not url.strip():
        raise HTTPException(status_code=400, detail="请上传文件或填写视频链接")
    r = CourseResource(
        course_id=cid, kind=kind, title=title.strip(), description=description,
        url=(url or "").strip(), file_path=file_path, file_name=file_name, file_size=file_size,
    )
    session.add(r)
    await session.commit()
    return {"ok": True, "message": "课程资源已添加", "id": r.id}


@router.put("/courses/{cid}/resources/{rid}")
async def update_course_resource(
    cid: int, rid: int,
    kind: str = Form("file"),
    title: str = Form(""),
    description: str = Form(""),
    url: str = Form(""),
    file: Optional[UploadFile] = File(None),
    request: Request = None,
    session: AsyncSession = Depends(get_session),
) -> dict:
    admin_id = _admin(request)
    r = await _load_course_resource(session, admin_id, cid, rid)
    kind = "video" if kind == "video" else "file"
    if not title.strip():
        raise HTTPException(status_code=400, detail="请填写资源名称")
    r.kind, r.title, r.description = kind, title.strip(), description
    r.url = (url or "").strip()
    if file is not None and file.filename:
        _remove_rel(r.file_path)
        r.file_path, r.file_name, r.file_size = await _save_upload(
            file, f"resources/{admin_id}", _MAX_RES_BYTES
        )
    await session.commit()
    return {"ok": True, "message": "课程资源已更新"}


@router.delete("/courses/{cid}/resources/{rid}")
async def delete_course_resource(
    cid: int, rid: int, request: Request, session: AsyncSession = Depends(get_session)
) -> dict:
    admin_id = _admin(request)
    r = await _load_course_resource(session, admin_id, cid, rid)
    _remove_rel(r.file_path)
    await session.delete(r)
    await session.commit()
    return {"ok": True, "message": "课程资源已删除"}


@router.get("/courses/{cid}/resources/{rid}/download")
async def download_course_resource(
    cid: int, rid: int, request: Request, session: AsyncSession = Depends(get_session)
):
    r = await _load_course_resource(session, _admin(request), cid, rid)
    path = _safe_rel(r.file_path)
    if path is None or not path.exists():
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(path, filename=r.file_name or path.name)


async def _load_standalone(
    session: AsyncSession, admin_id: int, rid: int
) -> StandaloneResource:
    r = await session.scalar(
        select(StandaloneResource).where(
            StandaloneResource.id == rid, StandaloneResource.owner_admin_id == admin_id
        )
    )
    if r is None:
        raise HTTPException(status_code=404, detail="文件资源不存在或无权访问")
    return r


@router.get("/resources")
async def list_standalone(
    request: Request, session: AsyncSession = Depends(get_session)
) -> dict:
    rows = (
        await session.scalars(
            select(StandaloneResource)
            .where(StandaloneResource.owner_admin_id == _admin(request))
            .order_by(StandaloneResource.id.desc())
        )
    ).all()
    return {"ok": True, "items": [_resource_dict(r) for r in rows]}


@router.post("/resources")
async def create_standalone(
    title: str = Form(""),
    description: str = Form(""),
    team_ids: str = Form("[]"),
    file: UploadFile = File(...),
    request: Request = None,
    session: AsyncSession = Depends(get_session),
) -> dict:
    admin_id = _admin(request)
    if not title.strip():
        raise HTTPException(status_code=400, detail="请填写资源名称")
    try:
        tids = [int(x) for x in _json_list(team_ids)]
    except (TypeError, ValueError):
        tids = []
    tids = await _validate_team_ids(session, admin_id, tids)
    path, name, size = await _save_upload(file, f"resources/{admin_id}", _MAX_RES_BYTES)
    r = StandaloneResource(
        owner_admin_id=admin_id, title=title.strip(), description=description,
        file_path=path, file_name=name, file_size=size,
        team_ids=_to_json_list(tids),
    )
    session.add(r)
    await session.commit()
    return {"ok": True, "message": "文件资源已添加", "id": r.id}


@router.put("/resources/{rid}")
async def update_standalone(
    rid: int,
    title: str = Form(""),
    description: str = Form(""),
    team_ids: str = Form("[]"),
    file: Optional[UploadFile] = File(None),
    request: Request = None,
    session: AsyncSession = Depends(get_session),
) -> dict:
    admin_id = _admin(request)
    r = await _load_standalone(session, admin_id, rid)
    if not title.strip():
        raise HTTPException(status_code=400, detail="请填写资源名称")
    try:
        tids = [int(x) for x in _json_list(team_ids)]
    except (TypeError, ValueError):
        tids = []
    r.title = title.strip()
    r.description = description
    r.team_ids = _to_json_list(await _validate_team_ids(session, admin_id, tids))
    if file is not None and file.filename:
        _remove_rel(r.file_path)
        r.file_path, r.file_name, r.file_size = await _save_upload(
            file, f"resources/{admin_id}", _MAX_RES_BYTES
        )
    await session.commit()
    return {"ok": True, "message": "文件资源已更新"}


@router.delete("/resources/{rid}")
async def delete_standalone(
    rid: int, request: Request, session: AsyncSession = Depends(get_session)
) -> dict:
    admin_id = _admin(request)
    r = await _load_standalone(session, admin_id, rid)
    _remove_rel(r.file_path)
    await session.delete(r)
    await session.commit()
    return {"ok": True, "message": "文件资源已删除"}


@router.get("/resources/{rid}/download")
async def download_standalone(
    rid: int, request: Request, session: AsyncSession = Depends(get_session)
):
    r = await _load_standalone(session, _admin(request), rid)
    path = _safe_rel(r.file_path)
    if path is None or not path.exists():
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(path, filename=r.file_name or path.name)


# ---------- v0.18.0：洛谷题库算法分类（入门与面试 B 类） ----------

@router.get("/luogu-bank/overview")
async def bank_overview(
    type: Optional[str] = None,
    session: AsyncSession = Depends(get_session),
) -> dict:
    """算法分类树（含题数）、难度分布、其他标签页与同步状态。

    type: B=入门与面试，P=主题库，留空=全部。
    """
    return await bank_service.overview(session, bank_type=type)


@router.post("/luogu-bank/sync")
async def bank_sync(
    types: str = "B,P",
    session: AsyncSession = Depends(get_session),
) -> dict:
    """从洛谷全量同步「入门与面试」与「主题库」题目及官方标签（公开接口，无需登录凭证）。"""
    from ..luogu.client import LuoguRateLimitError
    try:
        selected = [t.strip().upper() for t in types.split(",") if t.strip().upper() in ("B", "P")]
        return await bank_service.sync_bank(
            session, problem_types=tuple(selected or ("B", "P"))
        )
    except LuoguRateLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"同步洛谷题库失败：{exc}")


@router.get("/luogu-bank/problems")
async def bank_problems(
    tag_id: Optional[int] = None,
    type: Optional[str] = None,
    difficulty: Optional[str] = None,
    keyword: str = "",
    page: int = 1,
    per_page: int = 30,
    sort: str = "pid",
    session: AsyncSession = Depends(get_session),
) -> dict:
    """按题库范围/分类/难度/关键词分页检索题目。"""
    return await bank_service.query_problems(
        session,
        tag_id=tag_id,
        bank_type=type,
        difficulty=difficulty,
        keyword=keyword,
        page=page,
        per_page=per_page,
        sort=sort,
    )


@router.get("/luogu-bank/recommend")
async def bank_recommend(
    uid: Optional[int] = None,
    type: Optional[str] = None,
    tag_ids: Optional[str] = None,
    min_difficulty: Optional[int] = None,
    max_difficulty: Optional[int] = None,
    limit: int = 20,
    session: AsyncSession = Depends(get_session),
) -> dict:
    """按学生已做题（排除 AC）、难度区间与题目标签推荐题目。"""
    return await bank_service.recommend_problems(
        session,
        luogu_uid=uid,
        bank_type=type,
        tag_ids=tag_ids,
        min_difficulty=min_difficulty,
        max_difficulty=max_difficulty,
        limit=limit,
    )
