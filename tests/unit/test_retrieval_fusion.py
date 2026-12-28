# ── 文件说明 ────────────────────────────────────────────────
# 所在层：测试代码（单元测试 + 集成测试）
# 干什么：检索融合单元测试：RRF 打分与阈值判定。
# ────────────────────────────────────────────────────────────
"""检索融合单元测试：RRF 打分与阈值判定。

这里用"桩仓库"直接构造 RetrievalService：融合/去重是纯算法，
不依赖数据库，也不该为了测试去连 MySQL。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.services.retrieval_service import RetrievalCandidate, RetrievalService


class _StubChunkRepo:
    """只实现测试用到的两个方法。"""

    def keyword_search(self, query: str, top_k: int, **filters: Any) -> list[tuple[Any, float]]:
        return []

    def get_many(self, chunk_ids: list[int]) -> list[Any]:
        return []

    def list_by_unit(self, unit_id: int, limit: int = 2) -> list[Any]:
        return []


class _StubUnitRepo:
    def get_many(self, unit_ids: list[int]) -> list[Any]:
        return []

    def list_published_by_course(self, course_id: str) -> list[Any]:
        return []


class _StubKgRepo:
    def search_by_name(self, keyword: str, limit: int = 10) -> list[Any]:
        return []

    def neighbors(self, node_id: int, relation: str | None = None, hops: int = 1) -> list[Any]:
        return []


class _StubVectorRepo:
    def search(self, vector: list[float], top_k: int) -> list[Any]:
        return []


class _StubEmbedding:
    dim = 8

    def embed_query(self, text: str) -> list[float]:
        return [0.0] * 8


def _config() -> SimpleNamespace:
    """最小配置：只提供服务构造与判定所需字段。"""
    return SimpleNamespace(
        retrieval=SimpleNamespace(
            tau=0.62,
            min_relevant_count=2,
            candidate_limit=50,
            rerank_top_n=5,
            keyword_top_k=20,
            vector_top_k=20,
            graph_top_k=20,
            dedup_iou_threshold=0.8,
            max_context_chars=3000,
            mode="hybrid",
            fusion="rrf",
            rrf_k=60,
            weight_vector=0.6,
            weight_keyword=0.4,
        ),
        vector=SimpleNamespace(top_k=8, min_score=0.15, backend="numpy"),
        kg=SimpleNamespace(max_nodes_per_query=50, max_hops=2, enabled=True),
    )


def _service() -> RetrievalService:
    return RetrievalService(
        _StubChunkRepo(),  # type: ignore[arg-type]
        _StubUnitRepo(),  # type: ignore[arg-type]
        _StubKgRepo(),  # type: ignore[arg-type]
        _StubVectorRepo(),  # type: ignore[arg-type]
        _StubEmbedding(),  # type: ignore[arg-type]
        _config(),  # type: ignore[arg-type]
    )


def _cand(chunk_id: int, text: str = "内容", score: float = 0.0) -> RetrievalCandidate:
    return RetrievalCandidate(
        chunk_id=chunk_id,
        document_id=1,
        knowledge_unit_id=chunk_id,
        content=text,
        page_no=1,
        anchor=f"p1-s1-{chunk_id:08d}"[:16],
        score=score,
    )


def test_rrf_formula() -> None:
    """score(i) = Σ 1/(60+rank)，手工构造三路名次校验。"""
    service = _service()
    ranked = {
        "keyword": [_cand(1), _cand(2)],
        "vector": [_cand(2), _cand(3)],
        "graph": [_cand(2)],
    }
    fused = service.fuse_rrf(ranked, k=60)
    by_id = {item.chunk_id: item for item in fused}

    # chunk 2 在三路分别是第 2 / 1 / 1 名 → 1/(60+2) + 1/(60+1) + 1/(60+1)
    expected_2 = 1 / 62 + 1 / 61 + 1 / 61
    assert by_id[2].score == pytest.approx(expected_2, abs=1e-6)
    # chunk 1 只在关键词路第 1 名
    assert by_id[1].score == pytest.approx(1 / 61, abs=1e-6)
    # chunk 3 只在向量路第 2 名
    assert by_id[3].score == pytest.approx(1 / 62, abs=1e-6)
    # 排序：三路同现的必须第一
    assert fused[0].chunk_id == 2


def test_rrf_ignores_missing_channel() -> None:
    """未进入某一路的候选，该路不计分。"""
    service = _service()
    fused = service.fuse_rrf({"keyword": [_cand(7)], "vector": []}, k=60)

    assert len(fused) == 1
    # 只有一路命中：分数就是 1/(60+1)，不会因为"另一路是空的"被额外加分或扣分
    assert fused[0].score == pytest.approx(1 / 61, abs=1e-6)
    assert set(fused[0].ranks) == {"keyword"}


def test_dedup_removes_overlapping_chunks() -> None:
    """高度重叠的相邻切片只保留高分者。

    重叠度用「字符二元组 Jaccard」衡量，因此两段文本需要共享大部分字符才算重复；
    这里 high 是 base 的超集、low 是 base 本身，Jaccard ≈ 28/36 ≈ 0.78，
    阈值取 0.7 时判定为重复（默认 0.8 是给「80 字 overlap」的真实切片留的余量）。
    """
    service = _service()
    base = "黑盒测试不关心内部实现，只依据需求规格说明书设计测试用例。"
    high = _cand(1, base + "常用等价类划分。", score=0.9)
    # 与 high 高度重叠（base 部分完全相同），分数更低
    low = _cand(2, base, score=0.5)
    # 完全不同主题
    other = _cand(3, "Scrum 每日站会用于同步进度并识别障碍。", score=0.4)

    kept = service.dedup([high, low, other], iou_threshold=0.7)
    kept_ids = {item.chunk_id for item in kept}

    assert 1 in kept_ids, "高分者必须保留"
    assert 2 not in kept_ids, "高重叠低分者应被去掉"
    assert 3 in kept_ids, "无关片段不应被误删"

    # 完全相同文本在默认阈值 0.8 下也应被去重
    assert len(service.dedup([_cand(4, base, score=0.9), _cand(5, base, score=0.2)], 0.8)) == 1


def test_judge_requires_two_relevant() -> None:
    """maxScore 达标但相关片段仅 1 条时仍拒答。

    阈值判定发生在 chat_service.judge(max_score, relevant_count)，
    这里先校验它依赖的输入(summarize_scores)口径，再按同一规则验算——
    两边用的是同一份 config.retrieval.tau / min_relevant_count。
    """
    config = _config()
    service = _service()
    tau = float(config.retrieval.tau)
    min_relevant = int(config.retrieval.min_relevant_count)

    candidates = [
        _cand(1, "黑盒测试依据需求设计用例。", score=0.9),  # 高于 τ
        _cand(2, "等价类划分属于黑盒方法。", score=0.3),    # 低于 τ，不计入相关条数
        _cand(3, "边界值分析关注端点。", score=0.1),
    ]
    max_score, relevant_count, avg = service.summarize_scores(candidates)

    assert max_score == pytest.approx(0.9, abs=1e-6)
    assert relevant_count == 1, "只有 1 条达到 τ，相关条数应为 1"
    # summarize_scores 对平均分做了 round(...,4)，比较用 1e-3 容差
    assert avg == pytest.approx((0.9 + 0.3 + 0.1) / 3, abs=1e-3)

    # 与 chat_service.judge 等价的判定：分数达标 + 相关条数达标
    def _judge(max_value: float, count: int) -> bool:
        return max_value >= tau and count >= min_relevant

    assert _judge(max_score, relevant_count) is False, "仅 1 条相关应拒答"
    assert _judge(0.9, 2) is True, "2 条相关且分数达标应作答"
    assert _judge(0.5, 3) is False, "分数低于 τ 应拒答"
