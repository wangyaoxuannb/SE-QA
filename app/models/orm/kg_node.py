# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（数据库表对应的 Python 类）
# 干什么：kg_nodes 图谱节点（Neo4j 简化替代）。
# ────────────────────────────────────────────────────────────
"""【模型层-ORM】kg_nodes 图谱节点（Neo4j 简化替代）。

注意：本表只有 created_at，没有 updated_at。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, JSON, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.enums import NodeType
from app.models.orm.base import Base, enum_column


class KgNode(Base):
    """课程图谱节点；degree 冗余存储，供前端控制节点大小。"""

    __tablename__ = "kg_nodes"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    node_type: Mapped[str] = mapped_column(
        enum_column(NodeType), nullable=False, default=NodeType.UNIT
    )
    document_id: Mapped[int | None] = mapped_column(nullable=True)
    knowledge_unit_id: Mapped[int | None] = mapped_column(nullable=True)
    props: Mapped[dict | None] = mapped_column(JSON, nullable=True, comment="别名/定义/页码/重要度")
    degree: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), comment="创建时间"
    )
