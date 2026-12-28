# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（文本转向量：哈希嵌入 / bge 嵌入）
# 干什么：嵌入模型统一接口。
# ────────────────────────────────────────────────────────────
"""【模型层-Embedding】嵌入模型统一接口。"""

from __future__ import annotations

from abc import ABC, abstractmethod


class EmbeddingProvider(ABC):
    """把文本编码为定长向量；约定输出已 L2 归一化，内积即余弦。"""

    @property
    @abstractmethod
    def dim(self) -> int:
        """向量维度，必须与向量库集合维度一致。"""
        pass

    @abstractmethod
    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """批量编码，返回与输入等长的向量列表。"""
        pass

    @abstractmethod
    def embed_query(self, text: str) -> list[float]:
        """编码单条查询（部分模型对查询与文档使用不同前缀）。"""
        pass

    @abstractmethod
    def health_check(self) -> bool:
        """探活。"""
        pass
