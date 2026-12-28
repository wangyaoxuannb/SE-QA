# ── 文件说明 ────────────────────────────────────────────────
# 所在层：数据访问层（repository 仓库）：唯一能碰 MySQL / FAISS 的地方
# 干什么：向量仓库：包装 VectorStore，隔离 FAISS / numpy 差异。
# ────────────────────────────────────────────────────────────
"""【数据层】向量仓库：包装 VectorStore，隔离 FAISS / numpy 差异。

分层说明：
- 本类只做「向量」的存取，不碰 MySQL，也不碰切片正文；
- FAISS 的索引结构、落盘格式在 app/models/vector/faiss_store.py 内部实现；
- 上层（knowledge_build_service / retrieval_service）只认本类与 ChunkRepository，
  二者共同保证「切片记录」与「向量索引」始终一致：
    * 写入：先 embed → VectorRepository.add → ChunkRepository.mark_indexed（回填 vector_id）
    * 删除：先 ChunkRepository.delete_by_document → VectorRepository.remove
"""

from __future__ import annotations

from app.core.exceptions import AppError
from app.models.vector.base import VectorHit, VectorStore


class VectorRepository:
    """向量仓储。"""

    _store: VectorStore

    def __init__(self, store: VectorStore) -> None:
        """注入具体向量后端（由 container 按 config.vector.backend 决定）。"""
        self._store = store

    def add(self, ids: list[int], vectors: list[list[float]]) -> None:
        """写入向量并落盘。

        写完立即 persist 是刻意的取舍：单机原型没有 WAL，
        进程被强杀后至少已入库的那批向量还在，重建索引时不必从零开始。
        """
        if not ids:
            return
        if len(ids) != len(vectors):
            # id 与向量数量不一致是最危险的一类错位，必须当场拦下
            raise AppError("向量写入失败：id 数量与向量数量不一致")
        try:
            self._store.add(ids, vectors)
            self._store.persist()
        except AppError:
            raise
        except Exception as exc:  # faiss / numpy 抛出的多为 RuntimeError
            raise AppError("向量写入失败（索引可能已损坏，请执行重建索引）") from exc

    def search(self, vector: list[float], top_k: int) -> list[VectorHit]:
        """相似检索，返回 (vector_id, score) 列表，按分数降序。

        索引为空时返回空列表而不是报错：冷启动阶段「没有结果」是正常状态，
        让上层走拒答分支，而不是把整个问答链路打成 500。
        """
        try:
            if not vector:
                return []
            return self._store.search(vector, max(1, int(top_k)))
        except AppError:
            raise
        except Exception as exc:
            raise AppError("向量检索失败（索引可能未加载，请检查 data/index）") from exc

    def remove(self, ids: list[int]) -> None:
        """删除向量（删除文档时同步清理）。"""
        if not ids:
            return
        try:
            self._store.remove(ids)
            self._store.persist()
        except AppError:
            raise
        except Exception as exc:
            raise AppError("向量删除失败") from exc

    def persist(self) -> None:
        """主动落盘（发布或批量重建后调用）。"""
        try:
            self._store.persist()
        except Exception as exc:
            raise AppError("向量索引落盘失败") from exc

    def load(self) -> None:
        """启动时加载已有索引；文件缺失按空索引处理，不阻断启动。"""
        try:
            self._store.load()
        except FileNotFoundError:
            # 首次部署没有索引文件是正常情况
            return
        except Exception as exc:
            raise AppError("向量索引加载失败，请检查 data/index 下的文件完整性") from exc

    def rebuild(self, ids: list[int], vectors: list[list[float]]) -> None:
        """全量重建，用于索引版本切换或向量维度变更。

        维度变更时旧索引无法追加，只能整库重算——这也是 README 里
        「换嵌入模型需重建集合」这条注意事项的实现位置。
        """
        if len(ids) != len(vectors):
            raise AppError("索引重建失败：id 数量与向量数量不一致")
        try:
            self._store.rebuild(ids, vectors)
            self._store.persist()
        except AppError:
            raise
        except Exception as exc:
            raise AppError("向量索引重建失败") from exc

    def count(self) -> int:
        """向量总数（/health 与列表页展示）。"""
        try:
            return int(self._store.count())
        except Exception as exc:
            raise AppError("读取向量数量失败") from exc

    def backend_name(self) -> str:
        """当前后端名称（faiss / numpy），写日志与健康检查。"""
        try:
            return str(self._store.backend_name)
        except Exception as exc:
            raise AppError("读取向量后端名称失败") from exc
