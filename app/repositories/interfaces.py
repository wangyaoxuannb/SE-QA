# ── 文件说明 ────────────────────────────────────────────────
# 所在层：数据访问层（repository 仓库）：唯一能碰 MySQL / FAISS 的地方
# 干什么：仓库协议（依赖倒置的抽象面）。
# ────────────────────────────────────────────────────────────
"""【数据层】仓库协议（依赖倒置的抽象面）。

服务层只依赖本文件中的 Protocol；具体实现由 core.container 装配。
好处：换 FAISS 为 numpy、换 MySQL 为 PostgreSQL，服务层零改动。
"""

from __future__ import annotations

from typing import Any, Protocol

from app.models.orm.assessment import Assessment
from app.models.orm.chunk import Chunk
from app.models.orm.citation import Citation
from app.models.orm.document import Document
from app.models.orm.knowledge_unit import KnowledgeUnit
from app.models.orm.kg_edge import KgEdge
from app.models.orm.kg_node import KgNode
from app.models.orm.mastery import Mastery
from app.models.orm.message import Message
from app.models.orm.session import ChatSession
from app.models.orm.user import User
from app.models.vector.base import VectorHit


class UserRepositoryProtocol(Protocol):
    """用户仓库协议。"""

    def get(self, user_id: int) -> User | None:
        """按主键取用户。"""
        pass

    def get_by_username(self, username: str) -> User | None:
        """按登录名取用户。"""
        pass

    def add(self, user: User) -> User:
        """新增用户并返回带 id 的实体。"""
        pass


class DocumentRepositoryProtocol(Protocol):
    """文档仓库协议。"""

    def get(self, document_id: int) -> Document | None:
        """按主键取文档。"""
        pass

    def get_by_checksum(self, checksum: str) -> Document | None:
        """按 SHA-256 取文档（秒传去重）。"""
        pass

    def list_page(self, page: int, size: int, **filters: Any) -> tuple[list[Document], int]:
        """分页查询，返回 (列表, 总数)。"""
        pass

    def add(self, document: Document) -> Document:
        """新增文档。"""
        pass

    def update_status(self, document_id: int, status: str, error_msg: str | None = None) -> None:
        """更新解析状态与失败原因。"""
        pass

    def update_chunk_count(self, document_id: int, count: int) -> None:
        """回填切片数。"""
        pass

    def delete(self, document_id: int) -> None:
        """删除文档（依赖级联清理切片与引用）。"""
        pass


class KnowledgeUnitRepositoryProtocol(Protocol):
    """知识单元仓库协议。"""

    def get(self, unit_id: int) -> KnowledgeUnit | None:
        """按主键取单元。"""
        pass

    def get_many(self, unit_ids: list[int]) -> list[KnowledgeUnit]:
        """批量取单元。"""
        pass

    def list_by_document(self, document_id: int) -> list[KnowledgeUnit]:
        """按文档取全部单元（按 order_no 排序）。"""
        pass

    def list_by_state(self, state: str, page: int, size: int) -> tuple[list[KnowledgeUnit], int]:
        """按状态分页取（审核队列）。"""
        pass

    def list_published_by_course(self, course_id: str) -> list[KnowledgeUnit]:
        """取某课程所有已发布单元（检索过滤用）。"""
        pass

    def bulk_add(self, units: list[KnowledgeUnit]) -> list[KnowledgeUnit]:
        """批量写入候选单元。"""
        pass

    def bulk_update_state(self, unit_ids: list[int], target_state: str, **extra: Any) -> int:
        """批量迁移状态，返回影响行数。"""
        pass

    def update_basic(self, unit_id: int, **fields: Any) -> None:
        """人工修正标题/摘要等字段。"""
        pass


class ChunkRepositoryProtocol(Protocol):
    """切片仓库协议。"""

    def get_many(self, chunk_ids: list[int]) -> list[Chunk]:
        """按 id 批量取切片（检索命中后回表取原文）。"""
        pass

    def list_by_document(self, document_id: int) -> list[Chunk]:
        """按文档取切片。"""
        pass

    def bulk_add(self, chunks: list[Chunk]) -> list[Chunk]:
        """批量写入切片。"""
        pass

    def keyword_search(self, query: str, top_k: int, **filters: Any) -> list[tuple[Chunk, float]]:
        """关键词召回：MySQL FULLTEXT(ngram)，失败降级 LIKE + jieba 打分。"""
        pass

    def mark_indexed(self, chunk_ids: list[int]) -> None:
        """标记已进入向量索引。"""
        pass

    def delete_by_document(self, document_id: int) -> None:
        """删除某文档全部切片。"""
        pass


class SessionRepositoryProtocol(Protocol):
    """会话仓库协议。"""

    def create(self, user_id: int, title: str, course_id: str | None = None) -> ChatSession:
        """新建会话。"""
        pass

    def get(self, session_id: int) -> ChatSession | None:
        """按主键取会话。"""
        pass

    def list_by_user(self, user_id: int, page: int, size: int) -> tuple[list[ChatSession], int]:
        """分页取用户会话。"""
        pass

    def touch(self, session_id: int, incr_turn: bool = True) -> None:
        """更新活跃时间与轮次。"""
        pass

    def soft_delete(self, session_id: int) -> None:
        """软删除会话。"""
        pass


