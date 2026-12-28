# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（数据库表对应的 Python 类）
# 干什么：mastery 掌握度表（user_id + knowledge_unit_id 联合主键）。
# ────────────────────────────────────────────────────────────
"""【模型层-ORM】mastery 掌握度表（user_id + knowledge_unit_id 联合主键）。

注意：本表只有 updated_at，没有 created_at。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Numeric, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.orm.base import Base


class Mastery(Base):
    """掌握度估计值，按指数滑动平均（α=0.3）更新。"""

    __tablename__ = "mastery"

    user_id: Mapped[int] = mapped_column(primary_key=True)
    knowledge_unit_id: Mapped[int] = mapped_column(primary_key=True)
    value: Mapped[float] = mapped_column(Numeric(4, 3), nullable=False, default=0)
    attempts: Mapped[int] = mapped_column(nullable=False, default=0)
    correct: Mapped[int] = mapped_column(nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
        comment="最近更新时间",
    )

    def is_weak(self, threshold: float = 0.5) -> bool:
        """是否属于薄弱知识点（学情看板与错题本使用）。"""
        return float(self.value or 0) < threshold
