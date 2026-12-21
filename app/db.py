from typing import Callable

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from .config import DATABASE_URL

engine = create_async_engine(DATABASE_URL, echo=False, future=True)
# autoflush=False：批量导入提交记录时，避免中途的 select 把尚未构造完成的
# 对象提前 flush 导致 IntegrityError。需要落库的地方均显式 commit/flush。
async_session = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


def _ensure_column(conn, table: str, column: str, ddl: str) -> None:
    """幂等迁移：若表中缺少某列则添加（兼容已有数据库）。"""
    inspector = inspect(conn)
    cols = {c["name"] for c in inspector.get_columns(table)}
    if column not in cols:
        conn.execute(text(ddl))


def _migrate_grade_class(conn) -> None:
    """把旧 students.class_name 中的混合文本拆成 grade + class_name。

    幂等：拆分后 class_name 只剩纯班级，再次执行时 grade 识别不到会跳过。
    """
    from .services.grade import UNKNOWN, split_grade_class

    rows = conn.execute(text("SELECT id, class_name FROM students")).fetchall()
    for row in rows:
        raw = row[1] or ""
        grade, cls = split_grade_class(raw)
        if grade == UNKNOWN:
            continue
        conn.execute(
            text(
                "UPDATE students SET grade = :grade, class_name = :class_name "
                "WHERE id = :id"
            ),
            {"grade": grade, "class_name": cls, "id": row[0]},
        )


def _migrate_submission_unique(conn) -> None:
    """v0.6 迁移：submissions 唯一约束由 record_id 改为 (member_id, record_id)。

    同一学生可能同时属于多个团队，旧约束下一条提交只能挂在一个 member 行上，
    另一个团队该生会显示「无题库提交」。SQLite 不支持直接改约束，这里重建表并
    保留全部历史数据；已是新约束（或全新库）时直接跳过。
    """
    row = conn.execute(
        text(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='submissions'"
        )
    ).fetchone()
    if not row or not row[0]:
        return
    sql = row[0]
    if "uq_submission_record" not in sql and "UNIQUE (record_id)" not in sql:
        return

    conn.execute(
        text(
            """
            CREATE TABLE submissions_new (
                id INTEGER NOT NULL,
                member_id INTEGER NOT NULL,
                problem_id INTEGER,
                contest_id INTEGER,
                record_id INTEGER NOT NULL,
                pid VARCHAR(20) NOT NULL,
                score INTEGER NOT NULL,
                status INTEGER NOT NULL,
                status_text VARCHAR(40) NOT NULL,
                language VARCHAR(20) NOT NULL,
                submit_time DATETIME NOT NULL,
                is_contest BOOLEAN NOT NULL,
                PRIMARY KEY (id),
                CONSTRAINT uq_submission_member_record UNIQUE (member_id, record_id),
                FOREIGN KEY(member_id) REFERENCES members (id),
                FOREIGN KEY(problem_id) REFERENCES problems (id),
                FOREIGN KEY(contest_id) REFERENCES contests (id)
            )
            """
        )
    )
    conn.execute(
        text(
            "INSERT INTO submissions_new (id, member_id, problem_id, contest_id, "
            "record_id, pid, score, status, status_text, language, submit_time, "
            "is_contest) "
            "SELECT id, member_id, problem_id, contest_id, record_id, pid, score, "
            "status, status_text, language, submit_time, is_contest FROM submissions"
        )
    )
    conn.execute(text("DROP TABLE submissions"))
    conn.execute(text("ALTER TABLE submissions_new RENAME TO submissions"))
    for col in ("member_id", "problem_id", "contest_id", "record_id"):
        conn.execute(
            text(
                f"CREATE INDEX IF NOT EXISTS ix_submissions_{col} "
                f"ON submissions ({col})"
            )
        )


def _ensure_schema_migrations(conn) -> None:
    """记录已执行过的迁移版本，保证重复启动、跨版本升级结果一致。"""
    conn.execute(
        text(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "version VARCHAR(50) NOT NULL PRIMARY KEY, "
            "applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP)"
        )
    )


def _applied_versions(conn) -> set[str]:
    return {
        row[0]
        for row in conn.execute(text("SELECT version FROM schema_migrations")).fetchall()
    }


