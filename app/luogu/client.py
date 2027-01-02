"""洛谷（Luogu）API 对接层。

基于官方 API 文档（https://github.com/0f-0b/luogu-api-docs）实现。
关键约定：
- 文本 UTF-8；User-Agent 不能含 "python-requests" 且不能以 "mozilla/" 开头。
- 非 GET 请求需带 referer=https://www.luogu.com.cn/ 与 x-csrf-token。
- DataResponse 类接口需带 _contentOnly=1（或 x-luogu-type: content-only）。
- LentilleDataResponse 类接口需带 x-lentille-request: content-only。
- 写操作（建题单/比赛/题目）需要有效的登录 Cookie（__client_id, _uid）。
"""

from __future__ import annotations

import asyncio
import re
from typing import Any, Optional

import httpx

BASE_URL = "https://www.luogu.com.cn"
USER_AGENT = "LuoguCoachWorkbench/1.0 (+coach-tool)"

# 本系统 1~5 难度 -> 洛谷 ProblemDifficulty（0~8）
LOCAL_DIFF_TO_LUOGU = {1: 1, 2: 2, 3: 4, 4: 6, 5: 7}

# 洛谷提交状态码 -> 中文（常用值，覆盖大部分情况）
STATUS_MAP = {
    0: "等待",
    1: "提交",
    2: "运行",
    3: "编译中",
    4: "编译失败",
    5: "运行并评测",
    6: "运行完成",
    7: "无效",
    8: "部分通过",
    9: "答案错误",
    10: "运行错误",
    11: "超时",
    12: "通过(AC)",
    13: "输出超限",
    14: "内存超限",
    15: "编译成功但无法运行",
    16: "格式错误",
}


class LuoguAuthError(Exception):
    """登录凭证无效或 CSRF 获取失败。"""


class LuoguRateLimitError(Exception):
    """洛谷触发访问频率保护/验证页，需稍后重试。"""


