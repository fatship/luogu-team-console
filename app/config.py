import os

from dotenv import load_dotenv

load_dotenv()

# 洛谷登录凭证（从浏览器 Cookie 导出，见 README）
LUOGU_CLIENT_ID = os.getenv("LUOGU_CLIENT_ID", "")
LUOGU_UID = os.getenv("LUOGU_UID", "")
try:
    LUOGU_TEAM_ID = int(os.getenv("LUOGU_TEAM_ID", "0") or 0)
except ValueError:
    LUOGU_TEAM_ID = 0


def _parse_team_ids(raw: str) -> list[int]:
    ids: list[int] = []
    for part in (raw or "").split(","):
        part = part.strip()
        if part.isdigit() and int(part) not in ids:
            ids.append(int(part))
    return ids


# 账号下管理的多个团队 ID（逗号分隔）。未配置时回退到单团队 LUOGU_TEAM_ID。
LUOGU_TEAM_IDS = _parse_team_ids(os.getenv("LUOGU_TEAM_IDS", ""))
if not LUOGU_TEAM_IDS and LUOGU_TEAM_ID:
    LUOGU_TEAM_IDS = [LUOGU_TEAM_ID]

# 默认团队：列表中的第一个。所有接口在未显式传 team_id 时使用它。
DEFAULT_TEAM_ID = LUOGU_TEAM_IDS[0] if LUOGU_TEAM_IDS else 0

# 数据库：默认本地 SQLite，改 DATABASE_URL 即可切到云端 Postgres
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite+aiosqlite:///./coach.db")

APP_SECRET = os.getenv("APP_SECRET", "change-me-in-production")

# 首次启动时创建的默认管理员账号（数据库为空时生效；已有管理员不会被覆盖）
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
# 留空时首次启动随机生成一个密码，并在启动日志中打印一次；登录后请尽快修改
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")

# 系统管理员账号（管理管理员账号的增删，不参与教学团队管理）
SYSADMIN_USERNAME = os.getenv("SYSADMIN_USERNAME", "admin")
# 留空时由 v0.12.0 迁移随机生成密码，并在启动日志中打印一次
SYSADMIN_PASSWORD = os.getenv("SYSADMIN_PASSWORD", "")

# 同步/监控相关默认参数
# 每位成员最多回拉的提交页数（每页 20 条）。默认 3 页=60 条，覆盖"近期练习状态"；
# 全量历史可用环境变量调大（但 100 人全量拉取会很慢，不建议）。
SYNC_RECORD_PAGE_LIMIT = int(os.getenv("SYNC_RECORD_PAGE_LIMIT", "3"))

# 单次洛谷 API 请求超时（秒）。默认 10 秒，避免限流时每个请求干等太久拖垮整批同步。
LUOGU_TIMEOUT = float(os.getenv("LUOGU_TIMEOUT", "10"))

# 批量同步洛谷公开赛成绩时，单次最多处理的学生数。榜单逐页查询较慢，默认 10 人。
LUOGU_CONTEST_SYNC_LIMIT = int(os.getenv("LUOGU_CONTEST_SYNC_LIMIT", "10"))
