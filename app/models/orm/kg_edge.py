# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（数据库表对应的 Python 类）
# 干什么：kg_edges 图谱关系边（Neo4j 简化替代）。
# ────────────────────────────────────────────────────────────
"""【模型层-ORM】kg_edges 图谱关系边（Neo4j 简化替代）。

注意：本表只有 created_at，没有 updated_at。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Numeric, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.enums import RelationType
from app.models.orm.base import Base, enum_column


class KgEdge(Base):
    """有向关系边；同一三元组唯一。"""

    __tablename__ = "kg_edges"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    source_id: Mapped[int] = mapped_column(nullable=False)
    target_id: Mapped[int] = mapped_column(nullable=False)
    relation: Mapped[str] = mapped_column(
        enum_column(RelationType), nullable=False, default=RelationType.RELATED
    )
    weight: Mapped[float] = mapped_column(Numeric(4, 2), nullable=False, default=1.0)
    evidence: Mapped[str | None] = mapped_column(String(300), nullable=True)
    chunk_id: Mapped[int | None] = mapped_column(nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), comment="创建时间"
    )