class LuoguClient:
    def __init__(
        self,
        client_id: Optional[str] = None,
        uid: Optional[str] = None,
        timeout: float | None = None,
    ) -> None:
        from ..config import LUOGU_CLIENT_ID, LUOGU_UID, LUOGU_TIMEOUT
        if timeout is None:
            timeout = LUOGU_TIMEOUT

        self.client_id = client_id or LUOGU_CLIENT_ID
        self.uid = uid or LUOGU_UID
        self._csrf: Optional[str] = None
        self._client = httpx.AsyncClient(
            base_url=BASE_URL,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            cookies=self._cookies(),
            timeout=timeout,
            follow_redirects=True,
        )

    # ---------- 底层工具 ----------

    def _cookies(self) -> dict:
        c: dict = {}
        if self.client_id:
            c["__client_id"] = self.client_id
        if self.uid:
            c["_uid"] = self.uid
        return c

    async def close(self) -> None:
        await self._client.aclose()

    async def _ensure_csrf(self) -> str:
        if self._csrf:
            return self._csrf
        resp = await self._client.get("/")
        resp.raise_for_status()
        m = re.search(r'name="csrf-token"\s+content="([^"]+)"', resp.text)
        if not m:
            raise LuoguAuthError("无法获取 CSRF 令牌，请检查洛谷 Cookie 是否有效")
        self._csrf = m.group(1)
        return self._csrf

    @staticmethod
    def _unwrap(payload: dict) -> dict:
        """洛谷返回结构可能是 {currentData:...} 或 {data:...}，统一取出核心数据。"""
        if isinstance(payload, dict):
            if "currentData" in payload:
                return payload["currentData"]
            if "data" in payload and isinstance(payload["data"], dict):
                return payload["data"]
        return payload

    async def _get(
        self,
        path: str,
        *,
        lentille: bool = False,
        content_only: bool = False,
        params: Optional[dict] = None,
    ) -> dict:
        headers: dict = {}
        if lentille:
            headers["x-lentille-request"] = "content-only"
        p = dict(params or {})
        if content_only:
            p["_contentOnly"] = "1"
        resp = await self._client.get(path, params=p, headers=headers)
        resp.raise_for_status()
        return resp.json()

    async def _post(self, path: str, json_body: dict) -> dict:
        await self._ensure_csrf()
        headers = {
            "referer": BASE_URL + "/",
            "x-csrf-token": self._csrf,
            "content-type": "application/json",
        }
        resp = await self._client.post(path, json=json_body, headers=headers)
        # CSRF 失效时刷新重试一次
        if resp.status_code in (403, 419):
            self._csrf = None
            await self._ensure_csrf()
            headers["x-csrf-token"] = self._csrf
            resp = await self._client.post(path, json=json_body, headers=headers)
        resp.raise_for_status()
        try:
            return resp.json()
        except Exception:
            return {}

    # ---------- 读接口 ----------

    async def get_my_teams(self) -> dict:
        """列出我加入的团队。"""
        return self._unwrap(await self._get("/user/mine/team", lentille=True))

    async def get_identity_and_managed_teams(self) -> tuple[dict, list[dict]]:
        """获取当前登录账号身份与「有管理员权限」的团队清单。

        /user/mine/team 的 item.type 含义：1 普通成员，2/3 管理员/创建者。
        只有 type >= 2 的团队才允许被该账号的管理员绑定后纳入管理。
        """
        data = await self.get_my_teams()
        user = (data or {}).get("user") or {}
        managed: list[dict] = []
        for item in (data or {}).get("teams") or []:
            if not isinstance(item, dict):
                continue
            role_type = int(item.get("type") or 0)
            if role_type < 2:
                continue
            team = item.get("team") or {}
            tid = int(team.get("id") or 0)
            if tid:
                managed.append({
                    "id": tid,
                    "name": team.get("name") or f"团队{tid}",
                    "type": role_type,
                })
        return user, managed

    async def get_team(self, team_id: int) -> dict:
        return self._unwrap(await self._get(f"/team/{team_id}", lentille=True))

    async def get_team_members(self, team_id: int) -> list:
        """拉取团队全部成员。

        洛谷团队成员接口每页最多返回 perPage（100）人，只取第一页会漏掉
        第 101 人以后的成员；这里按返回里的 count / perPage 自动翻页，
        并按 uid 去重。无分页信息的旧格式响应仍按单页处理。
        """
        all_members: list = []
        page = 1
        max_pages = 50  # 安全上限，避免异常响应导致死循环
        while page <= max_pages:
            data = self._unwrap(
                await self._get(
                    f"/team/{team_id}/member", lentille=True, params={"page": page}
                )
            )
            members = data.get("members") or data.get("result") or []
            total: int | None = None
            per_page = 100
            if isinstance(members, dict):
                total = members.get("count")
                per_page = members.get("perPage") or 100
                members = members.get("result") or []
            if not isinstance(members, list) or not members:
                break
            all_members.extend(members)
            if isinstance(total, int):
                if len(all_members) >= total or len(members) < per_page:
                    break
            else:
                # 没有分页信息：只有明确返回 list 的旧格式才单页结束
                break
            page += 1
            await asyncio.sleep(0.2)

        seen: set = set()
        result: list = []
        for m in all_members:
            user = m.get("user") or m
            uid = user.get("uid")
            if uid in seen:
                continue
            seen.add(uid)
            result.append(m)
        return result

    @staticmethod
    def member_remark(member: dict) -> str:
        """提取团队成员在团队里设置的备注（教练用来标注学生姓名/班级）。

        洛谷团队成员对象的官方字段是 realName（真实姓名），不同版本/缓存下
        也可能出现在 remark / nickname / teamNickName 等字段，这里做容错。
        返回的即教练填的备注原文，例如 "高三(1)班 张三"。
        """
        # realName 是官方字段，优先
        for key in ("realName", "remark", "note", "nickname", "teamNickName", "teamNickname"):
            value = member.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        # 有些版本把备注塞在 user 对象里
        user = member.get("user") or {}
        for key in ("realName", "remark", "nickname"):
            value = user.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return ""

    async def get_team_contests(self, team_id: int, page: int = 1) -> list:
        data = self._unwrap(
            await self._get(f"/team/{team_id}/contest", lentille=True, params={"page": page})
        )
        contests = data.get("contests") or data.get("result") or []
        if isinstance(contests, dict):
            contests = contests.get("result") or []
        return contests

    async def get_team_trainings(self, team_id: int, page: int = 1) -> list:
        data = self._unwrap(
            await self._get(f"/team/{team_id}/training", lentille=True, params={"page": page})
        )
        trainings = data.get("trainings") or data.get("result") or []
        if isinstance(trainings, dict):
            trainings = trainings.get("result") or []
        return trainings

    async def get_contest(self, contest_id: int) -> dict:
        return self._unwrap(await self._get(f"/contest/{contest_id}", lentille=True))

    async def get_user_data(self, uid: int) -> dict:
        """用户主页数据，含 elo 等级分历史（每项带 contest id/名称/时间）。"""
        return self._unwrap(await self._get(f"/user/{uid}", lentille=True))

    async def get_contest_list(self, page: int = 1, public: int = 1) -> dict:
        """比赛列表。public=1 官方比赛，2 团队公开赛，4 个人公开赛。"""
        return self._unwrap(
            await self._get(
                "/contest/list",
                lentille=True,
                params={"page": page, "public": public},
            )
        )

    async def get_contest_scoreboard(self, contest_id: int, page: int = 1) -> dict:
        """比赛排行榜（含各选手每题得分）。"""
        return await self._get(
            f"/fe/api/contest/scoreboard/{contest_id}", params={"page": page}
        )

    async def get_scoreboard_url(self, contest_id: int) -> str:
        """取完整榜单二进制包的下载地址。

        洛谷比赛页排行榜搜索框"秒查 UID"的原理：前端拿到 scoreboardUrl 后
        下载整份二进制榜单在本地过滤。本接口返回该地址，一次下载即可拿到
        全场所有选手的精确名次，无需逐页翻页。
        """
        data = self._unwrap(
            await self._get(
                f"/contest/{contest_id}/scoreboard", lentille=True
            )
        )
        return (data or {}).get("scoreboardUrl") or ""

    async def get_contest_scoreboard_bundle(self, scoreboard_url: str) -> bytes:
        """下载 scoreboardUrl 指向的二进制榜单。

        榜单可能需要生成，洛谷会先返回 202；按前端逻辑最多重试 5 次，
        前两次间隔 5 秒。返回原始字节，交给 scoreboard 模块解码。
        """
        from .scoreboard import decode_scoreboard  # noqa: F401  确保模块可用

        for attempt in range(5):
            resp = await self._client.get(
                scoreboard_url,
                headers={"x-lentille-request": "content-only"},
            )
            if resp.status_code == 202:
                if attempt < 2:
                    await asyncio.sleep(5)
                    continue
                raise TimeoutError("比赛榜单仍在生成，请稍后再试")
            resp.raise_for_status()
            return resp.content
        raise TimeoutError("比赛榜单仍在生成，请稍后再试")

    async def get_full_scoreboard(self, contest_id: int):
        """一步到位：取下载地址并下载完整榜单二进制。"""
        url = await self.get_scoreboard_url(contest_id)
        if not url:
            return None
        return await self.get_contest_scoreboard_bundle(url)

    async def get_problem(self, pid: str) -> dict:
        data = self._unwrap(await self._get(f"/problem/{pid}", lentille=True))
        # 洛谷题目详情把核心字段放在 problem 子对象里，这里归一化到顶层便于使用
        problem = data.get("problem") if isinstance(data, dict) else None
        if isinstance(problem, dict):
            normalized = dict(problem)
            normalized["title"] = problem.get("name") or problem.get("title") or ""
            return normalized
        return data

    async def get_tags(self) -> dict[int, str]:
        """获取算法标签 ID -> 名称映射。

        洛谷标签 type：2=算法（模拟/字符串/DP...），3=比赛来源，4=年份，
        5=其他，6=语言。只要 type=2 才是"算法项目"，其余用于统计会污染画像。
        """
        data = await self._get("/_lfe/tags")
        tags = data.get("tags") or data.get("data", {}).get("tags") or []
        return {
            int(t["id"]): t["name"]
            for t in tags
            if t.get("id") is not None and t.get("type") == 2
        }

    async def search_problems(self, keyword: str = "", page: int = 1, page_size: int = 20) -> dict:
        params = {"page": page, "perPage": page_size}
        if keyword:
            params["keyword"] = keyword
        return self._unwrap(await self._get("/problem/list", content_only=True, params=params))

    async def get_tags_full(self) -> list[dict]:
        """获取洛谷官方全量标签（含 id/name/type/parent），用于题库分类。"""
        data = await self._get("/_lfe/tags")
        tags = data.get("tags") or data.get("data", {}).get("tags") or []
        return list(tags)

    async def list_problems_by_type(
        self, problem_type: str = "B", page: int = 1
    ) -> dict:
        """按题库类型分页拉取题目（lentille JSON，含难度与官方标签 ID）。

        problem_type: B=入门与面试，P=主题库，T=团队题库（需登录凭证）。
        返回 {"problems": {"count": N, "perPage": 50, "result": [...]}, "filter": ...}。
        遇到频率保护（返回验证页 HTML）时抛 LuoguRateLimitError，由调用方稍后重试。
        """
        resp = await self._client.get(
            "/problem/list",
            params={"type": problem_type, "page": page},
            headers={"x-lentille-request": "content-only"},
        )
        resp.raise_for_status()
        if "json" not in resp.headers.get("content-type", "").lower():
            raise LuoguRateLimitError("洛谷触发访问频率保护，请稍后再点同步（已同步进度会自动保留）")
        try:
            return self._unwrap(resp.json())
        except ValueError as exc:
            raise LuoguRateLimitError("洛谷返回非 JSON 响应，请稍后再点同步") from exc

    async def get_record_list(
        self,
        *,
        uid: Optional[int] = None,
        pid: Optional[str] = None,
        contest_id: Optional[int] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> dict:
        """列出提交记录，可按用户/题目/比赛过滤。"""
        params: dict = {"page": page, "perPage": page_size}
        if uid is not None:
            # 实测：洛谷 record/list 按用户过滤的参数名是 user（不是 uid），
            # 用 uid 会被忽略而返回默认记录流，导致数据错乱。
            params["user"] = uid
        if pid is not None:
            params["pid"] = pid
        if contest_id is not None:
            params["contestId"] = contest_id
        # 实测：/record/list 必须用 lentille header 才返回 JSON，_contentOnly 参数会返回 HTML
        data = await self._get("/record/list", lentille=True, params=params)
        # lentille 结构：{"data": {"records": {...}}}
        if isinstance(data, dict) and "data" in data:
            data = data["data"]
        return data

    async def get_record_detail(self, record_id: int) -> dict:
        """获取单条提交详情（含 canViewCode 与 sourceCode 源码）。"""
        data = await self._get(f"/record/{int(record_id)}", lentille=True)
        if isinstance(data, dict) and "data" in data and isinstance(data["data"], dict):
            return data["data"]
        return {}

    # ---------- 写接口（建作业/比赛/题目）----------

    async def create_training(self, title: str, description: str = "") -> dict:
        """创建题单/训练（对应作业）。返回 {"id": ...}。"""
        settings = {
            "name": title,
            "summary": description,
            "description": description,
            "type": 1,
            "permission": 0,
            "from": None,
        }
        return await self._post(
            "/api/training/new", {"settings": settings, "providerID": None}
        )

    async def add_training_problems(self, training_id: int, pids: list[str]) -> dict:
        return await self._post(f"/api/training/addProblem/{training_id}", {"pids": pids})

    async def edit_training_problems(self, training_id: int, pids: list[str]) -> dict:
        return await self._post(f"/api/training/editProblems/{training_id}", {"pids": pids})

    async def create_contest(
        self,
        name: str,
        rule_type: int = 4,
        start_time: Optional[int] = None,
        end_time: Optional[int] = None,
    ) -> dict:
        """创建比赛。时间参数为 Unix 秒。返回 {"id": ...}。"""
        payload: dict[str, Any] = {
            "name": name,
            "ruleType": rule_type,
            "visibilityType": 3,  # 团队/私有可见，按洛谷文档
            "invitationCodeType": 1,
            "rated": False,
            "description": "",
        }
        if start_time is not None:
            payload["startTime"] = start_time
        if end_time is not None:
            payload["endTime"] = end_time
        return await self._post("/fe/api/contest/new", payload)

    async def edit_contest_problems(
        self, contest_id: int, pids: list[str], scores: dict[str, int]
    ) -> dict:
        return await self._post(
            f"/fe/api/contest/editProblem/{contest_id}",
            {"pids": pids, "scores": scores},
        )

    async def create_problem(
        self,
        title: str,
        difficulty: int = 1,
        description: str = "",
        input_format: str = "",
        output_format: str = "",
        example_input: str = "",
        example_output: str = "",
        examples: list[dict[str, str]] | None = None,
        background: str = "",
        hint: str = "",
        tags: list[int] | None = None,
    ) -> dict:
        """在洛谷创建一道题。返回 {"pid": ...}。"""
        if examples is None:
            examples = (
                [{"input": example_input, "output": example_output}]
                if example_input or example_output
                else []
            )
        # 本系统约定：数据下载关闭、显示分数（OI 模式）、题目状态隐藏
        settings = {
            "title": title,
            "difficulty": LOCAL_DIFF_TO_LUOGU.get(int(difficulty), 1),
            "background": background,
            "description": description,
            "inputFormat": input_format,
            "outputFormat": output_format,
            "examples": examples,
            "hint": hint,
            "limits": {"time": [1000], "memory": [256]},
            "provider": "",
            "source": "",
            "tags": tags or [],
            "allowDataDownload": False,
            "showScore": True,
            "flag": 0,
        }
        return await self._post("/fe/api/problem/new", {"settings": settings})

    async def edit_problem_properties(
        self,
        pid: str,
        difficulty: int = 1,
        tags: list[int] | None = None,
    ) -> dict:
        """按本系统固定约定设置洛谷题目属性（题目设置页最后三项）。

        数据下载=关闭、显示分数=显示分数（OI 模式）、题目状态=隐藏。
        """
        payload = {
            "difficulty": LOCAL_DIFF_TO_LUOGU.get(int(difficulty), 1),
            "tags": tags or [],
            "flag": 0,
            "showScore": True,
            "removeTranslation": False,
            "welcomeNewSolution": True,
            "dataDownloadable": False,
            "adminComment": "",
        }
        return await self._post(f"/fe/api/problem/edit/properties/{pid}", payload)

    @staticmethod
    def status_text(code: int) -> str:
        return STATUS_MAP.get(code, f"状态{code}")