# 迁移注册表：按版本顺序执行，每个版本只执行一次。
# 新增迁移时在这里追加 (版本号, 迁移函数)；已发布版本的实现不要再改动。
_MIGRATIONS: list[tuple[str, Callable[[Connection], None]]] = [
    (
        "v0.2.1",
        lambda c: _ensure_column(
            c, "members", "left_team",
            "ALTER TABLE members ADD COLUMN left_team BOOLEAN NOT NULL DEFAULT 0",
        ),
    ),
    (
        "v0.2.2",
        lambda c: _ensure_column(
            c, "students", "left_team",
            "ALTER TABLE students ADD COLUMN left_team BOOLEAN NOT NULL DEFAULT 0",
        ),
    ),
    (
        "v0.3.1",
        lambda c: _ensure_column(
            c, "members", "graduated",
            "ALTER TABLE members ADD COLUMN graduated BOOLEAN NOT NULL DEFAULT 0",
        ),
    ),
    (
        "v0.3.2",
        lambda c: _ensure_column(
            c, "students", "graduated",
            "ALTER TABLE students ADD COLUMN graduated BOOLEAN NOT NULL DEFAULT 0",
        ),
    ),
    (
        "v0.3.3",
        lambda c: _ensure_column(
            c, "students", "grade",
            "ALTER TABLE students ADD COLUMN grade VARCHAR(50) NOT NULL DEFAULT '待确定'",
        ),
    ),
    (
        "v0.3.4",
        lambda c: _ensure_column(
            c, "teams", "last_upgrade_at",
            "ALTER TABLE teams ADD COLUMN last_upgrade_at DATETIME",
        ),
    ),
    ("v0.4.1", _migrate_grade_class),
    ("v0.6.1", _migrate_submission_unique),
    # v0.8.0：awards 表由 create_all 自动建立，这里仅登记版本，无需改旧表。
    ("v0.8.0", lambda c: None),
    # v0.9.0：奖项表新增竞赛活动/奖项 key、自定义名称、星级与展示名。
    ("v0.9.1", lambda c: _ensure_column(
        c, "awards", "activity",
        "ALTER TABLE awards ADD COLUMN activity VARCHAR(50) NOT NULL DEFAULT ''",
    )),
    ("v0.9.2", lambda c: _ensure_column(
        c, "awards", "award_key",
        "ALTER TABLE awards ADD COLUMN award_key VARCHAR(50) NOT NULL DEFAULT ''",
    )),
    ("v0.9.3", lambda c: _ensure_column(
        c, "awards", "custom_name",
        "ALTER TABLE awards ADD COLUMN custom_name VARCHAR(200) NOT NULL DEFAULT ''",
    )),
    ("v0.9.4", lambda c: _ensure_column(
        c, "awards", "custom_award",
        "ALTER TABLE awards ADD COLUMN custom_award VARCHAR(100) NOT NULL DEFAULT ''",
    )),
    ("v0.9.5", lambda c: _ensure_column(
        c, "awards", "award_label",
        "ALTER TABLE awards ADD COLUMN award_label VARCHAR(200) NOT NULL DEFAULT ''",
    )),
    ("v0.9.6", lambda c: _ensure_column(
        c, "awards", "stars",
        "ALTER TABLE awards ADD COLUMN stars INTEGER NOT NULL DEFAULT 1",
    )),
    # v0.9.7：洛谷官方公开赛自动记录表（由 Base.metadata.create_all 建表）
    ("v0.9.7", lambda c: None),
]


def _run_migrations(conn) -> None:
    """执行尚未执行过的迁移，并把版本号写入 schema_migrations。"""
    _ensure_schema_migrations(conn)
    applied = _applied_versions(conn)
    for version, migrate in _MIGRATIONS:
        if version in applied:
            continue
        migrate(conn)
        conn.execute(
            text("INSERT INTO schema_migrations (version) VALUES (:version)"),
            {"version": version},
        )


def _ensure_default_admin(conn) -> None:
    """首次启动时创建默认管理员（账号密码见 ADMIN_USERNAME / ADMIN_PASSWORD）。"""
    from .services.auth import ensure_default_admin

    ensure_default_admin(conn)


async def init_db() -> None:
    """建表 + 按版本执行尚未跑过的迁移 + 确保默认管理员存在。

    迁移版本记录在 schema_migrations 表，重复启动或跨版本升级都只会执行
    尚未执行过的版本；每个迁移本身也保持幂等。
    """
    from . import models  # noqa: F401 确保模型已注册

    async with engine.begin() as conn:
        await conn.run_sync(models.Base.metadata.create_all)
        await conn.run_sync(_run_migrations)
        # 默认管理员账号（仅首次创建，之后不再覆盖改过的密码）
        await conn.run_sync(_ensure_default_admin)
