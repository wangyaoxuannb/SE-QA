# ── 文件说明 ────────────────────────────────────────────────
# 所在层：数据访问层（repository 仓库）：唯一能碰 MySQL / FAISS 的地方
# 干什么：切片仓库：chunks 表，同时是「切片 ↔ 向量」一致性的唯一收口点。
# ────────────────────────────────────────────────────────────
"""【数据层】切片仓库：chunks 表，同时是「切片 ↔ 向量」一致性的唯一收口点。

两条职责：
1. 切片自身的读写与关键词召回；
2. 向量侧与数据库侧的一致性维护（vector_id 回填、is_indexed 标记、删除时清理）。
   说明：FAISS 的底层 API 在 app/models/vector/faiss_store.py，
   由 VectorRepository 封装成 add/search/remove；本仓库负责「切片记录」与
   向量 id 的对应关系，服务层只需调用本仓库，不必同时关心两边。

关键词召回的两条路径都在本类内部收敛：
- 首选 MySQL 8.0 的 `FULLTEXT ... WITH PARSER ngram`（原生中文分词，无需额外进程）；
- 索引缺失或引擎不支持时，降级为 LIKE + jieba 命中计数打分，保证功能不中断。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.exceptions import AppError, ConflictError
from app.models.orm.chunk import Chunk
from app.repositories.base import BaseRepository

try:  # 中文分词；未安装时降级为按空白/标点切分，保证模块可导入
    import jieba
except ImportError:  # pragma: no cover - 仅在依赖缺失时触发
    jieba = None  # type: ignore[assignment]


class ChunkRepository(BaseRepository[Chunk]):
    """切片仓储。"""

    def __init__(self, session: Session) -> None:
        """绑定 chunks 表。"""
        super().__init__(session, Chunk)

    def list_by_document(self, document_id: int) -> list[Chunk]:
        """按文档取切片，seq 升序（重建索引时按此顺序灌向量）。"""
        try:
            stmt = (
                select(Chunk)
                .where(Chunk.document_id == document_id)
                .order_by(Chunk.seq.asc(), Chunk.id.asc())
            )
            return list(self._session.scalars(stmt).all())
        except SQLAlchemyError as exc:
            raise AppError("按文档查询切片失败") from exc

    def bulk_add(self, chunks: list[Chunk]) -> list[Chunk]:
        """批量写入切片，返回带自增 id 的实体列表。

        补齐说明：ChunkRepositoryProtocol 声明了 bulk_add，但数据层实现里漏了这一条，
        服务层（knowledge_build_service.split_chunks）按协议调用会 AttributeError。
        行为与 BaseRepository.add_many 一致，单独列出是为了让协议与实现严格对齐。
        """
        if not chunks:
            return []
        try:
            with self._session.begin_nested():
                self._session.add_all(chunks)
                self._session.flush()
            return chunks
        except IntegrityError as exc:
            raise ConflictError("切片批量写入存在唯一键冲突") from exc
        except SQLAlchemyError as exc:
            raise AppError("批量写入切片失败") from exc

    def keyword_search(self, query: str, top_k: int, **filters: Any) -> list[tuple[Chunk, float]]:
        """关键词召回，返回 (切片, 相关性) 列表，按相关性降序。

        实现要点：
        - 先用 jieba 的搜索引擎模式切词，把「软件测试」这类复合词拆出细粒度词；
        - FULLTEXT 查询的 AGAINST 参数是一个空格分隔的词串，MySQL 会自行做 ngram 匹配；
        - 检索只回 id 与 score，再按 id 回表取整行，避免把 TEXT 大字段全量拉回；
        - LIKE 降级路径的分数 = 命中关键词数 / 关键词总数，量纲与 [0,1] 对齐，
          这样融合阶段无需再为两路分数做归一化。
        """
        limit = max(1, int(top_k))
        try:
            # ---------- 分词 ----------
            if jieba is not None:
                tokens = [w.strip() for w in jieba.cut_for_search(query) if w.strip()]
            else:
                tokens = [w.strip() for w in query.replace("，", " ").replace("。", " ").split() if w.strip()]
            if not tokens:
                return []
            keyword_expr = " ".join(tokens)

            # ---------- 首选：MySQL FULLTEXT（ngram） ----------
            hits: dict[int, float] = {}
            try:
                sql = text(
                    "SELECT id AS chunk_id, "
                    "MATCH(content) AGAINST(:kw IN NATURAL LANGUAGE MODE) AS score "
                    "FROM chunks "
                    "WHERE MATCH(content) AGAINST(:kw IN NATURAL LANGUAGE MODE) > 0 "
                    "ORDER BY score DESC LIMIT :lim"
                )
                rows = self._session.execute(sql, {"kw": keyword_expr, "lim": limit}).all()
                for row in rows:
                    hits[int(row.chunk_id)] = float(row.score)
            except SQLAlchemyError:
                # FULLTEXT 不可用（索引未建 / 引擎不支持 / 参数不兼容）→ 走 LIKE 降级
                hits = {}
                for token in tokens:
                    stmt = (
                        select(Chunk.id)
                        .where(Chunk.content.like(f"%{token}%"))
                        .limit(limit)
                    )
                    for chunk_id in self._session.scalars(stmt).all():
                        # 每命中一个关键词累加一分，最后统一除以关键词数
                        hits[int(chunk_id)] = hits.get(int(chunk_id), 0.0) + 1.0
                if hits:
                    total_tokens = float(len(tokens))
                    hits = {cid: score / total_tokens for cid, score in hits.items()}
                    # 截断到 limit，避免 LIKE 把整库相似片段都带回来
                    hits = dict(sorted(hits.items(), key=lambda kv: kv[1], reverse=True)[:limit])
                if not hits:
                    return []

            # ---------- 回表取整行（按分数顺序，get_many 保序） ----------
            ordered_ids = [cid for cid, _ in sorted(hits.items(), key=lambda kv: kv[1], reverse=True)]
            chunks = self.get_many(ordered_ids)

            # ---------- 附加过滤（文档、知识单元等层内条件） ----------
            result: list[tuple[Chunk, float]] = []
            for chunk in chunks:
                matched = True
                for key, value in filters.items():
                    if value is None:
                        continue
                    if hasattr(chunk, key) and getattr(chunk, key) != value:
                        matched = False
                        break
                if matched:
                    result.append((chunk, float(hits.get(chunk.id, 0.0))))
            return result
        except AppError:
            raise
        except SQLAlchemyError as exc:
            raise AppError("关键词召回失败") from exc

    def mark_indexed(self, chunk_ids: list[int]) -> None:
        """标记已写入向量索引。

        同时回填 vector_id = chunks.id：本项目约定「切片 id 即向量 id」，
        这样 FAISS 检索命中后可直接回表，不需要额外的映射表。
        """
        if not chunk_ids:
            return
        try:
            with self._session.begin_nested():
                self._session.execute(
                    update(Chunk)
                    .where(Chunk.id.in_(chunk_ids))
                    .values(is_indexed=True, vector_id=Chunk.id)
                )
                self._session.flush()
        except SQLAlchemyError as exc:
            raise AppError("回填切片索引标记失败") from exc

    def list_unindexed(self, limit: int = 500) -> list[Chunk]:
        """取未入索引的切片（增量构建索引用，分页拉取避免一次占满内存）。"""
        try:
            stmt = (
                select(Chunk)
                .where(Chunk.is_indexed.is_(False))
                .order_by(Chunk.id.asc())
                .limit(max(1, limit))
            )
            return list(self._session.scalars(stmt).all())
        except SQLAlchemyError as exc:
            raise AppError("查询未索引切片失败") from exc

    def list_for_index(self, document_id: int | None = None) -> list[Chunk]:
        """取全量待建索引切片（重建索引用；指定文档时只重建该文档）。

        全量重建时必须带上 document_id 过滤或整库拉取，
        因此这里不做 limit——“重建”本身就是一次受控的批量操作。
        """
        try:
            stmt = select(Chunk).order_by(Chunk.id.asc())
            if document_id is not None:
                stmt = stmt.where(Chunk.document_id == document_id)
            return list(self._session.scalars(stmt).all())
        except SQLAlchemyError as exc:
            raise AppError("查询待建索引切片失败") from exc

    def delete_by_document(self, document_id: int) -> int:
        """删除某文档全部切片，返回条数。

        注意：向量侧由 VectorRepository.remove 同步清理，调用方（服务层）负责两者一致；
        本方法只保证 MySQL 侧干净，便于在事务中先删库再删索引。
        """
        try:
            with self._session.begin_nested():
                result = self._session.execute(delete(Chunk).where(Chunk.document_id == document_id))
                self._session.flush()
            return int(result.rowcount or 0)
        except SQLAlchemyError as exc:
            raise AppError("删除文档切片失败") from exc

    def list_by_unit(self, unit_id: int) -> list[Chunk]:
        """按知识单元取切片（引用装配、要素抽取、单元详情页）。"""
        try:
            stmt = (
                select(Chunk)
                .where(Chunk.knowledge_unit_id == unit_id)
                .order_by(Chunk.seq.asc(), Chunk.id.asc())
            )
            return list(self._session.scalars(stmt).all())
        except SQLAlchemyError as exc:
            raise AppError("按知识单元查询切片失败") from exc
