# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（向量库：FAISS 与 numpy 兜底实现）
# 干什么：向量索引统一接口。
# ────────────────────────────────────────────────────────────
"""【模型层-Vector】向量索引统一接口。

约定：id 直接使用 chunks.id，避免两套映射；
只做向量存取与相似检索，不负责取原文。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(slots=True)
class VectorHit:
    """一次检索命中的向量 id 与相似度。"""

    vector_id: int
    score: float


class VectorStore(ABC):
    """向量库抽象。"""

    @property
    @abstractmethod
    def backend_name(self) -> str:
        """后端标识：faiss / numpy。"""
        pass

    @property
    @abstractmethod
    def dim(self) -> int:
        """向量维度。"""
        pass

    @abstractmethod
    def add(self, ids: list[int], vectors: list[list[float]]) -> None:
        """批量写入向量（同 id 覆盖）。"""
        pass

    @abstractmethod
    def search(self, vector: list[float], top_k: int) -> list[VectorHit]:
        """相似检索，按分数降序返回。"""
        pass

    @abstractmethod
    def remove(self, ids: list[int]) -> None:
        """按 id 删除（删除文档时调用）。"""
        pass

    @abstractmethod
    def persist(self) -> None:
        """落盘（faiss.index + id_map.json）。"""
        pass

    @abstractmethod
    def load(self) -> None:
        """从磁盘加载索引，进程启动时调用。"""
        pass

    @abstractmethod
    def rebuild(self, ids: list[int], vectors: list[list[float]]) -> None:
        """全量重建（发布新版本索引时调用）。"""
        pass

    @abstractmethod
    def count(self) -> int:
        """当前向量总数。"""
        pass
