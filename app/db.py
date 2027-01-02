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


def _migrate_uid_identity(conn) -> None:
    """v0.9.8：把"人"的数据统一挂到洛谷 uid。

    学生档案按团队建，同一 uid 可能有多份；奖项、学生账号、兴趣组成员
    都属于"人"，必须按 uid 归并，否则统计与更新会落到其中一份档案上。
    """
    _ensure_column(
        conn, "awards", "luogu_uid",
        "ALTER TABLE awards ADD COLUMN luogu_uid INTEGER NOT NULL DEFAULT 0",
    )
    _ensure_column(
        conn, "student_accounts", "luogu_uid",
        "ALTER TABLE student_accounts ADD COLUMN luogu_uid INTEGER NOT NULL DEFAULT 0",
    )
    _ensure_column(
        conn, "interest_group_members", "luogu_uid",
        "ALTER TABLE interest_group_members ADD COLUMN luogu_uid INTEGER NOT NULL DEFAULT 0",
    )
    for table in ("awards", "student_accounts", "interest_group_members"):
        conn.execute(
            text(
                f"UPDATE {table} SET luogu_uid = "
                f"(SELECT s.luogu_uid FROM students s WHERE s.id = {table}.student_id) "
                f"WHERE luogu_uid = 0"
            )
        )
        conn.execute(
            text(f"CREATE INDEX IF NOT EXISTS ix_{table}_luogu_uid ON {table} (luogu_uid)")
        )

    # 同一 uid 多个登录账号：保留最早账号，迁移会话后删除多余账号。
    accounts = conn.execute(
        text(
            "SELECT a.id, a.luogu_uid FROM student_accounts a "
            "WHERE a.luogu_uid > 0 ORDER BY a.id"
        )
    ).fetchall()
    keeper: dict[int, int] = {}
    for aid, uid in accounts:
        if uid in keeper:
            conn.execute(
                text("UPDATE student_sessions SET account_id = :k WHERE account_id = :a"),
                {"k": keeper[uid], "a": aid},
            )
            conn.execute(
                text("DELETE FROM student_accounts WHERE id = :a"), {"a": aid}
            )
        else:
            keeper[uid] = aid

    # 兴趣组同一 uid 只保留一条成员关系。
    seen_groups: set[tuple[int, int]] = set()
    members = conn.execute(
        text(
            "SELECT id, group_id, luogu_uid FROM interest_group_members "
            "WHERE luogu_uid > 0 ORDER BY id"
        )
    ).fetchall()
    for mid, gid, uid in members:
        key = (gid, uid)
        if key in seen_groups:
            conn.execute(
                text("DELETE FROM interest_group_members WHERE id = :m"), {"m": mid}
            )
        else:
            seen_groups.add(key)


