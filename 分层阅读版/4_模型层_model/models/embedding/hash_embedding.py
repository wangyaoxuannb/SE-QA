# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（文本转向量：哈希嵌入 / bge 嵌入）
# 干什么：特征哈希向量（默认实现）。
# ────────────────────────────────────────────────────────────
"""【模型层-Embedding】特征哈希向量（默认实现）。

设计意图：低配笔记本不下载任何模型即可跑通全流程。
做法：jieba 分词 → 词/二元组特征 → 哈希到固定维度 → 词频加权 → L2 归一化。
局限：语义泛化弱于真实嵌入模型，README 中已标注为「原型替代」。

为什么不用 Python 内置 hash()：PYTHONHASHSEED 随机化会让同一文本在两次
进程启动后得到不同向量，索引一旦跨进程复用就会全部错位。这里用 hashlib.blake2b。
"""

from __future__ import annotations

import hashlib
import math
import re

from app.models.embedding.base import EmbeddingProvider

# 停用词表：只覆盖中文虚词与英文功能词，够用且不用额外下载词表
_STOPWORDS = {
    "的", "了", "和", "是", "在", "有", "与", "及", "或", "对", "把", "被", "将",
    "为", "以", "于", "而", "也", "就", "都", "这个", "那个", "这些", "那些",
    "一个", "什么", "如何", "怎么", "我们", "你们", "他们", "它", "其", "之",
    "a", "an", "the", "of", "to", "and", "or", "in", "on", "is", "are", "be",
}

# 中英文混合切分：中文按字处理（无 jieba 时的兜底），英文/数字按词
_TOKEN = re.compile(r"[a-zA-Z][a-zA-Z0-9_+#.]*|\d+(?:\.\d+)?|[\u4e00-\u9fff]")


class HashEmbeddingProvider(EmbeddingProvider):
    """基于特征哈希的轻量向量器。"""

    def __init__(self, dim: int = 512, normalize: bool = True) -> None:
        """保存维度与是否归一化。"""
        if dim <= 0:
            raise ValueError("嵌入维度必须为正数")
        self._dim = int(dim)
        self._normalize = bool(normalize)

    @property
    def dim(self) -> int:
        """向量维度。"""
        return self._dim

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """批量编码。"""
        return [self._encode(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        """单条编码（与文档同一空间）。"""
        # 查询与文档共用同一套特征，保证向量空间一致
        return self._encode(text)

    def health_check(self) -> bool:
        """纯本地计算，永远可用。"""
        # 真正跑一次编码，能发现维度被外部改坏等低级问题
        return len(self._encode("健康检查")) == self._dim

    def _tokenize(self, text: str) -> list[str]:
        """jieba 分词 + 去停用词 + 归一化。

        有 jieba 就用词粒度（语义更准）；没有就退回正则单字/单词粒度，
        保证「零第三方依赖也能跑」，这也是本原型能在裸环境启动的关键。
        """
        raw = (text or "").strip().lower()
        if not raw:
            return []
        try:
            import jieba  # 可选依赖

            tokens = [token.strip() for token in jieba.lcut(raw)]
        except ImportError:
            tokens = _TOKEN.findall(raw)
        cleaned = [token for token in tokens if token and token not in _STOPWORDS and len(token) <= 12]
        return cleaned

    def _hash_to_index(self, token: str) -> int:
        """稳定哈希到 [0, dim) 的槽位（不用内置 hash，避免进程间不一致）。"""
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        return int.from_bytes(digest, "big") % self._dim

    def _encode(self, text: str) -> list[float]:
        """核心编码：词频 + 二元组，累加到哈希槽位后归一化。"""
        vector = [0.0] * self._dim
        tokens = self._tokenize(text)
        if not tokens:
            return vector

        # 词频按 sqrt 抑制长文本优势（相当于轻量 TF 归一化）
        for token in tokens:
            vector[self._hash_to_index(token)] += 1.0

        # 相邻二元组补一点语序信息，缓解哈希法「词袋无序」的缺陷
        for left, right in zip(tokens, tokens[1:]):
            vector[self._hash_to_index(f"{left}_{right}")] += 0.5

        if self._normalize:
            norm = math.sqrt(sum(value * value for value in vector))
            if norm > 0:
                vector = [value / norm for value in vector]
        return vector
