# ── 文件说明 ────────────────────────────────────────────────
# 所在层：运维脚本（建库、灌数据、建索引、评测）
# 干什么：建库建表脚本（幂等）。
# ────────────────────────────────────────────────────────────
"""建库建表脚本（幂等）。

用法：python scripts/init_db.py
行为：读取 config.yaml → 连接 MySQL → 执行 app/db/sql/001_schema.sql → 创建默认管理员。

注意：建库语句需要不带库名的连接，因此这里先连到服务器根（去掉 URL 里的库名）
执行 CREATE DATABASE，再连目标库跑建表脚本。
"""

from __future__ import annotations

import sys
from pathlib import Path

# 允许 `python scripts/init_db.py` 直接运行（把项目根加入 sys.path）
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.engine import Engine  # noqa: E402

from app.core.config import get_config  # noqa: E402
from app.core.logging import get_logger, setup_logging  # noqa: E402
from app.db.engine import create_engine_from_config, create_session_factory, init_schema  # noqa: E402

logger = get_logger("scripts.init_db")

SCHEMA_FILE = ROOT / "app" / "db" / "sql" / "001_schema.sql"


def main() -> int:
    """入口：返回 0 表示成功。"""
    config = get_config()
    setup_logging(config)

    if not SCHEMA_FILE.exists():
        print(f"建表脚本不存在：{SCHEMA_FILE}")
        return 1

    database_url = str(config.database.url)
    try:
        _ensure_database(database_url)
    except Exception as exc:
        print(f"创建数据库失败：{exc}")
        print("请确认 MySQL 已启动、账号有 CREATE 权限，且 database.url 中的主机/端口正确")
        return 1

    try:
        engine = create_engine_from_config(config.database)
        init_schema(engine, str(SCHEMA_FILE))
        logger.info("建表完成 %s", SCHEMA_FILE.name)
    except Exception as exc:
        print(f"建表失败：{exc}")
        return 1

    try:
        create_admin_if_absent()
    except Exception as exc:
        # 管理员创建失败不回滚建表结果：表在，人可以手动补账号
        print(f"默认管理员创建失败（可忽略，稍后手动注册）：{exc}")
        return 0

    print("初始化完成。默认管理员：admin / admin123（首次登录后请立即改密码）")
    return 0


def create_admin_if_absent(username: str = "admin", password: str = "admin123") -> None:
    """创建默认管理员账号（已存在则跳过）。"""
    from app.core.security import hash_password
    from app.models.enums import UserRole
    from app.models.orm.user import User
    from app.repositories.user_repo import UserRepository

    config = get_config()
    engine = create_engine_from_config(config.database)
    factory = create_session_factory(engine)
    session = factory()
    try:
        repo = UserRepository(session)
        if repo.get_by_username(username) is not None:
            logger.info("管理员已存在，跳过创建 username=%s", username)
            return
        repo.add(
            User(
                username=username,
                password_hash=hash_password(password),
                display_name="系统管理员",
                role=UserRole.ADMIN.value,
                is_active=True,
            )
        )
        session.commit()
        logger.info("默认管理员已创建 username=%s", username)
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
        engine.dispose()


def _ensure_database(database_url: str) -> None:
    """连到服务器根创建目标库（CREATE DATABASE IF NOT EXISTS）。"""
    # 形如 mysql+pymysql://user:pwd@host:3306/seqa?charset=utf8mb4
    base, _, query = database_url.partition("?")
    prefix, _, db_part = base.rpartition("/")
    if not db_part:
        raise RuntimeError("database.url 里没有库名")
    db_name = db_part.strip()
    if not db_name.replace("_", "").isalnum():
        # 库名会拼进 SQL，必须严格校验，避免注入
        raise RuntimeError(f"库名不合法：{db_name}")

    server_url = prefix + ("?" + query if query else "")
    engine: Engine = create_engine(server_url, future=True)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    f"CREATE DATABASE IF NOT EXISTS `{db_name}` "
                    "DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci"
                )
            )
        logger.info("数据库已就绪 %s", db_name)
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
