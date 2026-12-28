# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（数据库表对应的 Python 类）
# 干什么：声明基类与公共列。
# ────────────────────────────────────────────────────────────
"""【模型层-ORM】声明基类与公共列。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Enum as SAEnum, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """所有 ORM 实体的基类。"""


class TimestampMixin:
    """公共时间戳列：created_at / updated_at 由应用层写入。"""

    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), comment="创建时间"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
        comment="更新时间",
    )


def enum_column(enum_cls, **kwargs):
    """【工具】枚举列工厂：存「中文值」而不是「成员名」。

    为什么需要它：
        SQLAlchemy 默认把枚举成员名（如 CANDIDATE）写进数据库，
        但建表 SQL 里定义的是 ENUM('候选','待审核',...)。
        MySQL 8 严格模式写 CANDIDATE 会直接报 1265 Data truncated。
    values_callable 让落库值取 enum.value（中文），与建表 SQL 保持一致。
    """
    return SAEnum(
        enum_cls,
        native_enum=False,  # 用 VARCHAR + CHECK，不建数据库原生 ENUM，改枚举值更方便
        values_callable=lambda e: [member.value for member in e],
        **kwargs,
    )
