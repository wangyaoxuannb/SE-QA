# ── 文件说明 ────────────────────────────────────────────────
# 所在层：应用层（controller 路由）：只做参数校验、调 service、包装返回值
# 干什么：知识图谱查询：节点、邻域、子图（供前端力导向图）。
# ────────────────────────────────────────────────────────────
"""【应用层】知识图谱查询：节点、邻域、子图（供前端力导向图）。

图谱用 MySQL 的 kg_nodes / kg_edges 两张表模拟，不引 Neo4j：
一跳邻域就是一次 self-join，两跳以上用仓库的递归展开，万级节点内够用。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from app.api.deps import current_user, ensure_roles, unit_of_work
from app.core.exceptions import NotFoundError
from app.core.logging import get_logger
from app.models.enums import NodeType, RelationType, UserRole
from app.models.schemas.common import ApiResponse
from app.models.schemas.kg import KGEdgeOut, KGNodeOut, NeighborQuery, SubGraphOut
from app.models.schemas.kg import KGNodeOut as _NodeOut

router = APIRouter(prefix="/kg", tags=["知识图谱（Knowledge Graph）"])
logger = get_logger("api.kg")


@router.get("/nodes/{node_id}", response_model=ApiResponse[KGNodeOut], summary="节点详情（Node Detail）")
def get_node(node_id: int) -> ApiResponse[KGNodeOut]:
    """返回节点属性与度数。"""
    user = current_user()
    with unit_of_work() as (container, session):
        node = container.kg_repo(session).get_node(node_id)
        if node is None:
            raise NotFoundError(f"图谱节点不存在（KG node not found）: {node_id}")
        mastery_map = _mastery_map(container, session, int(user.id))
        return ApiResponse(data=_to_node_out(node, mastery_map))


@router.get("/neighbors", response_model=ApiResponse[list[KGNodeOut]], summary="邻域查询（Neighbor Query）")
def neighbors(
    node_id: int,
    relation: RelationType | None = None,
    hops: int = Query(default=1, ge=1, le=3),
) -> ApiResponse[list[KGNodeOut]]:
    """返回邻域节点，支持限定关系与跳数。"""
    user = current_user()
    with unit_of_work() as (container, session):
        repo = container.kg_repo(session)
        if repo.get_node(node_id) is None:
            raise NotFoundError(f"图谱节点不存在（KG node not found）: {node_id}")
        relation_value = relation.value if relation is not None else None
        nodes = repo.neighbors(node_id, relation_value, hops)
        mastery_map = _mastery_map(container, session, int(user.id))
        return ApiResponse(data=[_to_node_out(node, mastery_map) for node in nodes])


@router.get("/subgraph", response_model=ApiResponse[SubGraphOut], summary="子图（Subgraph）")
def subgraph(
    document_id: int | None = None,
    course_id: str | None = None,
    limit: int = Query(default=200, ge=1, le=1000),
) -> ApiResponse[SubGraphOut]:
    """返回 nodes + edges，可直接喂 ECharts 力导向图。"""
    user = current_user()
    with unit_of_work() as (container, session):
        repo = container.kg_repo(session)
        mastery_map = _mastery_map(container, session, int(user.id))

        if document_id is not None:
            nodes, edges = repo.subgraph(document_id, limit)
        else:
            # 课程维度：先用「已发布单元」确定允许范围，再按单元逐个取子图并合并。
            # 原型不做全库大图（低配机器渲染不动），前端按文档/章节懒加载。
            nodes, edges = _aggregate_by_course(container, session, course_id, limit)

        node_ids = {int(node.id) for node in nodes}
        return ApiResponse(
            data=SubGraphOut(
                nodes=[_to_node_out(node, mastery_map) for node in nodes],
                edges=[
                    _to_edge_out(edge)
                    for edge in edges
                    # 只保留两端都在本次返回集合里的边，避免前端画悬空线
                    if int(edge.source_id) in node_ids and int(edge.target_id) in node_ids
                ],
            )
        )


@router.post("/build", response_model=ApiResponse[dict], summary="重建图谱（Rebuild Graph）")
def build_graph(document_id: int) -> ApiResponse[dict]:
    """从知识单元重建该文档的图谱（教师操作）。"""
    ensure_roles(current_user(), [UserRole.TEACHER, UserRole.ADMIN])
    with unit_of_work() as (container, session):
        service = container.knowledge_build_service(session)
        nodes, edges = service.build_graph(document_id)
        return ApiResponse(data={"document_id": document_id, "nodes": int(nodes), "edges": int(edges)})


def _aggregate_by_course(container: Any, session: Any, course_id: str | None, limit: int) -> tuple[list[Any], list[Any]]:
    """课程维度子图：按已发布单元所属文档逐个取子图后合并去重。"""
    if not course_id:
        # 不传课程：退回「最近上传的一份文档」，保证接口永远有东西可画
        documents, _ = container.document_repo(session).list_page(1, 1)
        if not documents:
            return [], []
        return container.kg_repo(session).subgraph(int(documents[0].id), limit)

    units = container.knowledge_unit_repo(session).list_published_by_course(course_id)
    document_ids = sorted({int(unit.document_id) for unit in units})
    repo = container.kg_repo(session)
    nodes: dict[int, Any] = {}
    edges: dict[int, Any] = {}
    for document_id in document_ids:
        sub_nodes, sub_edges = repo.subgraph(document_id, limit)
        for node in sub_nodes:
            nodes.setdefault(int(node.id), node)
        for edge in sub_edges:
            edges.setdefault(int(edge.id), edge)
        if len(nodes) >= limit:
            break
    return list(nodes.values())[:limit], list(edges.values())


def _mastery_map(container: Any, session: Any, user_id: int) -> dict[int, float]:
    """取用户掌握度：key 是 knowledge_unit_id，用于节点着色。"""
    try:
        records = container.mastery_repo(session).list_by_user(user_id, limit=500)
    except Exception as exc:
        # 图谱着色是锦上添花，查失败不该让整个图打不开
        logger.warning("读取掌握度失败（图谱着色降级）: %s", exc)
        return {}
    return {int(item.knowledge_unit_id): float(item.value or 0.0) for item in records}


def _to_node_out(node: Any, mastery_map: dict[int, float]) -> _NodeOut:
    """ORM KgNode → KGNodeOut。"""
    raw_type = str(getattr(node.node_type, "value", node.node_type) or "")
    try:
        node_type = NodeType(raw_type)
    except ValueError:
        node_type = NodeType.UNIT
    unit_id = getattr(node, "knowledge_unit_id", None)
    return _NodeOut(
        id=int(node.id),
        name=str(node.name or ""),
        node_type=node_type,
        knowledge_unit_id=unit_id,
        degree=int(getattr(node, "degree", 0) or 0),
        mastery=mastery_map.get(int(unit_id)) if unit_id else None,
    )


def _to_edge_out(edge: Any) -> KGEdgeOut:
    """ORM KgEdge → KGEdgeOut。"""
    raw = str(getattr(edge.relation, "value", edge.relation) or "")
    try:
        relation = RelationType(raw)
    except ValueError:
        relation = RelationType.RELATED
    return KGEdgeOut(
        source=int(edge.source_id),
        target=int(edge.target_id),
        relation=relation,
        weight=float(getattr(edge, "weight", 1.0) or 1.0),
    )