def _migrate_luogu_award_uid(conn) -> None:
    """v0.9.9：公开赛记录唯一键由 (student_id, contest_id) 改为 (luogu_uid, contest_id)。

    同一 uid 在多个团队有档案时，旧结构会为同一场比赛存多条记录；
    重建表并按 uid+比赛去重（保留最好名次），避免重复计分与统计歧义。
    """
    row = conn.execute(
        text(
            "SELECT sql FROM sqlite_master WHERE type='table' "
            "AND name='luogu_contest_awards'"
        )
    ).fetchone()
    if not row or not row[0]:
        return
    sql = row[0]
    if "uq_luogu_contest_uid" in sql:
        return

    cols = (
        "id", "student_id", "luogu_uid", "contest_id", "contest_name",
        "division", "rank", "participant_count", "score", "contest_date",
        "level", "stars", "content_score", "created_at", "updated_at",
    )
    rows = conn.execute(
        text("SELECT " + ", ".join(cols) + " FROM luogu_contest_awards ORDER BY id")
    ).fetchall()
    best: dict[tuple[int, int], tuple] = {}
    for r in rows:
        d = dict(zip(cols, r))
        uid = int(d["luogu_uid"] or 0)
        cid = int(d["contest_id"] or 0)
        key = (uid, cid)
        cur = best.get(key)
        if cur is None:
            best[key] = r
            continue
        curd = dict(zip(cols, cur))
        cur_rank, cur_score = int(curd["rank"] or 0), int(curd["score"] or 0)
        new_rank, new_score = int(d["rank"] or 0), int(d["score"] or 0)
        new_better = (
            (new_rank > 0 and cur_rank <= 0)
            or (new_rank > 0 and cur_rank > 0 and new_rank < cur_rank)
            or (new_rank == cur_rank and new_score > cur_score)
        )
        if new_better:
            best[key] = r

    conn.execute(
        text(
            """
            CREATE TABLE luogu_contest_awards_new (
                id INTEGER NOT NULL,
                student_id INTEGER NOT NULL,
                luogu_uid INTEGER NOT NULL,
                contest_id INTEGER NOT NULL,
                contest_name VARCHAR(300) NOT NULL,
                division INTEGER NOT NULL,
                rank INTEGER NOT NULL,
                participant_count INTEGER NOT NULL,
                score INTEGER NOT NULL,
                contest_date VARCHAR(20) NOT NULL,
                level VARCHAR(20) NOT NULL,
                stars INTEGER NOT NULL,
                content_score INTEGER NOT NULL,
                created_at DATETIME NOT NULL,
                updated_at DATETIME NOT NULL,
                PRIMARY KEY (id),
                CONSTRAINT uq_luogu_contest_uid UNIQUE (luogu_uid, contest_id)
            )
            """
        )
    )
    placeholders = ", ".join(":" + c for c in cols)
    for r in best.values():
        conn.execute(
            text(
                "INSERT INTO luogu_contest_awards_new ("
                + ", ".join(cols)
                + ") VALUES (" + placeholders + ")"
            ),
            dict(zip(cols, r)),
        )
    conn.execute(text("DROP TABLE luogu_contest_awards"))
    conn.execute(
        text("ALTER TABLE luogu_contest_awards_new RENAME TO luogu_contest_awards")
    )
    for col in ("student_id", "luogu_uid", "contest_id", "level"):
        conn.execute(
            text(
                f"CREATE INDEX IF NOT EXISTS ix_luogu_contest_awards_{col} "
                f"ON luogu_contest_awards ({col})"
            )
        )