class MessageRepositoryProtocol(Protocol):
    """消息仓库协议。"""

    def add(self, message: Message) -> Message:
        """新增消息。"""
        pass

    def get(self, message_id: int) -> Message | None:
        """按主键取消息。"""
        pass

    def list_recent(self, session_id: int, turns: int) -> list[Message]:
        """取最近 N 轮消息（上下文窗口）。"""
        pass

    def list_page(self, session_id: int, page: int, size: int) -> tuple[list[Message], int]:
        """分页取历史消息。"""
        pass

    def set_feedback(self, message_id: int, value: int) -> None:
        """写入点赞/点踩。"""
        pass

    def update_status(self, message_id: int, status: str, **fields: Any) -> None:
        """更新生成状态、耗时、token 用量。"""
        pass


class CitationRepositoryProtocol(Protocol):
    """引用仓库协议。"""

    def bulk_add(self, citations: list[Citation]) -> list[Citation]:
        """批量写入引用。"""
        pass

    def list_by_message(self, message_id: int) -> list[Citation]:
        """按消息取引用（按 rank_no 排序）。"""
        pass

    def get(self, citation_id: int) -> Citation | None:
        """按主键取引用（原文跳转用）。"""
        pass


class KnowledgeGraphRepositoryProtocol(Protocol):
    """图谱仓库协议（MySQL 两表模拟 Neo4j）。"""

    def upsert_nodes(self, nodes: list[KgNode]) -> list[KgNode]:
        """按 (name, node_type) 幂等写入节点。"""
        pass

    def upsert_edges(self, edges: list[KgEdge]) -> int:
        """按 (source, target, relation) 幂等写入边。"""
        pass

    def get_node(self, node_id: int) -> KgNode | None:
        """按主键取节点。"""
        pass

    def get_node_by_unit(self, unit_id: int) -> KgNode | None:
        """按知识单元取对应节点。"""
        pass

    def neighbors(self, node_id: int, relation: str | None = None, hops: int = 1) -> list[KgNode]:
        """邻域查询（多跳用递归 CTE 或两次查询 + 内存邻接表）。"""
        pass

    def subgraph(self, document_id: int, limit: int) -> tuple[list[KgNode], list[KgEdge]]:
        """取某文档子图，供前端力导向图渲染。"""
        pass

    def search_by_name(self, keyword: str, limit: int = 10) -> list[KgNode]:
        """按名称模糊匹配（图谱路召回）。"""
        pass

    def refresh_degree(self, node_ids: list[int]) -> None:
        """重算并回写节点度数。"""
        pass


class AssessmentRepositoryProtocol(Protocol):
    """测评仓库协议。"""

    def add(self, assessment: Assessment) -> Assessment:
        """写入一条作答记录。"""
        pass

    def list_by_user(self, user_id: int, page: int, size: int) -> tuple[list[Assessment], int]:
        """分页取用户测评记录。"""
        pass

    def list_wrong(self, user_id: int, limit: int) -> list[Assessment]:
        """取错题（得分低于满分 60%）。"""
        pass

    def list_pending(self, limit: int) -> list[Assessment]:
        """取待批改的主观题。"""
        pass

    def update_grade(self, assessment_id: int, score: float, comment: str) -> None:
        """回填批改结果。"""
        pass


class MasteryRepositoryProtocol(Protocol):
    """掌握度仓库协议。"""

    def get(self, user_id: int, unit_id: int) -> Mastery | None:
        """取单条掌握度。"""
        pass

    def upsert(self, user_id: int, unit_id: int, value: float, attempts: int, correct: int) -> None:
        """写入或更新掌握度（指数滑动平均在服务层算）。"""
        pass

    def list_by_user(self, user_id: int, limit: int = 50) -> list[Mastery]:
        """取用户全部掌握度（看板与图谱着色）。"""
        pass

    def list_weak_by_course(self, course_id: str, limit: int) -> list[Mastery]:
        """取课程维度薄弱知识点（班级看板）。"""
        pass

    def list_weak_all(self, limit: int) -> list[Mastery]:
        """取全库掌握度最低的记录（教师未指定课程时的看板兜底）。"""
        pass


class VectorRepositoryProtocol(Protocol):
    """向量仓库协议：包装 VectorStore，负责 chunk_id 映射与持久化。"""

    def add(self, ids: list[int], vectors: list[list[float]]) -> None:
        """写入向量并落盘。"""
        pass

    def search(self, vector: list[float], top_k: int) -> list[VectorHit]:
        """相似检索。"""
        pass

    def remove(self, ids: list[int]) -> None:
        """删除向量。"""
        pass

    def persist(self) -> None:
        """主动落盘。"""
        pass

    def load(self) -> None:
        """启动时加载索引。"""
        pass

    def rebuild(self, ids: list[int], vectors: list[list[float]]) -> None:
        """全量重建并切换。"""
        pass

    def count(self) -> int:
        """向量总数。"""
        pass

    def backend_name(self) -> str:
        """当前后端名称，写日志与健康检查。"""
        pass
