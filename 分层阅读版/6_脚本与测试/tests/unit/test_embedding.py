# ── 文件说明 ────────────────────────────────────────────────
# 所在层：测试代码（单元测试 + 集成测试）
# 干什么：嵌入向量单元测试：维度、归一化、相似度单调性。
# ────────────────────────────────────────────────────────────
"""嵌入向量单元测试：维度、归一化、相似度单调性。"""

from __future__ import annotations

import math

import pytest

from app.models.embedding.hash_embedding import HashEmbeddingProvider


def _cosine(left: list[float], right: list[float]) -> float:
    """手算余弦相似度（避免测试依赖 numpy）。"""
    dot = sum(a * b for a, b in zip(left, right))
    norm = math.sqrt(sum(a * a for a in left)) * math.sqrt(sum(b * b for b in right))
    return dot / norm if norm else 0.0


def test_dim_matches_config() -> None:
    """输出维度等于配置维度。"""
    provider = HashEmbeddingProvider(dim=64)
    vector = provider.embed_query("软件工程中的黑盒测试")
    assert provider.dim == 64
    assert len(vector) == 64


def test_vectors_are_normalized() -> None:
    """L2 范数约等于 1。"""
    provider = HashEmbeddingProvider(dim=128, normalize=True)
    for vector in provider.embed_texts(["需求分析", "模块化设计与内聚耦合", "white box testing"]):
        norm = math.sqrt(sum(value * value for value in vector))
        assert norm == pytest.approx(1.0, abs=1e-6)


def test_similar_text_scores_higher() -> None:
    """同主题文本的余弦相似度高于无关文本。"""
    provider = HashEmbeddingProvider(dim=512)
    query = provider.embed_query("黑盒测试的等价类划分方法")
    related = provider.embed_texts(["黑盒测试依据需求规格设计用例，常用等价类划分与边界值分析。"])[0]
    unrelated = provider.embed_texts(["Scrum 每日站会由开发团队同步进度与障碍。"])[0]

    assert _cosine(query, related) > _cosine(query, unrelated)


def test_same_text_is_deterministic() -> None:
    """同一文本两次编码结果完全一致（跨进程也要稳定，故用 blake2b 而非内置 hash）。"""
    provider = HashEmbeddingProvider(dim=64)
    assert provider.embed_query("持续集成与自动化测试") == provider.embed_query("持续集成与自动化测试")


def test_empty_text_gives_zero_vector() -> None:
    """空文本返回零向量且不抛异常（避免上游空切片把整批编码打挂）。"""
    provider = HashEmbeddingProvider(dim=32)
    vector = provider.embed_query("")
    assert len(vector) == 32
    assert all(value == 0.0 for value in vector)
