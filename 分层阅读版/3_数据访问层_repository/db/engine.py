# ── 文件说明 ────────────────────────────────────────────────
# 所在层：数据访问层（数据库底座）：引擎、会话、建表 SQL
# 干什么：SQLAlchemy 引擎与会话工厂。
# ────────────────────────────────────────────────────────────
"""【数据层】SQLAlchemy 引擎与会话工厂。

驱动说明（重要）：
    config.yaml 中的连接串固定为 `mysql+pymysql://...`，
    SQLAlchemy 底层实际调用的就是 **PyMySQL** 驱动，
    因此本项目满足「MySQL 使用 pymysql」的约束；
    同时由 SQLAlchemy 统一负责连接池、事务与异常归一化，
    避免在 13 个仓库里各写一套 conn/cursor/commit/rollback。

事务约定：
    - 一个 HTTP 请求一个 Session（get_db_session 负责开合）；
    - 仓库内写操作用 SAVEPOINT（begin_nested）保证局部原子性；
    - 最终 commit / rollback 由服务层控制，仓库不擅自提交整笔事务。
"""

from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy import create_engine

from app.core.config import DatabaseSection
from app.core.exceptions import AppError


def create_engine_from_config(config: DatabaseSection) -> Engine:
    """按配置创建引擎：连接池、pre_ping、echo、回收时间。

    :raises AppError: 连接串非法或驱动缺失（如未安装 PyMySQL）
    """
    try:
        engine = create_engine(
            config.url,
            echo=config.echo,
            pool_size=config.pool_size,
            max_overflow=config.max_overflow,
            pool_recycle=config.pool_recycle,
            pool_pre_ping=config.pool_pre_ping,
            future=True,
        )
        return engine
    except SQLAlchemyError as exc:
        # 驱动缺失 / URL 拼错都会走到这里，直接暴露给启动日志
        raise AppError("数据库引擎创建失败，请检查 database.url 与 PyMySQL 是否安装") from exc


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """创建会话工厂（expire_on_commit=False，便于提交后继续读取对象属性）。"""
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


def get_db_session(factory: sessionmaker[Session]) -> Iterator[Session]:
    """FastAPI 依赖：每请求一个 Session，正常提交、异常回滚、结束关闭。"""
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        # 任何未捕获异常都在这里回滚，避免脏事务占用连接
        session.rollback()
        raise
    finally:
        session.close()


def check_connection(engine: Engine) -> bool:
    """连通性自检：执行 SELECT 1，供 /health 使用。"""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except SQLAlchemyError:
        # 探活失败不抛异常，交由 /health 汇总为 degraded
        return False


def init_schema(engine: Engine, sql_file: str) -> None:
    """执行 001_schema.sql 建库建表（幂等）。

    :raises AppError: 脚本不存在或执行失败
    """
    try:
        with open(sql_file, encoding="utf-8") as fp:
            script = fp.read()
    except OSError as exc:
        raise AppError(f"建表脚本读取失败: {sql_file}") from exc

    # 逐条执行：按分号切分并跳过空语句与纯注释块
    statements = [s.strip() for s in script.split(";") if s.strip()]
    try:
        with engine.begin() as conn:
            for statement in statements:
                if statement.startswith("--"):
                    # 去掉行首注释后再判断是否有实际 SQL
                    body = "\n".join(
                        line for line in statement.splitlines() if not line.strip().startswith("--")
                    ).strip()
                    if not body:
                        continue
                    statement = body
                conn.execute(text(statement))
    except SQLAlchemyError as exc:
        raise AppError("建表失败，请检查 MySQL 版本（需 8.0）与账号权限") from exc
