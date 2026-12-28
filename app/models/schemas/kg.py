# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（接口出入参的 pydantic 模型）
# 干什么：知识图谱 DTO（供前端力导向图直接消费）。
# ────────────────────────────────────────────────────────────
"""【模型层-Schemas】知识图谱 DTO（供前端力导向图直接消费）。"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.models.enums import NodeType, RelationType


class KGNodeOut(BaseModel):
    """图谱节点。"""

    id: int
    name: str
    node_type: NodeType
    knowledge_unit_id: int | None = None
    degree: int = 0
    mastery: float | None = Field(default=None, description="当前用户掌握度，用于节点着色（Current user mastery, used for node coloring）")


class KGEdgeOut(BaseModel):
    """图谱边。"""

    source: int
    target: int
    relation: RelationType
    weight: float = 1.0


class SubGraphOut(BaseModel):
    """子图（nodes + edges），可直接喂 ECharts。"""

    nodes: list[KGNodeOut] = Field(default_factory=list)
    edges: list[KGEdgeOut] = Field(default_factory=list)


class NeighborQuery(BaseModel):
    """邻域查询参数。"""

    node_id: int
    relation: RelationType | None = None
    hops: int = Field(default=1, ge=1, le=3)
