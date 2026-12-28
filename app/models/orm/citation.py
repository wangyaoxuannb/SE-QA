# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（数据库表对应的 Python 类）
# 干什么：citations 引用表。
# ────────────────────────────────────────────────────────────
"""【模型层-ORM】citations 引用表。

注意：本表只有 created_at，没有 updated_at，故不继承 TimestampMixin。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, Numeric, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.orm.base import Base


class Citation(Base):
    """答案角标 → 片段 → 知识单元的追溯链；定位信息冗余存储以避免多表关联。"""

    __tablename__ = "citations"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    message_id: Mapped[int] = mapped_column(nullable=False)
    chunk_id: Mapped[int] = mapped_column(nullable=False)
    knowledge_unit_id: Mapped[int | None] = mapped_column(nullable=True)
    document_id: Mapped[int] = mapped_column(nullable=False)
    rank_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1, comment="展示角标序号")
    score: Mapped[float] = mapped_column(Numeric(6, 4), nullable=False, default=0)
    quote: Mapped[str | None] = mapped_column(String(500), nullable=True)
    page_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    anchor: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), comment="创建时间"
    )

    def locate(self) -> dict:
        """返回前端跳转原文所需的最小定位信息（只读，不查库）。"""
        return {
            "document_id": self.document_id,
            "page_no": self.page_no,
            "anchor": self.anchor,
            "knowledge_unit_id": self.knowledge_unit_id,
        }
