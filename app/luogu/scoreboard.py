"""洛谷比赛完整榜单二进制解码器。

洛谷比赛排行榜页面搜索框能"秒查"任意 UID，原理是：前端先拿到一个
`scoreboardUrl`，下载整份二进制榜单（FlatBuffers 帧序列），再在浏览器本地
过滤。因此一次下载即可拿到全场所有选手的精确名次，不需要逐页翻页，也不
受前 1500 名限制。

本模块按洛谷前端脚本（columba chunk）还原这套解码逻辑：
- 帧格式：`[4 字节大端长度][帧数据]` 循环拼接；
- 第 1 帧是 ContestScoreboardHeader，其余每帧是 ContestScoreboardSlice，
  每帧内含若干行 ContestScore（user.uid / score / runningTime）；
- 名次规则与前端一致：score 降序 → runningTime 升序 → uid 升序。

解码过程纯本地、无第三方依赖，便于在服务器上稳定运行。
"""

from __future__ import annotations

import struct
from dataclasses import dataclass


@dataclass
class ScoreRow:
    uid: int
    name: str
    realname: str
    score: int
    running_time: int


@dataclass
class Scoreboard:
    contest_id: int
    at: int
    problems: list[str]
    rows: list[ScoreRow]
    by_uid: dict[int, tuple[int, ScoreRow]]  # uid -> (1 基名次, 行)

    @property
    def participant_count(self) -> int:
        return len(self.rows)


class _FB:
    """FlatBuffers 最小读取器（只实现本榜单需要的读取操作）。"""

    def __init__(self, buf: bytes, pos: int = 0) -> None:
        self.b = buf
        self.p = pos

    def i32(self, p: int) -> int:
        return struct.unpack_from("<i", self.b, p)[0]

    def u32(self, p: int) -> int:
        return struct.unpack_from("<I", self.b, p)[0]

    def i64(self, p: int) -> int:
        return struct.unpack_from("<q", self.b, p)[0]

    def u64(self, p: int) -> int:
        return struct.unpack_from("<Q", self.b, p)[0]

    def u16(self, p: int) -> int:
        return struct.unpack_from("<H", self.b, p)[0]

    def root(self) -> int:
        return self.p + self.u32(self.p)

    def field(self, table: int, voffset: int) -> int | None:
        vtable = table - self.i32(table)
        if voffset >= self.u16(vtable):
            return None
        rel = self.u16(vtable + voffset)
        return table + rel if rel else None

    def indirect(self, p: int) -> int:
        return p + self.u32(p)

    def vector(self, p: int) -> int:
        return p + self.u32(p)

    def vlen(self, p: int) -> int:
        return self.u32(self.vector(p))

    def vitem(self, p: int, i: int, size: int) -> int:
        return self.vector(p) + 4 + i * size

    def string(self, p: int) -> str:
        s = self.indirect(p)
        n = self.u32(s)
        return self.b[s + 4:s + 4 + n].decode("utf-8", errors="replace")


def _parse_frames(data: bytes) -> list[bytes]:
    frames: list[bytes] = []
    t = 0
    while t < len(data):
        if len(data) - t < 4:
            raise ValueError("榜单帧长度被截断")
        n = struct.unpack_from(">I", data, t)[0]
        t += 4
        if n < 4 or n > len(data) - t:
            raise ValueError(f"榜单帧长度无效：{n}")
        frames.append(data[t:t + n])
        t += n
    if not frames:
        raise ValueError("榜单数据为空")
    return frames


def _decode_header(fb: _FB, table: int) -> tuple[int, int, list[str]]:
    p_id = fb.field(table, 4)
    contest_id = fb.i64(p_id) if p_id else 0
    p_at = fb.field(table, 6)
    at = fb.i64(p_at) if p_at else 0
    problems: list[str] = []
    p_problems = fb.field(table, 12)
    if p_problems:
        for i in range(fb.vlen(p_problems)):
            problems.append(fb.string(fb.vitem(p_problems, i, 4)))
    return contest_id, at, problems


def _decode_participant(fb: _FB, table: int) -> tuple[int, str, str]:
    p_uid = fb.field(table, 4)
    uid = fb.i64(p_uid) if p_uid else 0
    p_name = fb.field(table, 10)
    name = fb.string(p_name) if p_name else ""
    p_real = fb.field(table, 14)
    realname = fb.string(p_real) if p_real else ""
    return uid, name, realname


def _decode_row(fb: _FB, table: int) -> ScoreRow:
    p_user = fb.field(table, 4)
    uid, name, real = _decode_participant(fb, fb.indirect(p_user)) if p_user else (0, "", "")
    p_score = fb.field(table, 6)
    score = fb.i64(p_score) if p_score else 0
    p_rt = fb.field(table, 8)
    running_time = fb.u64(p_rt) if p_rt else 0
    return ScoreRow(uid=uid, name=name, realname=real, score=score, running_time=running_time)


def decode_scoreboard(data: bytes) -> Scoreboard:
    """把 scoreboardUrl 下载的二进制解码为完整榜单。"""
    frames = _parse_frames(data)
    fb = _FB(frames[0])
    contest_id, at, problems = _decode_header(fb, fb.root())

    rows: list[ScoreRow] = []
    for frame in frames[1:]:
        sfb = _FB(frame)
        slice_table = sfb.root()
        p_rows = sfb.field(slice_table, 4)
        if not p_rows:
            continue
        for i in range(sfb.vlen(p_rows)):
            elem = sfb.vitem(p_rows, i, 4)
            rows.append(_decode_row(sfb, sfb.indirect(elem)))

    # 与洛谷前端排序规则一致：score 降序、runningTime 升序、uid 升序。
    rows.sort(key=lambda r: (-r.score, r.running_time, r.uid))
    by_uid: dict[int, tuple[int, ScoreRow]] = {}
    for index, row in enumerate(rows, start=1):
        if row.uid and row.uid not in by_uid:
            by_uid[row.uid] = (index, row)
    return Scoreboard(
        contest_id=contest_id,
        at=at,
        problems=problems,
        rows=rows,
        by_uid=by_uid,
    )