def _migrate_admin_isolation(conn) -> None:
    """v0.11.0：每个管理员绑定自己的洛谷凭证，团队/兴趣组归属管理员。

    - teams / interest_groups 增加 owner_admin_id，旧数据统一归最早的管理员；
    - 把旧版 .env 中的 COOKIE 与 LUOGU_TEAM_IDS 自动导入该管理员，兼容原部署；
    - 迁移后新建的管理员默认没有任何团队，只能添加其绑定洛谷账号有管理权限的团队。
    """
    from datetime import datetime

    from .config import LUOGU_CLIENT_ID, LUOGU_TEAM_IDS, LUOGU_UID

    _ensure_column(
        conn, "teams", "owner_admin_id",
        "ALTER TABLE teams ADD COLUMN owner_admin_id INTEGER",
    )
    _ensure_column(
        conn, "interest_groups", "owner_admin_id",
        "ALTER TABLE interest_groups ADD COLUMN owner_admin_id INTEGER",
    )
    row = conn.execute(text("SELECT id FROM admins ORDER BY id LIMIT 1")).fetchone()
    if not row:
        return
    admin_id = int(row[0])
    conn.execute(
        text("UPDATE teams SET owner_admin_id = :aid WHERE owner_admin_id IS NULL"),
        {"aid": admin_id},
    )
    conn.execute(
        text(
            "UPDATE interest_groups SET owner_admin_id = :aid "
            "WHERE owner_admin_id IS NULL"
        ),
        {"aid": admin_id},
    )

    now = datetime.utcnow()
    for tid in LUOGU_TEAM_IDS:
        exists = conn.execute(
            text("SELECT id FROM teams WHERE luogu_team_id = :tid"), {"tid": tid}
        ).fetchone()
        if exists:
            continue
        conn.execute(
            text(
                "INSERT INTO teams (luogu_team_id, name, description, "
                "owner_admin_id, created_at) VALUES (:tid, :name, :desc, :aid, :now)"
            ),
            {
                "tid": tid,
                "name": f"团队{tid}",
                "desc": "旧配置导入",
                "aid": admin_id,
                "now": now,
            },
        )

    if LUOGU_CLIENT_ID and LUOGU_UID:
        exists = conn.execute(
            text(
                "SELECT id FROM admin_luogu_credentials WHERE admin_id = :aid"
            ),
            {"aid": admin_id},
        ).fetchone()
        if not exists:
            luogu_uid = int(LUOGU_UID) if str(LUOGU_UID).strip().isdigit() else 0
            conn.execute(
                text(
                    "INSERT INTO admin_luogu_credentials (admin_id, client_id, "
                    "uid_cookie, luogu_uid, luogu_name, created_at, updated_at) "
                    "VALUES (:aid, :cid, :uid, :luid, :name, :now, :now)"
                ),
                {
                    "aid": admin_id,
                    "cid": LUOGU_CLIENT_ID,
                    "uid": str(LUOGU_UID),
                    "luid": luogu_uid,
                    "name": "",
                    "now": now,
                },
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


def _migrate_admin_roles(conn) -> None:
    """v0.12.0：管理员账号区分「内容管理员 / 系统管理员」。

    - admins 增加 role 列（默认 teacher 内容管理员）；
    - 原内容管理员账号 fatship 更名为 teacher；
    - 若库中还没有系统管理员，则创建（或提升）SYSADMIN_USERNAME（默认 admin），
      密码取 SYSADMIN_PASSWORD，未配置时随机生成并在启动日志打印一次。
    """
    import logging
    import secrets

    from . import config
    from .models import utcnow
    from .services.auth import hash_password

    logger = logging.getLogger(__name__)
    _ensure_column(
        conn, "admins", "role",
        "ALTER TABLE admins ADD COLUMN role VARCHAR(20) NOT NULL DEFAULT 'teacher'",
    )

    old = conn.execute(
        text("SELECT id FROM admins WHERE username = 'fatship'")
    ).fetchone()
    taken = conn.execute(
        text("SELECT id FROM admins WHERE username = 'teacher'")
    ).fetchone()
    if old and not taken:
        conn.execute(
            text("UPDATE admins SET username = 'teacher', role = 'teacher' WHERE id = :id"),
            {"id": int(old[0])},
        )
        logger.warning("管理员账号 fatship 已更名为 teacher（内容管理员）")

    sys_row = conn.execute(
        text("SELECT id FROM admins WHERE role = 'admin' LIMIT 1")
    ).fetchone()
    if sys_row:
        return

    uname = (config.SYSADMIN_USERNAME or "admin").strip().lower() or "admin"
    existing = conn.execute(
        text("SELECT id FROM admins WHERE lower(username) = :u"), {"u": uname}
    ).fetchone()
    if existing:
        conn.execute(
            text("UPDATE admins SET role = 'admin' WHERE id = :id"),
            {"id": int(existing[0])},
        )
        logger.warning("管理员账号 %s 已设为系统管理员", uname)
        return

    password = config.SYSADMIN_PASSWORD or secrets.token_urlsafe(9)
    password_hash, salt = hash_password(password)
    now = utcnow()
    conn.execute(
        text(
            "INSERT INTO admins (username, password_hash, salt, role, created_at, password_changed_at) "
            "VALUES (:u, :h, :s, 'admin', :t, :t)"
        ),
        {"u": uname, "h": password_hash, "s": salt, "t": now},
    )
    logger.warning(
        "已创建系统管理员账号 %s，初始密码：%s（请登录后立即修改；也可在 .env 用 SYSADMIN_USERNAME / SYSADMIN_PASSWORD 指定）",
        uname,
        password,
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
    # v0.9.8 / v0.9.9：以洛谷 uid 作为"人"的唯一标识，统一成果/账号/成员归属。
    ("v0.9.8", _migrate_uid_identity),
    ("v0.9.9", _migrate_luogu_award_uid),
    # v0.10.0：成员表增加洛谷官方累计通过题数与抓取时间。
    ("v0.10.0", lambda c: (
        _ensure_column(c, "members", "passed_problem_count",
                       "ALTER TABLE members ADD COLUMN passed_problem_count INTEGER NOT NULL DEFAULT 0"),
        _ensure_column(c, "members", "passed_synced_at",
                       "ALTER TABLE members ADD COLUMN passed_synced_at DATETIME"),
    )),
    # v0.11.0：管理员独立绑定洛谷凭证，团队/兴趣组归属管理员。
    ("v0.11.0", _migrate_admin_isolation),
    # v0.12.0：管理员账号区分内容管理员 / 系统管理员，fatship 更名 teacher，新建 admin。
    ("v0.12.0", _migrate_admin_roles),
    # v0.13.0：家长账号（parent_accounts / parent_sessions）由 create_all 自动建表。
    ("v0.13.0", lambda c: None),
    # v0.14.0：兴趣组排名历史快照表（group_rank_snapshots）由 create_all 自动建表。
    ("v0.14.0", lambda c: None),
    # v0.14.3：每日自动增量更新配置表（auto_sync_configs）由 create_all 自动建表。
    ("v0.14.3", lambda c: None),
    # v0.16.0：兴趣组活动与签到表（group_activities / activity_checkins）由 create_all 自动建表。
    ("v0.16.0", lambda c: None),
    (
        "v0.16.3",
        lambda c: _ensure_column(
            c, "students", "photo",
            "ALTER TABLE students ADD COLUMN photo VARCHAR(300) NOT NULL DEFAULT ''",
        ),
    ),
    (
        "v0.16.4",
        lambda c: (
            _ensure_column(
                c, "awards", "certificate_original",
                "ALTER TABLE awards ADD COLUMN certificate_original VARCHAR(200) NOT NULL DEFAULT ''",
            ),
            _ensure_column(
                c, "awards", "second_round_confirmed",
                "ALTER TABLE awards ADD COLUMN second_round_confirmed BOOLEAN NOT NULL DEFAULT 0",
            ),
            _ensure_column(
                c, "awards", "second_round_verified",
                "ALTER TABLE awards ADD COLUMN second_round_verified BOOLEAN NOT NULL DEFAULT 0",
            ),
        ),
    ),
    (
        "v0.16.6",
        lambda c: _ensure_column(
            c, "contests", "scoreboard_synced_at",
            "ALTER TABLE contests ADD COLUMN scoreboard_synced_at DATETIME",
        ),
    ),
    # v0.17.0：团队管理内容（local_problems / local_problem_teams /
    # problem_test_data / teaching_courses / course_resources /
    # standalone_resources）由 create_all 自动建表，均按 owner_admin_id 归属管理员。
    ("v0.17.0", lambda c: None),
    # v0.17.1：测试点配置（时间/空间/子任务/分值），对齐洛谷「数据设置」页
    ("v0.17.1", lambda c: (
        _ensure_column(c, "problem_test_data", "time_limit_ms",
            "ALTER TABLE problem_test_data ADD COLUMN time_limit_ms INTEGER NOT NULL DEFAULT 1000"),
        _ensure_column(c, "problem_test_data", "memory_limit_mb",
            "ALTER TABLE problem_test_data ADD COLUMN memory_limit_mb INTEGER NOT NULL DEFAULT 256"),
        _ensure_column(c, "problem_test_data", "subtask_id",
            "ALTER TABLE problem_test_data ADD COLUMN subtask_id INTEGER NOT NULL DEFAULT 0"),
        _ensure_column(c, "problem_test_data", "score",
            "ALTER TABLE problem_test_data ADD COLUMN score INTEGER NOT NULL DEFAULT 10"),
    )),
    # v0.18.0：洛谷「入门与面试」公开题库本地缓存（luogu_bank_tags /
    # luogu_bank_problems / luogu_bank_problem_tags / luogu_bank_meta）
    # 由 create_all 自动建表，用于算法分类检索与按难度/标签推荐题目。
    ("v0.18.0", lambda c: None),
    # v0.20.0：活动月历、家长请假 30 分钟截止、按开始时间自动签到、矩阵统计区间
    # 全部复用既有字段与时间计算，无表结构变更。
    ("v0.20.0", lambda c: None),
    # v0.20.1：归档题目多版本代码表 problem_archive_codes，由 create_all 自动建表。
    ("v0.20.1", lambda c: None),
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
        # 默认管理员账号（仅首次创建，之后不再覆盖改过的密码）；
        # 需在迁移前确保管理员存在，v0.11.0 迁移把旧团队/凭证归入最早管理员。
        await conn.run_sync(_ensure_default_admin)
        await conn.run_sync(_run_migrations)
