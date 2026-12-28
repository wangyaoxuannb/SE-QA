# ── 文件说明 ────────────────────────────────────────────────
# 所在层：服务层（service 业务逻辑）：所有业务流程都写在这一层
# 干什么：混合检索服务（对应设计说明书「检索服务」）。
# ────────────────────────────────────────────────────────────
"""【服务层】混合检索服务（对应设计说明书「检索服务」）。

职责：
1. 三路召回：关键词（MySQL FULLTEXT）+ 向量（FAISS）+ 图谱（kg 表邻域）；
2. RRF 融合：score(i) = Σ 1/(k + rank_r(i))，k 默认 60（Cormack 2009 的推荐值）；
3. 轻量重排：关键词覆盖率 + 归一化融合分（交叉编码器预留接口，当前 mock）；
4. 邻域扩展：按知识单元补充上下文（追问与对比场景）；
5. 阈值判定所需信息：maxScore 与相关片段数。

降级策略（本模块最重要的一条纪律）：
- 向量检索失败（FAISS 索引缺失 / 维度不符 / 依赖没装）→ 置降级标记并返回空列表，
  融合阶段自然只剩关键词与图谱两路，绝不让异常穿透到问答主链路；
- 图谱路径失败同理；三路全空时返回 []，由 ChatService 走拒答分支。

分层约束：本层只调用 repositories 的协议方法，不出现 SQL、不 import faiss。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from unicodedata import category as unicode_category

from app.core.config import AppConfig
from app.core.exceptions import AppError
from app.core.text import body_quality
from app.models.embedding.base import EmbeddingProvider
from app.models.enums import RetrievalChannel
from app.repositories.interfaces import (
    ChunkRepositoryProtocol,
    KnowledgeGraphRepositoryProtocol,
    KnowledgeUnitRepositoryProtocol,
    VectorRepositoryProtocol,
)

# 计算「查询覆盖率」时忽略的字：疑问词、语气词、代词、量词等高噪虚字。
# 为什么需要：问「什么是黑盒测试？」时，若把「什/么/是/？」都算进分母，
# 覆盖率会被稀释，同一段正确的课件切片可能刚好掉到 τ 以下，导致系统误拒答。
_QUERY_STOP_CHARS = set("的了吗呢吧啊呀么什怎如何为哪谁请我你他她它们这那个一把被给对从就都也还又")


def _is_noise_char(ch: str) -> bool:
    """判断字符是否为噪声（空白、标点符号）。"""
    return ch.isspace() or unicode_category(ch).startswith("P")


def _meaningful_chars(text: str) -> set[str]:
    """取出用于覆盖率计算的「实义字符」集合（去空白、标点、疑问虚字）。"""
    chars = {ch for ch in text if not _is_noise_char(ch) and ch not in _QUERY_STOP_CHARS}
    # 整句都是虚字时（如「怎么办？」）退化回全部非空白字符，避免分母为 0
    return chars or {ch for ch in text if not ch.isspace()}


@dataclass(slots=True)
class RetrievalCandidate:
    """候选片段：融合分、各路名次、原文与定位信息。

    为什么加 @dataclass：骨架里该类只有类型注解、没有构造器，
    而融合阶段需要「按 chunk_id 合并多路候选」并新建实例；
    dataclass 只补上构造器，字段语义与顺序完全不变。
    """

    chunk_id: int
    document_id: int
    knowledge_unit_id: int | None
    content: str
    page_no: int | None
    anchor: str | None
    score: float
    ranks: dict[str, int] = field(default_factory=dict)


class RetrievalService:
    """检索编排：召回 → 融合 → 重排 → 过滤。"""

    def __init__(
        self,
        chunk_repo: ChunkRepositoryProtocol,
        unit_repo: KnowledgeUnitRepositoryProtocol,
        kg_repo: KnowledgeGraphRepositoryProtocol,
        vector_repo: VectorRepositoryProtocol,
        embedding: EmbeddingProvider,
        config: AppConfig,
    ) -> None:
        """注入仓库、嵌入模型与配置（阈值、权重、TopK 全部来自配置）。

        :param chunk_repo: 切片仓库（关键词召回、按 id 回表、按单元取片）
        :param unit_repo: 知识单元仓库（课程范围过滤、章节过滤）
        :param kg_repo: 图谱仓库（名称匹配 + 邻域）
        :param vector_repo: 向量仓库（FAISS 检索，内部可切 numpy 兜底）
        :param embedding: 嵌入模型（把 query 编码为向量）
        :param config: 全量配置，检索参数取自 config.retrieval / config.vector
        """
        self._chunk_repo = chunk_repo
        self._unit_repo = unit_repo
        self._kg_repo = kg_repo
        self._vector_repo = vector_repo
        self._embedding = embedding
        self._config = config

        # 阈值判定依赖 τ 与最少相关片数，这里预取，避免每次检索都做属性链式访问；
        # 改配置需重建服务实例（由容器随应用重启完成），不在请求内动态读。
        self._tau: float = float(config.retrieval.tau)
        self._min_relevant: int = int(config.retrieval.min_relevant_count)

        # 降级标记：吞掉异常后在此留痕，供 /health 与日志区分「真没结果」与「坏了」。
        # 用实例属性而不是第二个返回值，是因为骨架签名固定为 -> list[...]。
        self._last_degraded: bool = False

    # ------------------------------------------------------------------
    # 主流程
    # ------------------------------------------------------------------
    def retrieve(
        self,
        query: str,
        *,
        top_k: int | None = None,
        course_id: str | None = None,
        chapter: str | None = None,
        channels: list[RetrievalChannel] | None = None,
    ) -> list[RetrievalCandidate]:
        """三路召回 + 融合，返回候选列表（默认保留 50 条）。

        :param query: 用户问题原文（不做改写，改写属于上层编排职责）
        :param top_k: 融合后保留条数，缺省取 config.retrieval.candidate_limit
        :param course_id: 课程范围；只保留该课程已发布单元下的片段
        :param chapter: 章节范围（按知识单元的「章」字段做包含匹配）
        :param channels: 指定召回通道；缺省按 config.retrieval.mode 决定
        :return: 按融合分降序的候选；全部通道无结果时返回空列表（上层据此拒答）
        """
        self._last_degraded = False
        cfg = self._config.retrieval
        limit = int(top_k or cfg.candidate_limit)

        # 空问题直接返回，省掉三次无意义的召回
        if not query or not query.strip():
            return []

        # 通道选择：显式传入优先，否则按 mode 映射（vector / keyword / hybrid）
        if channels:
            active = list(channels)
        elif cfg.mode == "vector":
            active = [RetrievalChannel.VECTOR]
        elif cfg.mode == "keyword":
            active = [RetrievalChannel.KEYWORD]
        else:
            active = [RetrievalChannel.KEYWORD, RetrievalChannel.VECTOR, RetrievalChannel.GRAPH]

        ranked: dict[str, list[RetrievalCandidate]] = {}

        # ---------- 关键词路（最稳的一条，永不禁用） ----------
        if RetrievalChannel.KEYWORD in active:
            try:
                ranked[RetrievalChannel.KEYWORD.value] = self.recall_keyword(query, cfg.keyword_top_k)
            except AppError:
                # 全文索引异常时同样降级为空，不让检索整体挂掉
                self._last_degraded = True
                ranked[RetrievalChannel.KEYWORD.value] = []

        # ---------- 向量路（可能因索引缺失失败，失败即降级） ----------
        if RetrievalChannel.VECTOR in active:
            ranked[RetrievalChannel.VECTOR.value] = self.recall_vector(query, cfg.vector_top_k)

        # ---------- 图谱路 ----------
        if RetrievalChannel.GRAPH in active and self._config.kg.enabled:
            try:
                ranked[RetrievalChannel.GRAPH.value] = self.recall_graph(query, cfg.graph_top_k)
            except AppError:
                self._last_degraded = True
                ranked[RetrievalChannel.GRAPH.value] = []

        # 三路全空：说明语料里确实没有相关内容，交给上层拒答
        if not any(ranked.values()):
            return []

        # ---------- 融合 ----------
        if cfg.fusion == "weighted":
            fused = self.fuse_weighted(ranked)
        else:
            fused = self.fuse_rrf(ranked, cfg.rrf_k)

        # ---------- 范围过滤 ----------
        # 课程归属只存在 documents 表，chunk 上没有冗余字段，
        # 因此先从「该课程已发布单元」反查允许的 unit_id 集合，再做集合过滤。
        # 放在融合之后统一过滤，保证三路召回口径一致；代价是可能挤占少量名额，
        # 首版语料规模（数百分片）下可接受，已登记进 README「已知取舍」。
        if course_id:
            try:
                allowed_units = {u.id for u in self._unit_repo.list_published_by_course(course_id)}
            except AppError:
                self._last_degraded = True
                allowed_units = set()
            if allowed_units:
                fused = [
                    c
                    for c in fused
                    if c.knowledge_unit_id is not None and c.knowledge_unit_id in allowed_units
                ]
            # 允许集合为空时不加过滤：宁可多召回，也不要因为课程没发布内容而全盘拒答

        if chapter:
            unit_ids = [c.knowledge_unit_id for c in fused if c.knowledge_unit_id is not None]
            try:
                units = {u.id: u for u in self._unit_repo.get_many(list(set(unit_ids)))}
            except AppError:
                self._last_degraded = True
                units = {}
            if units:
                fused = [
                    c
                    for c in fused
                    if c.knowledge_unit_id in units
                    and chapter in (units[c.knowledge_unit_id].chapter or "")
                ]

        # ---------- 去重（相邻切片高度重叠时只留高分） ----------
        fused = self.dedup(fused, cfg.dedup_iou_threshold)

        return fused[:limit]

    def rerank(
        self,
        query: str,
        candidates: list[RetrievalCandidate],
        top_n: int = 5,
    ) -> list[RetrievalCandidate]:
        """轻量重排并截断到 top_n；重排超时直接取融合结果前 top_n。

        当前为 mock 重排（课程作业口径）：
            score = 0.6 × 查询字符覆盖率 + 0.4 × 归一化融合分（+ 精确命中加成）
        两个信号同向即可：字面覆盖负责「答得准」，融合分负责「语义相关」。
        输出仍落在 [0,1]，使 τ=0.62 这条阈值保持区分度。

        接入真实交叉编码器（bge-reranker / ColBERT）的位置在此：
            1) 把 (query, cand.content) 成对批量送模型；
            2) 分数 sigmoid 后归一到 [0,1]；
            3) 必须设超时（设计说明书给的是 0.8s），超时直接
               `return candidates[:keep]`，不得阻塞主链路。
        打分与截断写在同一方法里，正是为了让超时分支能就地降级。
        """
        if not candidates:
            return []
        keep = max(1, int(top_n))

        # 注意：本方法会**就地重写**入参候选的 score（重排分即最终判定分），
        # 因此调用方拿到返回值后不必再 copy，直接用它做 τ 判定与引用装配即可。

        # 融合分归一化基准：RRF 分值绝对值很小（约 0.01~0.05），必须按本轮最大值缩放，
        # 否则 0.4 这一项几乎不起作用，重排会退化成纯字面覆盖。
        max_fused = max((float(c.score) for c in candidates), default=0.0) or 1.0

        # 覆盖率只看实义字：标点与「什么/是/的」这类虚字会把分母撑大，
        # 让正确切片刚好跌破 τ=0.62，出现「明明有答案却拒答」的假阴性。
        query_chars = _meaningful_chars(query)
        if not query_chars:
            return candidates[:keep]

        scored: list[tuple[float, RetrievalCandidate]] = []
        for cand in candidates:
            content = cand.content or ""
            content_chars = _meaningful_chars(content)
            # 字符级覆盖率而非精确子串：中文同义表达常换字序，字符覆盖更宽容
            coverage = len(query_chars & content_chars) / len(query_chars)
            fused_norm = float(cand.score) / float(max_fused)
            score = 0.6 * coverage + 0.4 * fused_norm
            # 原文完整包含问题：强相关信号，给少量加成但不超过 1.0
            if query.strip() and query.strip() in content:
                score += 0.1
            # 正文度惩罚：PPT 目录页/动画叠字页没有一句完整话，
            # 但关键词密度极高，不压下去就会「答非所问且全是碎片」
            if body_quality(content) < 0.25:
                score *= 0.6
            score = min(1.0, max(0.0, score))
            cand.score = round(score, 4)
            scored.append((score, cand))

        scored.sort(key=lambda item: item[0], reverse=True)
        return [cand for _, cand in scored[:keep]]

    # ------------------------------------------------------------------
    # 三路召回
    # ------------------------------------------------------------------
    def recall_keyword(self, query: str, top_k: int, **filters: Any) -> list[RetrievalCandidate]:
        """关键词路召回（jieba 分词后交给 chunk_repo）。

        分数处理：MySQL FULLTEXT 的相关度是无上界浮点数（可能 0.3，也可能 20+），
        按本路最大值归一化到 [0,1]；否则加权融合时它会把另两路彻底压死。
        """
        rows = self._chunk_repo.keyword_search(query, top_k, **filters)
        if not rows:
            return []

        raw_max = max((float(score) for _, score in rows), default=0.0) or 1.0
        candidates: list[RetrievalCandidate] = []
        for rank, (chunk, score) in enumerate(rows, start=1):
            candidates.append(
                RetrievalCandidate(
                    chunk_id=chunk.id,
                    document_id=chunk.document_id,
                    knowledge_unit_id=chunk.knowledge_unit_id,
                    content=chunk.content or "",
                    page_no=chunk.page_no,
                    anchor=chunk.anchor,
                    # 归一化 + 名次双写：加权融合用 score，RRF 用 ranks
                    score=round(float(score) / raw_max, 4),
                    ranks={RetrievalChannel.KEYWORD.value: rank},
                )
            )
        return candidates

    def recall_vector(self, query: str, top_k: int, **filters: Any) -> list[RetrievalCandidate]:
        """向量路召回（embed_query → vector_repo.search → chunk_repo 回表）。

        异常一律降级为「本路无结果」，不向上抛：
        - 嵌入模型不可用（bge 权重没下载 / 内存不足）→ []
        - FAISS 索引未加载 / 维度不符 → []
        - 索引为空（冷启动还没灌向量）→ []
        retrieve() 不需要区分这几种情况：只要关键词路还在，问答就能继续。
        """
        try:
            vector = self._embedding.embed_query(query)
        except Exception:
            # 嵌入失败：向量路直接空缺，这是设计要求的降级路径
            self._last_degraded = True
            return []

        try:
            hits = self._vector_repo.search(vector, int(top_k))
        except AppError:
            # 向量检索失败（索引缺失/损坏）：只走关键词检索
            self._last_degraded = True
            return []

        if not hits:
            # 空索引不是错误，只是还没灌数据
            return []

        # 先按 id 回表取正文；get_many 保序，这里仍用字典映射一次以防重复 id 打乱顺序
        chunk_map = {c.id: c for c in self._chunk_repo.get_many([h.vector_id for h in hits])}
        min_score = float(self._config.vector.min_score)

        candidates: list[RetrievalCandidate] = []
        for rank, hit in enumerate(hits, start=1):
            # 低于配置下限的视为噪声：这一步能显著减少弱相关对拒答判定的稀释
            if float(hit.score) < min_score:
                continue
            chunk = chunk_map.get(hit.vector_id)
            if chunk is None:
                # 向量在库里但切片已删（上次删除中断留下的孤儿向量）→ 跳过
                continue
            candidates.append(
                RetrievalCandidate(
                    chunk_id=chunk.id,
                    document_id=chunk.document_id,
                    knowledge_unit_id=chunk.knowledge_unit_id,
                    content=chunk.content or "",
                    page_no=chunk.page_no,
                    anchor=chunk.anchor,
                    score=round(min(1.0, max(0.0, float(hit.score))), 4),
                    ranks={RetrievalChannel.VECTOR.value: rank},
                )
            )
        return candidates

    def recall_graph(self, query: str, top_k: int, **filters: Any) -> list[RetrievalCandidate]:
        """图谱路召回（节点名匹配 → 邻域单元 → 其切片）。

        为什么需要这一路：课程问题常以概念名提问（「用例图和流程图的区别」），
        字面检索容易只命中其中一半，图谱能把「对比 / 易混」关系的另一半带进来。

        分数设计（手工可解释，避免再引入一个待调参数）：
        - 节点名直接命中所属单元：0.90
        - 一阶邻居（先修 / 对比 / 易混）所属单元：0.70
        - 之后按名次轻微衰减，下限 0.30
        """
        limit = max(1, int(top_k))
        try:
            nodes = self._kg_repo.search_by_name(
                query, min(limit, int(self._config.kg.max_nodes_per_query))
            )
        except AppError:
            self._last_degraded = True
            return []
        if not nodes:
            return []

        # 收集 (unit_id → base_score)：只取前 3 个命中节点，防止热门概念把候选池撑爆
        unit_scores: dict[int, float] = {}
        for node in nodes[:3]:
            if node.knowledge_unit_id:
                unit_scores[node.knowledge_unit_id] = max(
                    unit_scores.get(node.knowledge_unit_id, 0.0), 0.90
                )
            try:
                # 图谱路只走一阶邻域：两跳容易把无关章节带进来，反而降低精度
                neighbours = self._kg_repo.neighbors(node.id, None, 1)
            except AppError:
                # 邻域失败不影响「直接命中」那部分
                self._last_degraded = True
                neighbours = []
            for neighbour in neighbours:
                if not neighbour.knowledge_unit_id:
                    continue
                unit_scores[neighbour.knowledge_unit_id] = max(
                    unit_scores.get(neighbour.knowledge_unit_id, 0.0), 0.70
                )

        if not unit_scores:
            return []

        candidates: list[RetrievalCandidate] = []
        for rank, (unit_id, base_score) in enumerate(
            sorted(unit_scores.items(), key=lambda kv: kv[1], reverse=True), start=1
        ):
            if len(candidates) >= limit:
                break
            try:
                chunks = self._chunk_repo.list_by_unit(unit_id)
            except AppError:
                self._last_degraded = True
                continue
            # 每个单元只取前 2 片：图谱路的职责是「补上下文」，不是「抢名额」
            for chunk in chunks[:2]:
                if len(candidates) >= limit:
                    break
                decay = max(0.30, base_score - 0.02 * (rank - 1))
                candidates.append(
                    RetrievalCandidate(
                        chunk_id=chunk.id,
                        document_id=chunk.document_id,
                        knowledge_unit_id=chunk.knowledge_unit_id,
                        content=chunk.content or "",
                        page_no=chunk.page_no,
                        anchor=chunk.anchor,
                        score=round(float(decay), 4),
                        ranks={RetrievalChannel.GRAPH.value: len(candidates) + 1},
                    )
                )
        return candidates

    # ------------------------------------------------------------------
    # 融合
    # ------------------------------------------------------------------
    def fuse_rrf(
        self, ranked_lists: dict[str, list[RetrievalCandidate]], k: int = 60
    ) -> list[RetrievalCandidate]:
        """倒数排名融合，未进入某路的候选不计该路贡献。

        S(i) = Σ_r 1 / (k + rank_r(i))，rank 从 1 开始，k 默认 60。

        相比加权求和的好处（设计说明书 3.4 节）：
        三路分数量纲不同（FULLTEXT 无上界、余弦在 [0,1]、图谱是人工分值），
        RRF 只看名次，天然免疫量纲差异，参数只有 k，跨课程语料可直接复用。
        """
        safe_k = max(1, int(k))
        merged: dict[int, RetrievalCandidate] = {}

        for channel, items in ranked_lists.items():
            for rank, cand in enumerate(items, start=1):
                target = merged.get(cand.chunk_id)
                if target is None:
                    # 首次出现：以该候选为模板重建实例，score 从 0 起累加，
                    # 避免把某一路的原始分（可能 > 1 或远小于 1）带进融合结果
                    target = RetrievalCandidate(
                        chunk_id=cand.chunk_id,
                        document_id=cand.document_id,
                        knowledge_unit_id=cand.knowledge_unit_id,
                        content=cand.content,
                        page_no=cand.page_no,
                        anchor=cand.anchor,
                        score=0.0,
                        ranks={},
                    )
                    merged[cand.chunk_id] = target
                target.score += 1.0 / (safe_k + rank)
                # 同一候选在多路出现时保留最好名次，便于排查「为什么它排第一」
                previous = target.ranks.get(channel)
                target.ranks[channel] = rank if previous is None else min(previous, rank)

        result = sorted(merged.values(), key=lambda c: c.score, reverse=True)
        for cand in result:
            cand.score = round(cand.score, 6)
        return result

    def fuse_weighted(self, ranked_lists: dict[str, list[RetrievalCandidate]]) -> list[RetrievalCandidate]:
        """加权求和融合（需要先做分数归一化）。

        config 只给了向量 / 关键词两路权重；图谱路按 0.5 固定参与
        （它本就是补召回，不该与主路同权）。三路权重不做强制归一，
        因为「三路都弱」本身应体现为低总分，从而触发拒答。
        """
        weights = {
            RetrievalChannel.VECTOR.value: float(self._config.retrieval.weight_vector),
            RetrievalChannel.KEYWORD.value: float(self._config.retrieval.weight_keyword),
            RetrievalChannel.GRAPH.value: 0.5,
        }
        merged: dict[int, RetrievalCandidate] = {}

        for channel, items in ranked_lists.items():
            if not items:
                continue
            weight = weights.get(channel, 0.5)
            # 每路各自按最大值归一，保证加权时量纲一致
            local_max = max((float(c.score) for c in items), default=0.0) or 1.0
            for rank, cand in enumerate(items, start=1):
                target = merged.get(cand.chunk_id)
                if target is None:
                    target = RetrievalCandidate(
                        chunk_id=cand.chunk_id,
                        document_id=cand.document_id,
                        knowledge_unit_id=cand.knowledge_unit_id,
                        content=cand.content,
                        page_no=cand.page_no,
                        anchor=cand.anchor,
                        score=0.0,
                        ranks={},
                    )
                    merged[cand.chunk_id] = target
                target.score += weight * (float(cand.score) / local_max)
                previous = target.ranks.get(channel)
                target.ranks[channel] = rank if previous is None else min(previous, rank)

        result = sorted(merged.values(), key=lambda c: c.score, reverse=True)
        for cand in result:
            cand.score = round(min(1.0, cand.score), 4)
        return result

    def dedup(
        self, candidates: list[RetrievalCandidate], iou_threshold: float = 0.8
    ) -> list[RetrievalCandidate]:
        """按文本相似度去重，相邻重叠切片只保留高分者。

        判据是「字符二元组集合的 Jaccard」，而不是简单相等判断：
        切片设置了 80 字重叠，同一段内容常以「前一片结尾 + 后一片开头」的形式
        同时出现在两个候选里，字符二元组能识别这种重叠，也顺带能压低
        图谱路与关键词路对同一段落的重要命中。
        """
        if not candidates:
            return []
        threshold = max(0.0, min(1.0, float(iou_threshold)))

        kept: list[RetrievalCandidate] = []
        kept_grams: list[set[str]] = []

        # 先按分数降序，保证「保留高分者」这一语义天然成立
        for cand in sorted(candidates, key=lambda c: c.score, reverse=True):
            text = (cand.content or "").strip()
            if not text:
                continue
            grams = {text[i : i + 2] for i in range(len(text) - 1)} if len(text) > 1 else {text}
            duplicate = False
            for existing in kept_grams:
                if not grams or not existing:
                    continue
                inter = len(grams & existing)
                union = len(grams | existing)
                if union and inter / union >= threshold:
                    duplicate = True
                    break
            if duplicate:
                # 重复片段直接丢弃，它的名次信息已无意义
                continue
            kept.append(cand)
            kept_grams.append(grams)

        return kept

    # ------------------------------------------------------------------
    # 辅助能力
    # ------------------------------------------------------------------
    def expand_neighbors(
        self, unit_id: int, relation: str | None = None, hops: int = 1
    ) -> list[int]:
        """邻域扩展：返回相关单元 id，供追问与对比补全上下文。

        典型用法：学生问「那它和流程图有什么区别」，指代对象是上一轮的「用例图」，
        编排层用本方法拿到「对比 / 易混」邻居，再交给 recall_vector 补召回。

        :return: 相关单元 id 列表（不含起点自身）；任何异常返回 []，绝不阻断问答
        """
        try:
            node = self._kg_repo.get_node_by_unit(unit_id)
        except AppError:
            self._last_degraded = True
            return []
        if node is None:
            # 该单元还没建图谱节点，属正常情况（图谱是可选增强）
            return []

        try:
            neighbours = self._kg_repo.neighbors(
                node.id, relation, max(1, min(int(hops), int(self._config.kg.max_hops)))
            )
        except AppError:
            self._last_degraded = True
            return []

        unit_ids: list[int] = []
        for neighbour in neighbours:
            if neighbour.knowledge_unit_id and neighbour.knowledge_unit_id != unit_id:
                if neighbour.knowledge_unit_id not in unit_ids:
                    unit_ids.append(neighbour.knowledge_unit_id)
        return unit_ids

    def summarize_scores(self, candidates: list[RetrievalCandidate]) -> tuple[float, int, float]:
        """返回 (最高分, 相关片段数, 平均分)，供阈值判定与日志埋点。

        「相关片段数」口径是 score ≥ τ 的条数，与设计说明书 3.4 节的双条件判定一致：
        只有 1 条高分片段时仍应拒答——缺少第二处佐证，答案容易放大单一片段的偏差。
        """
        if not candidates:
            return 0.0, 0, 0.0
        scores = [float(c.score) for c in candidates]
        max_score = max(scores)
        avg_score = sum(scores) / len(scores)
        relevant = sum(1 for s in scores if s >= self._tau)
        return round(max_score, 4), int(relevant), round(avg_score, 4)

    def build_context(self, candidates: list[RetrievalCandidate], max_chars: int) -> str:
        """把候选拼成带 [1][2] 编号的上下文块，超预算按分数截断。

        格式约定（生成阶段靠这个编号写 ${cN} 占位符，改格式必须同步改 Prompt）：

            [1] 文档3 · 第12页
            原文……

        预算策略：整块累加，超出 max_chars 就停止，不截断单个片段——
        半句话进 Prompt 比不给更容易诱发模型胡编。
        """
        if not candidates:
            return ""
        budget = max(0, int(max_chars))
        blocks: list[str] = []
        used = 0

        for index, cand in enumerate(candidates, start=1):
            page = f"第{cand.page_no}页" if cand.page_no else "页码未知"
            header = f"[{index}] 文档{cand.document_id} · {page}"
            body = (cand.content or "").strip()
            block = f"{header}\n{body}"
            # 至少放一条：否则 max_chars 配得太小会导致上下文永远为空
            if blocks and used + len(block) > budget:
                break
            blocks.append(block)
            used += len(block)

        return "\n\n".join(blocks)
