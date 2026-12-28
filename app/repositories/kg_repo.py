# ── 文件说明 ────────────────────────────────────────────────
# 所在层：数据访问层（repository 仓库）：唯一能碰 MySQL / FAISS 的地方
# 干什么：图谱仓库：kg_nodes / kg_edges 两表模拟 Neo4j。
# ────────────────────────────────────────────────────────────
"""【数据层】图谱仓库：kg_nodes / kg_edges 两表模拟 Neo4j。

为什么不用 Neo4j：
    首版图谱规模约 300~400 个知识单元、上千条边，两表 + 递归 CTE 完全够用，
    少一个中间件就少一处运维与许可问题（DC-03 的简化落地）。

多跳实现：
    MySQL 8.0 的 WITH RECURSIVE 直接在库里扩散，
    比「查两次 + Python 内存 BFS」更省内存，也避免把邻接表搬来搬去；
    depth 上限由 kg.max_hops 控制（接口层再夹一层 1~3 的硬限制）。
"""

from __future__ import annotations

from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.exceptions import AppError
from app.models.enums import RelationType
from app.models.orm.kg_edge import KgEdge
from app.models.orm.kg_node import KgNode
from app.repositories.base import BaseRepository


class KnowledgeGraphRepository(BaseRepository[KgNode]):
    """图谱仓储。"""

    def __init__(self, session: Session) -> None:
        """绑定 kg_nodes 表（边表通过独立语句访问）。"""
        super().__init__(session, KgNode)

    def upsert_nodes(self, nodes: list[KgNode]) -> list[KgNode]:
        """按 (name, node_type) 幂等写入，返回最终落库的节点（含 id）。

        逐条 SELECT → 有则更新 props/degree，无则 INSERT。
        为什么不批量 INSERT ... ON DUPLICATE KEY：
        批量语法拿不回「已存在那行」的 id，而后续建边必须用到 id；
        节点规模只有几百个，逐条处理换来的是确定的正确性。
        """
        if not nodes:
            return []
        saved: list[KgNode] = []
        try:
            with self._session.begin_nested():
                for node in nodes:
                    stmt = (
                        select(KgNode)
                        .where(KgNode.name == node.name, KgNode.node_type == node.node_type)
                        .limit(1)
                    )
                    existing = self._session.scalars(stmt).first()
                    if existing is not None:
                        # 已存在：只补业务字段，不覆盖 id/created_at
                        if node.props is not None:
                            existing.props = node.props
                        if node.document_id is not None:
                            existing.document_id = node.document_id
                        if node.knowledge_unit_id is not None:
                            existing.knowledge_unit_id = node.knowledge_unit_id
                        saved.append(existing)
                    else:
                        self._session.add(node)
                        self._session.flush()
                        saved.append(node)
            return saved
        except IntegrityError as exc:
            raise AppError("写入图谱节点触发唯一键冲突（并发写入同名节点）") from exc
        except SQLAlchemyError as exc:
            raise AppError("写入图谱节点失败") from exc

    def upsert_edges(self, edges: list[KgEdge]) -> int:
        """按三元组幂等写入边，返回新增条数（已存在的不重复计数）。"""
        if not edges:
            return 0
        created = 0
        # 同一批里可能有重复三元组（例如同名知识单元把两条相邻关系连成同一对），
        # 会话是 autoflush=False，循环内的 select 看不到本批刚 add 的边，
        # 所以在内存里先按三元组去重，否则 flush 时会撞 uk_kg_edges_triple 唯一键。
        seen: set[tuple[int, int, str]] = set()
        try:
            with self._session.begin_nested():
                for edge in edges:
                    key = (int(edge.source_id), int(edge.target_id), str(edge.relation))
                    if key in seen:
                        continue
                    seen.add(key)
                    stmt = (
                        select(KgEdge.id)
                        .where(
                            KgEdge.source_id == edge.source_id,
                            KgEdge.target_id == edge.target_id,
                            KgEdge.relation == edge.relation,
                        )
                        .limit(1)
                    )
                    if self._session.scalars(stmt).first() is not None:
                        continue
                    self._session.add(edge)
                    created += 1
                self._session.flush()
            return created
        except IntegrityError as exc:
            raise AppError("写入图谱关系触发唯一键冲突") from exc
        except SQLAlchemyError as exc:
            raise AppError("写入图谱关系失败") from exc

    def get_node_by_unit(self, unit_id: int) -> KgNode | None:
        """按知识单元反查节点（单元详情页与图谱联动）。"""
        try:
            stmt = select(KgNode).where(KgNode.knowledge_unit_id == unit_id).limit(1)
            return self._session.scalars(stmt).first()
        except SQLAlchemyError as exc:
            raise AppError("按知识单元查询图谱节点失败") from exc

    def neighbors(self, node_id: int, relation: str | None = None, hops: int = 1) -> list[KgNode]:
        """邻域节点（可限定关系类型与跳数）。

        SQL 说明：
        - `:rel IS NULL OR relation = :rel` 让「限定关系」与「不限关系」共用一条语句；
        - UNION（去重）本身抑制了环路导致的无限递归，depth 再兜一层上限；
        - 结果不含起点自身（起点由调用方自己知道）。
        """
        try:
            depth = max(1, min(int(hops), 3))
            sql = text(
                "WITH RECURSIVE nb(id, depth) AS ( "
                "  SELECT e.target_id, 1 FROM kg_edges e "
                "   WHERE e.source_id = :node_id AND (:rel IS NULL OR e.relation = :rel) "
                "  UNION "
                "  SELECT e2.target_id, nb.depth + 1 FROM kg_edges e2 "
                "    JOIN nb ON e2.source_id = nb.id "
                "   WHERE nb.depth < :depth AND (:rel IS NULL OR e2.relation = :rel) "
                ") "
                "SELECT n.id FROM kg_nodes n JOIN nb ON n.id = nb.id "
                "GROUP BY n.id ORDER BY MIN(nb.depth) ASC"
            )
            rows = self._session.execute(
                sql, {"node_id": node_id, "rel": relation, "depth": depth}
            ).all()
            ids = [int(row.id) for row in rows]
            return self.get_many(ids)
        except SQLAlchemyError as exc:
            raise AppError("图谱邻域查询失败") from exc

    def subgraph(self, document_id: int, limit: int) -> tuple[list[KgNode], list[KgEdge]]:
        """取文档子图，供前端力导向图渲染。

        先按 limit 取节点，再只取「两端都在集合内」的边，
        避免出现指向未返回节点的悬空边（ECharts 会报错）。
        """
        try:
            max_nodes = max(1, int(limit))
            node_stmt = (
                select(KgNode)
                .where(KgNode.document_id == document_id)
                .order_by(KgNode.degree.desc(), KgNode.id.asc())
                .limit(max_nodes)
            )
            nodes = list(self._session.scalars(node_stmt).all())
            if not nodes:
                return [], []
            node_ids = [n.id for n in nodes]
            edge_stmt = (
                select(KgEdge)
                .where(KgEdge.source_id.in_(node_ids), KgEdge.target_id.in_(node_ids))
                .order_by(KgEdge.weight.desc(), KgEdge.id.asc())
            )
            edges = list(self._session.scalars(edge_stmt).all())
            return nodes, edges
        except SQLAlchemyError as exc:
            raise AppError("查询文档子图失败") from exc

    def search_by_name(self, keyword: str, limit: int = 10) -> list[KgNode]:
        """名称模糊匹配（图谱路召回的入口）。

        用 LIKE 而非全文索引：节点名都很短，前缀/包含匹配的召回精度更高，
        而且能命中「用例图」这类专业词在名称中间出现的情况。
        """
        try:
            if not keyword or not keyword.strip():
                return []
            pattern = f"%{keyword.strip()}%"
            stmt = (
                select(KgNode)
                .where(KgNode.name.like(pattern))
                .order_by(KgNode.degree.desc(), KgNode.id.asc())
                .limit(max(1, limit))
            )
            return list(self._session.scalars(stmt).all())
        except SQLAlchemyError as exc:
            raise AppError("按名称检索图谱节点失败") from exc

    def refresh_degree(self, node_ids: list[int]) -> None:
        """重算度数并回写。

        相关性更新后统一刷新，前端按 degree 控制节点大小才不会失真。
        逐条 UPDATE 是因为 MySQL 不允许在 UPDATE 的子查询里引用被更新表本身，
        逐条写成相关子查询反而是最直白的合法写法。
        """
        if not node_ids:
            return
        try:
            with self._session.begin_nested():
                sql = text(
                    "UPDATE kg_nodes n SET degree = ("
                    "  SELECT COUNT(*) FROM kg_edges e "
                    "   WHERE e.source_id = n.id OR e.target_id = n.id"
                    ") WHERE n.id = :nid"
                )
                for node_id in node_ids:
                    self._session.execute(sql, {"nid": node_id})
                self._session.flush()
        except SQLAlchemyError as exc:
            raise AppError("重算图谱节点度数失败") from exc

    def list_edges_by_source(self, node_id: int) -> list[KgEdge]:
        """取某节点的出边（「包含」「先修」等有向关系按方向读取）。"""
        try:
            stmt = (
                select(KgEdge)
                .where(KgEdge.source_id == node_id)
                .order_by(KgEdge.weight.desc(), KgEdge.id.asc())
            )
            return list(self._session.scalars(stmt).all())
        except SQLAlchemyError as exc:
            raise AppError("查询节点出边失败") from exc

    def delete_by_document(self, document_id: int) -> None:
        """删除某文档的全部节点与边。

        顺序不能反：先删边（它引用节点 id），再删节点，
        否则外键约束会拒绝删除（虽然我们逻辑上不建约束，但真实库里建了也不该报错）。
        """
        try:
            with self._session.begin_nested():
                node_ids_stmt = select(KgNode.id).where(KgNode.document_id == document_id)
                self._session.execute(
                    delete(KgEdge).where(
                        KgEdge.source_id.in_(node_ids_stmt) | KgEdge.target_id.in_(node_ids_stmt)
                    )
                )
                self._session.execute(delete(KgNode).where(KgNode.document_id == document_id))
                self._session.flush()
        except SQLAlchemyError as exc:
            raise AppError("删除文档图谱数据失败") from exc
