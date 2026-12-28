# ── 文件说明 ────────────────────────────────────────────────
# 所在层：测试代码（单元测试 + 集成测试）
# 干什么：检索模块单元测试（全 mock，不连数据库、不加载向量库）。
# ────────────────────────────────────────────────────────────
"""检索模块单元测试（全 mock，不连数据库、不加载向量库）。

测的是 retrieval_service 的**编排逻辑**：
1) 三路召回各自的分数口径与过滤；
2) 融合（RRF）后的排序与条数；
3) 向量路失败时降级为「只走关键词」，且不抛异常；
4) 重排（mock 交叉编码器）与上下文装配。

桩对象只实现被调用的方法，故意不继承 Protocol——
它模拟的是「仓库接口的形状」，而不是仓库实现。

运行： pytest tests/unit/test_retrieval_service_mock.py -v
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.core.exceptions import AppError
from app.models.enums import RetrievalChannel
from app.services.retrieval_service import RetrievalCandidate, RetrievalService


# ----------------------------------------------------------------------
# 桩：切片 / 节点 / 仓库 / 适配器
# ----------------------------------------------------------------------
def _chunk(
    chunk_id: int,
    content: str = "黑盒测试只依据需求规格设计用例。",
    unit_id: int | None = 1,
    document_id: int = 1,
    page_no: int = 1,
) -> SimpleNamespace:
    """模拟 Chunk ORM 实体（只带检索用到的字段）。"""
    return SimpleNamespace(
        id=chunk_id,
        document_id=document_id,
        knowledge_unit_id=unit_id,
        content=content,
        page_no=page_no,
        anchor=f"p{page_no}-s1-{chunk_id:08d}"[:16],
    )


def _node(node_id: int, unit_id: int | None, name: str = "黑盒测试") -> SimpleNamespace:
    """模拟 KgNode。"""
    return SimpleNamespace(id=node_id, knowledge_unit_id=unit_id, name=name)


def _hit(vector_id: int, score: float) -> SimpleNamespace:
    """模拟向量检索命中项。"""
    return SimpleNamespace(vector_id=vector_id, score=score)


class _ChunkRepo:
    """切片仓库桩：关键词结果、按单元取片、按 id 回表都能预置。"""

    def __init__(
        self,
        keyword_rows: list[tuple[Any, float]] | None = None,
        chunks_by_unit: dict[int, list[Any]] | None = None,
        chunks_by_id: dict[int, Any] | None = None,
        keyword_error: Exception | None = None,
    ) -> None:
        self._keyword_rows = keyword_rows or []
        self._chunks_by_unit = chunks_by_unit or {}
        self._chunks_by_id = chunks_by_id or {}
        self._keyword_error = keyword_error
        self.keyword_calls: list[tuple[str, int]] = []

    def keyword_search(self, query: str, top_k: int, **filters: Any) -> list[tuple[Any, float]]:
        """返回预置的关键词命中，或按需抛错。"""
        self.keyword_calls.append((query, top_k))
        if self._keyword_error is not None:
            raise self._keyword_error
        return list(self._keyword_rows)

    def get_many(self, chunk_ids: list[int]) -> list[Any]:
        """按 id 回表（保持入参顺序）。"""
        return [self._chunks_by_id[i] for i in chunk_ids if i in self._chunks_by_id]

    def list_by_unit(self, unit_id: int, limit: int = 2) -> list[Any]:
        """按知识单元取片。"""
        return list(self._chunks_by_unit.get(unit_id, []))


class _UnitRepo:
    """知识单元仓库桩：课程范围过滤用。"""

    def __init__(self, published: list[Any] | None = None) -> None:
        self._published = published or []

    def list_published_by_course(self, course_id: str) -> list[Any]:
        """返回该课程已发布单元。"""
        return list(self._published)

    def get_many(self, unit_ids: list[int]) -> list[Any]:
        """按 id 取单元（章节过滤用）。"""
        return [SimpleNamespace(id=i, chapter="第4章 软件测试") for i in unit_ids]


class _KgRepo:
    """图谱仓库桩：名称匹配 + 一跳邻域。"""

    def __init__(
        self,
        nodes: list[Any] | None = None,
        neighbours: dict[int, list[Any]] | None = None,
        error: Exception | None = None,
    ) -> None:
        self._nodes = nodes or []
        self._neighbours = neighbours or {}
        self._error = error

    def search_by_name(self, keyword: str, limit: int = 10) -> list[Any]:
        """名称模糊匹配。"""
        if self._error is not None:
            raise self._error
        return list(self._nodes)

    def neighbors(self, node_id: int, relation: str | None = None, hops: int = 1) -> list[Any]:
        """一跳邻居。"""
        return list(self._neighbours.get(node_id, []))

    def get_node_by_unit(self, unit_id: int) -> Any | None:
        """按单元反查节点。"""
        for node in self._nodes:
            if node.knowledge_unit_id == unit_id:
                return node
        return None


class _VectorRepo:
    """向量仓库桩：返回预置命中，或按需抛错（模拟索引缺失）。"""

    def __init__(self, hits: list[Any] | None = None, error: Exception | None = None) -> None:
        self._hits = hits or []
        self._error = error
        self.calls = 0

    def search(self, vector: list[float], top_k: int) -> list[Any]:
        """向量检索。"""
        self.calls += 1
        if self._error is not None:
            raise self._error
        return list(self._hits)


class _Embedding:
    """嵌入桩：默认返回固定向量，可切换为抛错。"""

    dim = 8

    def __init__(self, error: Exception | None = None) -> None:
        self._error = error

    def embed_query(self, text: str) -> list[float]:
        """把问题编码为向量。"""
        if self._error is not None:
            raise self._error
        return [0.1] * 8


def _config(**overrides: Any) -> SimpleNamespace:
    """最小配置：只给 retrieval / vector / kg 三节。"""
    retrieval = dict(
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
    )
    retrieval.update(overrides)
    return SimpleNamespace(
        retrieval=SimpleNamespace(**retrieval),
        vector=SimpleNamespace(top_k=8, min_score=0.15, backend="numpy"),
        kg=SimpleNamespace(max_nodes_per_query=50, max_hops=2, enabled=True),
    )


def _service(
    chunk_repo: _ChunkRepo | None = None,
    unit_repo: _UnitRepo | None = None,
    kg_repo: _KgRepo | None = None,
    vector_repo: _VectorRepo | None = None,
    embedding: _Embedding | None = None,
    config: SimpleNamespace | None = None,
) -> RetrievalService:
    """装配一个全部依赖都是桩的 RetrievalService。"""
    return RetrievalService(
        chunk_repo or _ChunkRepo(),  # type: ignore[arg-type]
        unit_repo or _UnitRepo(),  # type: ignore[arg-type]
        kg_repo or _KgRepo(),  # type: ignore[arg-type]
        vector_repo or _VectorRepo(),  # type: ignore[arg-type]
        embedding or _Embedding(),  # type: ignore[arg-type]
        config or _config(),  # type: ignore[arg-type]
    )


# ----------------------------------------------------------------------
# 关键词路
# ----------------------------------------------------------------------
def test_recall_keyword_normalizes_by_local_max() -> None:
    """FULLTEXT 原始分按本路最大值归一，名次写进 ranks。"""
    rows = [(_chunk(1), 20.0), (_chunk(2), 5.0)]
    service = _service(chunk_repo=_ChunkRepo(keyword_rows=rows))

    candidates = service.recall_keyword("黑盒测试", top_k=20)

    assert [c.chunk_id for c in candidates] == [1, 2]
    assert candidates[0].score == pytest.approx(1.0)
    assert candidates[1].score == pytest.approx(0.25)
    assert candidates[0].ranks == {RetrievalChannel.KEYWORD.value: 1}
    assert candidates[1].ranks == {RetrievalChannel.KEYWORD.value: 2}


def test_recall_keyword_empty_result() -> None:
    """没有命中时返回空列表，而不是 None。"""
    assert _service().recall_keyword("不存在的概念", top_k=20) == []


# ----------------------------------------------------------------------
# 向量路
# ----------------------------------------------------------------------
def test_recall_vector_filters_low_score_and_orphan() -> None:
    """低于 min_score 的命中与「向量还在、切片已删」的孤儿都要丢掉。"""
    chunk_repo = _ChunkRepo(
        chunks_by_id={1: _chunk(1), 2: _chunk(2)}
    )
    vector_repo = _VectorRepo(
        hits=[_hit(1, 0.91), _hit(2, 0.05), _hit(99, 0.88)]  # 0.05 低分；99 无对应切片
    )
    service = _service(chunk_repo=chunk_repo, vector_repo=vector_repo)

    candidates = service.recall_vector("黑盒测试", top_k=20)

    assert [c.chunk_id for c in candidates] == [1]
    assert candidates[0].score == pytest.approx(0.91)
    assert service._last_degraded is False, "空结果不等于降级"


def test_recall_vector_degrades_when_embedding_fails() -> None:
    """嵌入模型不可用 → 本路返回空且标记降级，不向上抛。"""
    service = _service(embedding=_Embedding(error=RuntimeError("模型未下载")))

    assert service.recall_vector("黑盒测试", top_k=20) == []
    assert service._last_degraded is True


def test_recall_vector_degrades_when_index_missing() -> None:
    """FAISS 索引缺失 → 本路空结果 + 降级标记。"""
    service = _service(vector_repo=_VectorRepo(error=AppError("索引未加载")))

    assert service.recall_vector("黑盒测试", top_k=20) == []
    assert service._last_degraded is True


def test_recall_vector_empty_index_is_not_degraded() -> None:
    """冷启动索引为空属正常情况，不该标记成「坏了」。"""
    service = _service(vector_repo=_VectorRepo(hits=[]))

    assert service.recall_vector("黑盒测试", top_k=20) == []
    assert service._last_degraded is False


# ----------------------------------------------------------------------
# 图谱路
# ----------------------------------------------------------------------
def test_recall_graph_scores_direct_hit_and_neighbour() -> None:
    """直接命中的单元 0.90，一跳邻居 0.70 并按名次轻微衰减。"""
    nodes = [_node(10, unit_id=1)]
    neighbours = {10: [_node(11, unit_id=2)]}
    chunk_repo = _ChunkRepo(
        chunks_by_unit={
            1: [_chunk(101, unit_id=1), _chunk(102, unit_id=1), _chunk(103, unit_id=1)],
            2: [_chunk(201, unit_id=2)],
        }
    )
    service = _service(chunk_repo=chunk_repo, kg_repo=_KgRepo(nodes=nodes, neighbours=neighbours))

    candidates = service.recall_graph("黑盒测试", top_k=20)

    by_chunk = {c.chunk_id: c for c in candidates}
    assert by_chunk[101].score == pytest.approx(0.90)
    # 邻居单元排在第 2 名，按 0.02/名 衰减：0.70 - 0.02 = 0.68
    assert by_chunk[201].score == pytest.approx(0.68)
    assert 103 not in by_chunk, "每个单元只补前 2 片，避免抢名额"
    assert all(c.ranks["graph"] for c in candidates)


def test_recall_graph_no_node_hit() -> None:
    """问题里没有图谱术语时返回空（图谱是可选增强）。"""
    assert _service(kg_repo=_KgRepo(nodes=[])).recall_graph("黑盒测试", top_k=20) == []


def test_recall_graph_failure_degrades() -> None:
    """节点检索失败 → 空结果 + 降级标记。"""
    service = _service(kg_repo=_KgRepo(error=AppError("图谱查询失败")))

    assert service.recall_graph("黑盒测试", top_k=20) == []
    assert service._last_degraded is True


# ----------------------------------------------------------------------
# retrieve：三路编排 + 融合 + 过滤
# ----------------------------------------------------------------------
def test_retrieve_fuses_three_channels() -> None:
    """三路都有命中时，三路同现的候选排第一。"""
    chunk_repo = _ChunkRepo(
        keyword_rows=[(_chunk(1), 10.0), (_chunk(2), 8.0)],
        chunks_by_unit={2: [_chunk(2)]},
        chunks_by_id={2: _chunk(2), 3: _chunk(3)},
    )
    vector_repo = _VectorRepo(hits=[_hit(2, 0.9), _hit(3, 0.8)])
    kg_repo = _KgRepo(nodes=[_node(10, unit_id=2)])

    service = _service(chunk_repo=chunk_repo, vector_repo=vector_repo, kg_repo=kg_repo)
    candidates = service.retrieve("黑盒测试", top_k=10)

    assert candidates, "应至少召回一条"
    assert candidates[0].chunk_id == 2, "三路同现的候选必须排第一"
    assert set(candidates[0].ranks) == {"keyword", "vector", "graph"}
    assert service._last_degraded is False


def test_retrieve_vector_down_falls_back_to_keyword() -> None:
    """向量路挂掉时只走关键词，链路仍可用（核心降级要求）。"""
    chunk_repo = _ChunkRepo(keyword_rows=[(_chunk(1), 10.0)])
    service = _service(chunk_repo=chunk_repo, vector_repo=_VectorRepo(error=AppError("索引损坏")))

    candidates = service.retrieve("黑盒测试", top_k=10)

    assert [c.chunk_id for c in candidates] == [1]
    assert set(candidates[0].ranks) == {"keyword"}
    assert service._last_degraded is True, "降级要留痕，供 /health 与日志区分"


def test_retrieve_all_channels_empty_returns_empty() -> None:
    """三路全空说明语料里确实没有，交给上层拒答。"""
    assert _service().retrieve("量子纠缠", top_k=10) == []


def test_retrieve_blank_query_skips_recall() -> None:
    """空问题不触发任何召回，避免三次无意义查询。"""
    chunk_repo = _ChunkRepo(keyword_rows=[(_chunk(1), 1.0)])
    service = _service(chunk_repo=chunk_repo)

    assert service.retrieve("   ", top_k=10) == []
    assert chunk_repo.keyword_calls == []


def test_retrieve_respects_top_k() -> None:
    """融合后按 top_k 截断。

    这里刻意让 5 条内容主题互不相同：去重按字符二元组 Jaccard 判定，
    内容太像会被当成重复切片（这本身是期望行为）而提前变少。
    """
    texts = [
        "黑盒测试只依据需求规格设计用例，常用等价类划分。",
        "Scrum 框架包含三个角色与五个会议，强调迭代交付。",
        "状态图描述对象在事件驱动下的状态迁移过程。",
        "UML 类图展示类、属性、方法与类之间的关联关系。",
        "需求规格说明书是验收测试的基准文件。",
    ]
    rows = [(_chunk(i, content=text), 10.0 - i) for i, text in enumerate(texts, start=1)]
    service = _service(chunk_repo=_ChunkRepo(keyword_rows=rows))

    result = service.retrieve("测试", top_k=3)

    assert len(result) == 3
    assert len(service.retrieve("测试", top_k=50)) <= 5


def test_retrieve_course_filter_drops_other_units() -> None:
    """指定课程时只保留该课程已发布单元下的切片。"""
    chunk_repo = _ChunkRepo(
        keyword_rows=[
            (_chunk(1, unit_id=1, content="第4章 黑盒测试的定义与用例设计方法。"), 10.0),
            (_chunk(2, unit_id=9, content="第1章 软件工程概述，与本题无关的其他内容。"), 9.0),
        ]
    )
    unit_repo = _UnitRepo(published=[SimpleNamespace(id=1)])
    service = _service(chunk_repo=chunk_repo, unit_repo=unit_repo)

    candidates = service.retrieve("黑盒测试", top_k=10, course_id="SE101")

    assert [c.chunk_id for c in candidates] == [1]


def test_retrieve_channel_whitelist() -> None:
    """显式指定 channels 时不跑其它路。"""
    vector_repo = _VectorRepo(hits=[_hit(1, 0.9)])
    chunk_repo = _ChunkRepo(chunks_by_id={1: _chunk(1)}, keyword_rows=[(_chunk(2), 5.0)])
    service = _service(chunk_repo=chunk_repo, vector_repo=vector_repo)

    candidates = service.retrieve("黑盒测试", top_k=10, channels=[RetrievalChannel.VECTOR])

    assert [c.chunk_id for c in candidates] == [1]
    assert chunk_repo.keyword_calls == [], "只允许走向量路"


# ----------------------------------------------------------------------
# 重排（mock 交叉编码器）
# ----------------------------------------------------------------------
def test_rerank_prefers_literal_coverage_and_truncates() -> None:
    """字面覆盖高的排前面，并按 top_n 截断；分数被就地重写。"""
    query = "黑盒测试用例设计"
    literal = RetrievalCandidate(
        chunk_id=1, document_id=1, knowledge_unit_id=1,
        content="黑盒测试用例设计依据需求规格说明书。", page_no=1, anchor="a1", score=0.02,
    )
    vague = RetrievalCandidate(
        chunk_id=2, document_id=1, knowledge_unit_id=2,
        content="Scrum 每日站会同步进度。", page_no=2, anchor="a2", score=0.02,
    )

    kept = _service().rerank(query, [vague, literal], top_n=1)

    assert [c.chunk_id for c in kept] == [1]
    assert literal.score > 0.5, "重排分应写回候选自身，供 τ 判定直接使用"
    assert 0.0 <= literal.score <= 1.0


def test_rerank_empty_input() -> None:
    """空候选直接返回空，不做无意义计算。"""
    assert _service().rerank("黑盒测试", [], top_n=5) == []


# ----------------------------------------------------------------------
# 上下文装配
# ----------------------------------------------------------------------
def test_build_context_format_and_budget() -> None:
    """上下文块带 [N] 编号与页码；超预算整块停止（不截断单条）。"""
    long_text = "黑盒测试的详细说明。" * 20
    candidates = [
        RetrievalCandidate(
            chunk_id=i, document_id=3, knowledge_unit_id=1,
            content=long_text if i > 1 else "黑盒测试只依据需求设计用例。",
            page_no=i * 10, anchor=f"a{i}", score=1.0 / i,
        )
        for i in range(1, 4)
    ]
    service = _service()

    context = service.build_context(candidates[:1], max_chars=3000)
    assert context.startswith("[1] 文档3 · 第10页")
    assert "黑盒测试只依据需求设计用例。" in context

    # 预算只放得下第一条时，后续整块被丢弃，且没有任何半句残留
    tight = service.build_context(candidates, max_chars=60)
    assert "[1]" in tight
    assert "[2]" not in tight
    assert service.build_context([], max_chars=100) == ""


# ----------------------------------------------------------------------
# 邻域扩展
# ----------------------------------------------------------------------
def test_expand_neighbors_returns_unit_ids() -> None:
    """按单元反查节点后返回邻居单元 id（不含自身、去重）。"""
    nodes = [_node(10, unit_id=1)]
    neighbours = {10: [_node(11, unit_id=2), _node(12, unit_id=3), _node(13, unit_id=2)]}
    service = _service(kg_repo=_KgRepo(nodes=nodes, neighbours=neighbours))

    assert service.expand_neighbors(1, hops=1) == [2, 3]


def test_expand_neighbors_missing_node_returns_empty() -> None:
    """单元还没建图谱节点属正常情况，返回空且不标记降级。"""
    service = _service(kg_repo=_KgRepo(nodes=[]))

    assert service.expand_neighbors(999) == []
    assert service._last_degraded is False
