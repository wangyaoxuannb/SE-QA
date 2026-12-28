# ── 文件说明 ────────────────────────────────────────────────
# 所在层：服务层（service 业务逻辑）：所有业务流程都写在这一层
# 干什么：问答编排服务（对应设计的「问答编排服务 / 问答控制器」）。
# ────────────────────────────────────────────────────────────
"""【服务层】问答编排服务（对应设计的「问答编排服务 / 问答控制器」）。

一条完整链路：
校验 → 读上下文 → 检索 → 阈值判定 → 生成 → 引用装配 → 写日志。
本类只做编排与判定，算法细节全部委托给 retrieval_service 与 generation_service。

分层纪律（本模块最容易破的一条）：
- 只调用 repositories 的 Protocol 方法，不出现任何 SQL / session / cursor；
- 不 import faiss、不 import pymysql；
- 生成与检索都通过注入的下游服务，本类不关心它们内部怎么取数。

降级语义（与设计说明书 5.2 节对齐）：
- 检索超时/失败 → 候选置空 → 走拒答分支，链路不崩；
- 生成超时/上游不可用 → 用检索片段拼摘要，decision 记「降级」，答案照常返回；
- 降级不是异常：全部收敛成 AskResult.degraded 标记，接口层无需 try/except。
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import time
from collections.abc import AsyncIterator

from app.core.config import AppConfig
from app.core.exceptions import (
    AppError,
    GenerationTimeoutError,
    NotFoundError,
    PermissionDeniedError,
    QuotaExceededError,
    UpstreamError,
)
from app.models.enums import (
    AnswerDecision,
    MessageRole,
    MessageStatus,
)
from app.models.orm.message import Message
from app.models.schemas.chat import (
    AskRequest,
    AskResult,
    CitationPayload,
    MessageOut,
    SessionOut,
)
from app.repositories.interfaces import (
    CitationRepositoryProtocol,
    MessageRepositoryProtocol,
    SessionRepositoryProtocol,
)
from app.services.generation_service import GenerationService
from app.services.retrieval_service import RetrievalService

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 超时预算（设计说明书 5.2 节：检索 1.5s、重排 0.8s、生成 6s 转摘要）
# 这三项在 config.yaml 里没有独立键，先以模块常量落地；
# 生成超时复用 config.llm.timeout，不在此处硬编码。
# ---------------------------------------------------------------------------
_RETRIEVAL_TIMEOUT_S: float = 1.5
_RERANK_TIMEOUT_S: float = 0.8

# 入口黑名单：课程作业场景下最典型的「求代写」类提问，命中即拒答（不是 500，是业务拒答）
_BLOCKED_KEYWORDS: tuple[str, ...] = ("代写", "代考", "替考", "作弊", "帮我写作业")

# 会话标题截断长度：首问前 30 字（与设计说明书会话列表展示口径一致）
_TITLE_MAX_CHARS: int = 30


class ChatService:
    """问答编排：会话续接、阈值判定、降级处理。"""

    def __init__(
        self,
        session_repo: SessionRepositoryProtocol,
        message_repo: MessageRepositoryProtocol,
        citation_repo: CitationRepositoryProtocol,
        retrieval_service: RetrievalService,
        generation_service: GenerationService,
        config: AppConfig,
    ) -> None:
        """注入仓库、两个下游服务与配置。"""
        self._session_repo = session_repo
        self._message_repo = message_repo
        # citation_repo 由生成服务持有并负责落库，这里保留引用是为了
        # 后续「/api/citation/{id} 跳转」与统计口径复用同一仓库实例，本类不直接调用。
        self._citation_repo = citation_repo
        self._retrieval = retrieval_service
        self._generation = generation_service
        self._config = config

        # 阈值与上下文窗口预取：这些值在单次进程生命周期内不变，
        # 避免每个请求做属性链访问；改配置需重启（容器重建）。
        self._tau: float = float(config.retrieval.tau)
        self._min_relevant: int = int(config.retrieval.min_relevant_count)
        self._max_history_turns: int = int(config.session.max_history_turns)
        self._history_chars: int = int(config.session.max_context_chars)
        self._generation_timeout: float = float(config.llm.timeout)

        # 运行期计数（/health 与学情看板可直接读，不落库、不阻塞请求）
        self._counter_answered: int = 0
        self._counter_refused: int = 0
        self._counter_degraded: int = 0

    # ------------------------------------------------------------------
    # 主流程
    # ------------------------------------------------------------------
    async def ask(self, user_id: int, request: AskRequest) -> AskResult:
        """非流式问答主流程。"""
        started = time.perf_counter()

        # ---------- 1. 入口校验 ----------
        # 放在最前面：非法问题不该浪费一次建会话与三路召回
        self.validate_question(request.question)
        question = request.question.strip()
        cfg = self._config
        degraded = False

        # ---------- 2. 会话续接（无 session_id 则新建） ----------
        if request.session_id is not None:
            session = self._session_repo.get(request.session_id)
            if session is None or session.is_deleted:
                raise NotFoundError("会话不存在或已删除（Session not found or deleted）")
            if session.user_id != user_id:
                # 越权访问按「不存在」处理会掩盖问题，这里明确 403 语义
                raise PermissionDeniedError("无权访问他人会话（No permission to access others' sessions）")
        else:
            # 配额校验复用 list_by_user 的 total，不额外给仓库加方法
            _, total = self._session_repo.list_by_user(user_id, 1, 1)
            if total >= int(cfg.session.max_sessions_per_user):
                raise QuotaExceededError("会话数量已达上限，请先删除历史会话（Session limit reached, delete some history sessions first）")
            session = self._session_repo.create(
                user_id,
                question[:_TITLE_MAX_CHARS] or "新会话（New Session）",
                request.course_id,
            )
        session_id = int(session.id)

        # ---------- 3. 取上下文（必须在写入本轮问句之前） ----------
        # 顺序很重要：list_recent 会把刚落库的问句也带回来，先取后写才不会自我重复
        history = self.build_context(session_id, self._max_history_turns)

        # 落库本轮问句：即使后面检索/生成失败，用户提问也必须留痕
        user_message = self._message_repo.add(
            Message(
                session_id=session_id,
                role=MessageRole.USER.value,
                content=question,
                status=MessageStatus.COMPLETED.value,
            )
        )
        retrieve_started = time.perf_counter()

        # ---------- 4. 检索 + 重排（带超时与降级） ----------
        # retrieve() 是同步阻塞调用（里面走 MySQL），必须丢线程池才能被 wait_for 打断；
        # 注意：这里 await 到结束才继续，仓库的 Session 不会被两个线程并发使用。
        try:
            candidates = await asyncio.wait_for(
                asyncio.to_thread(
                    self._retrieval.retrieve,
                    question,
                    course_id=request.course_id,
                    chapter=request.chapter,
                ),
                timeout=_RETRIEVAL_TIMEOUT_S,
            )
        except (asyncio.TimeoutError, AppError) as exc:
            # 检索整体不可用：不抛穿，直接当「没检索到」处理 → 走拒答
            logger.warning("检索失败或超时，转拒答分支: %s", exc)
            candidates = []
            degraded = True

        if candidates:
            try:
                candidates = await asyncio.wait_for(
                    asyncio.to_thread(
                        self._retrieval.rerank,
                        question,
                        candidates,
                        int(cfg.retrieval.rerank_top_n),
                    ),
                    timeout=_RERANK_TIMEOUT_S,
                )
            except (asyncio.TimeoutError, AppError) as exc:
                # 重排超时按设计说明书「直接取融合结果前 N 条」降级，不影响判定
                logger.warning("重排超时，退回融合结果: %s", exc)
                candidates = candidates[: int(cfg.retrieval.rerank_top_n)]
                degraded = True

        retrieve_ms = int((time.perf_counter() - retrieve_started) * 1000)

        # 检索内部把「某一路挂了」记在自己的 _last_degraded 上（不抛异常），
        # 这里只读一眼以便对外如实标注 degraded；等签名允许时它会升级成公开属性。
        if getattr(self._retrieval, "_last_degraded", False):
            degraded = True

        # ---------- 5. 阈值判定 ----------
        max_score, relevant_count, _avg_score = self._retrieval.summarize_scores(candidates)
        if not self.judge(max_score, relevant_count):
            # ---- 拒答分支：不调用大模型，省算力也避免无依据作答 ----
            answer = self._generation.build_refusal(question, None)
            latency_ms = int((time.perf_counter() - started) * 1000)
            assistant = self._message_repo.add(
                Message(
                    session_id=session_id,
                    role=MessageRole.ASSISTANT.value,
                    content=answer,
                    status=MessageStatus.COMPLETED.value,
                    max_score=max_score,
                    latency_ms=latency_ms,
                    retrieve_ms=retrieve_ms,
                )
            )
            self._session_repo.touch(session_id)
            self._counter_refused += 1
            self._persist_log(
                session_id,
                int(assistant.id),
                max_score=max_score,
                relevant_count=float(relevant_count),
                retrieve_ms=float(retrieve_ms),
                latency_ms=float(latency_ms),
            )
            logger.info(
                "问答拒答 session=%s user_msg=%s max_score=%.4f relevant=%d",
                session_id,
                user_message.id,
                max_score,
                relevant_count,
            )
            return AskResult(
                message_id=int(assistant.id),
                session_id=session_id,
                answer=answer,
                decision=AnswerDecision.REFUSE,
                max_score=max_score,
                citations=[],
                latency_ms=latency_ms,
                degraded=degraded,
            )

        # ---------- 6. 生成（先建占位消息拿到 message_id，引用才能挂到它上面） ----------
        context = self._retrieval.build_context(candidates, int(cfg.retrieval.max_context_chars))
        prompt = self._generation.build_prompt(question, context, history)
        placeholder = self._message_repo.add(
            Message(
                session_id=session_id,
                role=MessageRole.ASSISTANT.value,
                content="",
                status=MessageStatus.GENERATING.value,
                max_score=max_score,
                retrieve_ms=retrieve_ms,
            )
        )
        message_id = int(placeholder.id)
        citations: list[CitationPayload] = []
        decision = AnswerDecision.ANSWER
        raw_answer = ""

        try:
            # 非流式生成：生成服务内部负责文本落库与引用绑定
            result = await asyncio.wait_for(
                self._generation.generate(prompt, message_id),
                timeout=self._generation_timeout,
            )
            if result is None:
                raise UpstreamError("生成服务未返回结果（Generation service returned no result）")
            raw_answer = result.answer or ""
        except (asyncio.TimeoutError, GenerationTimeoutError, UpstreamError, AppError) as exc:
            # ---- 降级：生成不可用时用检索片段做摘要，仍然给用户一个可用的答案 ----
            logger.warning("生成失败或超时，转检索摘要降级: %s", exc)
            decision = AnswerDecision.DEGRADED
            degraded = True
            try:
                raw_answer = self._generation.fallback_summary(candidates, question)
            except AppError:
                # 连摘要都拼不出来（理论上不会），才允许答案为空占位
                raw_answer = ""

        # ---------- 7. 引用装配与二次校验 ----------
        # 装配：${cN} → [N]，生成 CitationPayload 并落库
        # 校验：剔除定位不到的引用，并在原句标注「依据不足」
        try:
            answer, citations = self._generation.bind_citations(raw_answer, candidates, message_id)
            answer, citations = self._generation.validate_citations(answer, citations)
        except AppError as exc:
            # 引用链路出问题不能连累正文：保留原答案，标注降级，引用置空由前端隐藏角标
            logger.warning("引用装配/校验失败，保留正文: %s", exc)
            answer = raw_answer
            citations = []
            degraded = True

        # ---------- 8. 收口：回填状态与耗时、刷新会话、打点 ----------
        latency_ms = int((time.perf_counter() - started) * 1000)
        self._message_repo.update_status(
            message_id,
            MessageStatus.COMPLETED.value,
            content=answer,
            max_score=max_score,
            latency_ms=latency_ms,
            retrieve_ms=retrieve_ms,
        )
        self._session_repo.touch(session_id)
        if decision is AnswerDecision.DEGRADED:
            self._counter_degraded += 1
        else:
            self._counter_answered += 1
        self._persist_log(
            session_id,
            message_id,
            max_score=max_score,
            relevant_count=float(relevant_count),
            retrieve_ms=float(retrieve_ms),
            latency_ms=float(latency_ms),
        )

        return AskResult(
            message_id=message_id,
            session_id=session_id,
            answer=answer,
            decision=decision,
            max_score=max_score,
            citations=citations,
            latency_ms=latency_ms,
            degraded=degraded,
        )

    async def ask_stream(self, user_id: int, request: AskRequest) -> AsyncIterator[str]:
        """流式问答：按 SSE 事件（token / citation / done / error）产出。"""
        started = time.perf_counter()
        degraded = False

        # SSE 输出的是纯文本行，本生成器内部任何异常都必须转成 event: error，
        # 不能让异常穿出 StreamingResponse——那样客户端只会看到连接中断。

        # ---------- 1~3. 校验、会话、上下文（与非流式同构，未抽公共方法是为了保住既有签名） ----------
        try:
            self.validate_question(request.question)
            question = request.question.strip()
            cfg = self._config

            if request.session_id is not None:
                session = self._session_repo.get(request.session_id)
                if session is None or session.is_deleted:
                    raise NotFoundError("会话不存在或已删除（Session not found or deleted）")
                if session.user_id != user_id:
                    raise PermissionDeniedError("无权访问他人会话（No permission to access others' sessions）")
            else:
                _, total = self._session_repo.list_by_user(user_id, 1, 1)
                if total >= int(cfg.session.max_sessions_per_user):
                    raise QuotaExceededError("会话数量已达上限，请先删除历史会话（Session limit reached, delete some history sessions first）")
                session = self._session_repo.create(
                    user_id,
                    question[:_TITLE_MAX_CHARS] or "新会话（New Session）",
                    request.course_id,
                )
            session_id = int(session.id)
            history = self.build_context(session_id, self._max_history_turns)
            self._message_repo.add(
                Message(
                    session_id=session_id,
                    role=MessageRole.USER.value,
                    content=question,
                    status=MessageStatus.COMPLETED.value,
                )
            )
        except AppError as exc:
            # 连会话都没建成：只回 error 事件，不做 done（前端据 error 收尾）
            logger.warning("流式问答前置校验失败: %s", exc)
            yield (
                "event: error\ndata: "
                + json.dumps({"message": getattr(exc, "message", "请求校验失败（Request validation failed）")}, ensure_ascii=False)
                + "\n\n"
            )
            return

        # ---------- 4. 检索 + 重排 ----------
        retrieve_started = time.perf_counter()
        try:
            candidates = await asyncio.wait_for(
                asyncio.to_thread(
                    self._retrieval.retrieve,
                    question,
                    course_id=request.course_id,
                    chapter=request.chapter,
                ),
                timeout=_RETRIEVAL_TIMEOUT_S,
            )
        except (asyncio.TimeoutError, AppError) as exc:
            logger.warning("流式检索失败或超时，转拒答分支: %s", exc)
            candidates = []
            degraded = True

        if candidates:
            try:
                candidates = await asyncio.wait_for(
                    asyncio.to_thread(
                        self._retrieval.rerank,
                        question,
                        candidates,
                        int(cfg.retrieval.rerank_top_n),
                    ),
                    timeout=_RERANK_TIMEOUT_S,
                )
            except (asyncio.TimeoutError, AppError) as exc:
                logger.warning("流式重排超时，退回融合结果: %s", exc)
                candidates = candidates[: int(cfg.retrieval.rerank_top_n)]
                degraded = True

        retrieve_ms = int((time.perf_counter() - retrieve_started) * 1000)
        max_score, relevant_count, _avg = self._retrieval.summarize_scores(candidates)
        if getattr(self._retrieval, "_last_degraded", False):
            degraded = True

        # ---------- 5. 拒答分支：先用 token 事件“流”出拒答文案，再补 done ----------
        if not self.judge(max_score, relevant_count):
            answer = self._generation.build_refusal(question, None)
            latency_ms = int((time.perf_counter() - started) * 1000)
            assistant = self._message_repo.add(
                Message(
                    session_id=session_id,
                    role=MessageRole.ASSISTANT.value,
                    content=answer,
                    status=MessageStatus.COMPLETED.value,
                    max_score=max_score,
                    latency_ms=latency_ms,
                    retrieve_ms=retrieve_ms,
                )
            )
            message_id = int(assistant.id)
            self._session_repo.touch(session_id)
            self._counter_refused += 1
            self._persist_log(
                session_id,
                message_id,
                max_score=max_score,
                relevant_count=float(relevant_count),
                retrieve_ms=float(retrieve_ms),
                latency_ms=float(latency_ms),
            )
            yield "event: token\ndata: " + json.dumps({"text": answer}, ensure_ascii=False) + "\n\n"
            done = AskResult(
                message_id=message_id,
                session_id=session_id,
                answer=answer,
                decision=AnswerDecision.REFUSE,
                max_score=max_score,
                citations=[],
                latency_ms=latency_ms,
                degraded=degraded,
            )
            yield "event: done\ndata: " + done.model_dump_json() + "\n\n"
            return

        # ---------- 6. 生成占位消息 ----------
        context = self._retrieval.build_context(candidates, int(cfg.retrieval.max_context_chars))
        prompt = self._generation.build_prompt(question, context, history)
        placeholder = self._message_repo.add(
            Message(
                session_id=session_id,
                role=MessageRole.ASSISTANT.value,
                content="",
                status=MessageStatus.GENERATING.value,
                max_score=max_score,
                retrieve_ms=retrieve_ms,
            )
        )
        message_id = int(placeholder.id)
        decision = AnswerDecision.ANSWER

        # ---------- 7. 逐段产出 token ----------
        buffer: list[str] = []
        stream_failed = False
        try:
            # generate_stream 是异步生成器：整体套 wait_for 无效，
            # 因此对「每次取下一段」单独设预算，剩余时间 = 总超时 - 已用时间。
            agen = self._generation.generate_stream(prompt, message_id)
            deadline = time.perf_counter() + self._generation_timeout
            while True:
                remaining = deadline - time.perf_counter()
                if remaining <= 0:
                    raise asyncio.TimeoutError("生成总时长超出预算")
                try:
                    piece = await asyncio.wait_for(agen.__anext__(), timeout=remaining)
                except StopAsyncIteration:
                    break
                if not piece:
                    continue
                buffer.append(piece)
                yield "event: token\ndata: " + json.dumps({"text": piece}, ensure_ascii=False) + "\n\n"
        except (asyncio.TimeoutError, GenerationTimeoutError, UpstreamError, AppError) as exc:
            # 已吐出的 token 不回收（前端已渲染），后续按「降级」补全语义
            logger.warning("流式生成中断，转降级: %s", exc)
            stream_failed = True
            degraded = True
            decision = AnswerDecision.DEGRADED
            try:
                tail = self._generation.fallback_summary(candidates, question)
            except AppError:
                tail = ""
            if tail:
                buffer.append(tail)
                yield "event: token\ndata: " + json.dumps({"text": tail}, ensure_ascii=False) + "\n\n"

        # ---------- 8. 引用装配（角标事件在 token 之后统一发，避免前端先画后改） ----------
        raw_answer = "".join(buffer)
        citations: list[CitationPayload] = []
        try:
            answer, citations = self._generation.bind_citations(raw_answer, candidates, message_id)
            answer, citations = self._generation.validate_citations(answer, citations)
        except AppError as exc:
            logger.warning("流式引用装配失败，保留正文: %s", exc)
            answer = raw_answer
            citations = []
            degraded = True

        for payload in citations:
            yield "event: citation\ndata: " + payload.model_dump_json() + "\n\n"

        # ---------- 9. 收口 ----------
        latency_ms = int((time.perf_counter() - started) * 1000)
        final_status = MessageStatus.FAILED if stream_failed and not answer else MessageStatus.COMPLETED
        try:
            self._message_repo.update_status(
                message_id,
                final_status.value,
                content=answer,
                max_score=max_score,
                latency_ms=latency_ms,
                retrieve_ms=retrieve_ms,
            )
            self._session_repo.touch(session_id)
        except AppError as exc:
            # 收口失败不影响已经流出的答案，只记日志（下次请求会看到状态未终态）
            logger.error("流式问答收口失败 message=%s: %s", message_id, exc)

        if decision is AnswerDecision.DEGRADED:
            self._counter_degraded += 1
        else:
            self._counter_answered += 1
        self._persist_log(
            session_id,
            message_id,
            max_score=max_score,
            relevant_count=float(relevant_count),
            retrieve_ms=float(retrieve_ms),
            latency_ms=float(latency_ms),
        )

        done = AskResult(
            message_id=message_id,
            session_id=session_id,
            answer=answer,
            decision=decision,
            max_score=max_score,
            citations=citations,
            latency_ms=latency_ms,
            degraded=degraded,
        )
        yield "event: done\ndata: " + done.model_dump_json() + "\n\n"

    def create_session(self, user_id: int, title: str | None, course_id: str | None) -> SessionOut:
        """新建会话，标题缺省取首问前 30 字。"""
        # 本方法在「还没有首问」时被调用，取不到问句，故缺省用「新会话」；
        # ask() 里自动建会话时才用问句前 30 字做标题，两者口径已在 README 登记。
        _, total = self._session_repo.list_by_user(user_id, 1, 1)
        if total >= int(self._config.session.max_sessions_per_user):
            raise QuotaExceededError("会话数量已达上限，请先删除历史会话（Session limit reached, delete some history sessions first）")
        entity = self._session_repo.create(user_id, (title or "新会话（New Session）")[:200], course_id)
        return SessionOut(
            id=int(entity.id),
            title=entity.title,
            course_id=entity.course_id,
            turn_count=int(entity.turn_count or 0),
            last_active_at=entity.last_active_at,
        )

    def list_sessions(self, user_id: int, page: int, size: int) -> tuple[list[SessionOut], int]:
        """分页取我的会话。"""
        rows, total = self._session_repo.list_by_user(user_id, max(1, page), max(1, size))
        items = [
            SessionOut(
                id=int(row.id),
                title=row.title,
                course_id=row.course_id,
                turn_count=int(row.turn_count or 0),
                last_active_at=row.last_active_at,
            )
            for row in rows
        ]
        return items, int(total)

    def get_history(self, user_id: int, session_id: int, page: int, size: int) -> list[MessageOut]:
        """取历史消息（校验会话归属）。"""
        session = self._session_repo.get(session_id)
        if session is None or session.is_deleted:
            raise NotFoundError("会话不存在或已删除（Session not found or deleted）")
        if session.user_id != user_id:
            raise PermissionDeniedError("无权访问他人会话（No permission to access others' sessions）")

        rows, _total = self._message_repo.list_page(session_id, max(1, page), max(1, size))
        return [
            MessageOut(
                id=int(row.id),
                role=MessageRole(row.role),
                content=row.content,
                status=MessageStatus(row.status),
                max_score=float(row.max_score) if row.max_score is not None else None,
                latency_ms=row.latency_ms,
                created_at=row.created_at,
            )
            for row in rows
        ]

    def submit_feedback(self, user_id: int, message_id: int, value: int) -> None:
        """写入答案反馈。"""
        message = self._message_repo.get(message_id)
        if message is None:
            raise NotFoundError("消息不存在（Message not found）")
        # 反馈必须落在自己的会话里，防止构造 message_id 给别人的答案刷数据
        session = self._session_repo.get(int(message.session_id))
        if session is None or session.is_deleted:
            raise NotFoundError("会话不存在或已删除（Session not found or deleted）")
        if session.user_id != user_id:
            raise PermissionDeniedError("无权评价他人会话的答案（No permission to rate others' answers）")
        # 取值范围校验在 schema（Literal[1, -1]）已做一次，这里再兜一层，防绕过接口直接调用
        if value not in (1, -1):
            raise AppError("反馈值只能是 1 或 -1（Feedback value must be 1 or -1）")
        self._message_repo.set_feedback(message_id, int(value))

    def stop_generation(self, user_id: int, message_id: int) -> None:
        """标记中止：保留已输出内容，状态置「已中止」。"""
        message = self._message_repo.get(message_id)
        if message is None:
            raise NotFoundError("消息不存在（Message not found）")
        session = self._session_repo.get(int(message.session_id))
        if session is None or session.is_deleted:
            raise NotFoundError("会话不存在或已删除（Session not found or deleted）")
        if session.user_id != user_id:
            raise PermissionDeniedError("无权中止他人会话的生成（No permission to stop others' generation）")
        if message.status != MessageStatus.GENERATING.value:
            # 已终态的消息重复中止直接返回，让前端「停止」按钮幂等
            return
        # 不传 content：中止时不覆盖已流出的正文，只改状态与耗时
        self._message_repo.update_status(
            message_id,
            MessageStatus.STOPPED.value,
            latency_ms=message.latency_ms,
        )

    def build_context(self, session_id: int, turns: int) -> list[dict[str, str]]:
        """取最近 N 轮消息拼上下文，总字数超限则截断但保留最近一轮完整。"""
        limit_turns = max(1, min(int(turns or 1), self._max_history_turns))
        try:
            rows = self._message_repo.list_recent(session_id, limit_turns)
        except AppError as exc:
            # 上下文是「锦上添花」，取不到就用空历史继续作答，不能让问答失败
            logger.warning("读取会话上下文失败 session=%s: %s", session_id, exc)
            return []

        # 从新到旧累加预算：保证最近一轮完整进 Prompt，旧轮次被整轮丢弃（不切半句）
        picked: list[dict[str, str]] = []
        used = 0
        for row in reversed(rows):
            role = row.role.value if hasattr(row.role, "value") else str(row.role)
            if role == MessageRole.SYSTEM.value:
                continue
            content = (row.content or "").strip()
            if not content:
                # 生成中/生成失败的助手消息正文为空，拼进 Prompt 只会产生空轮次
                continue
            if picked and used + len(content) > self._history_chars:
                break
            picked.append({"role": role, "content": content})
            used += len(content)

        picked.reverse()
        return picked

    def judge(self, max_score: float, relevant_count: int) -> bool:
        """阈值判定：maxScore ≥ τ 且相关片段 ≥ 2 才进入作答分支。"""
        # 双条件缺一不可：单条高分片段不足以支撑结构化答案（设计说明书 3.4 节）
        return float(max_score) >= self._tau and int(relevant_count) >= self._min_relevant

    def validate_question(self, question: str) -> None:
        """入口校验：长度、空串、敏感词（如代写/作弊）直接拒答。"""
        if question is None or not question.strip():
            raise AppError("问题不能为空（Question must not be empty）")
        text = question.strip()
        # 上界与 schema 的 max_length=500 对齐，防止绕过接口直接调用
        if len(text) > 500:
            raise AppError("问题长度不能超过 500 字（Question must be within 500 characters）")
        lowered = text.lower()
        for word in _BLOCKED_KEYWORDS:
            if word in lowered:
                # 用 400 语义的 AppError 而不是拒答分支：这类问题不该进检索与日志统计
                raise AppError(f"该问题超出课程答疑范围（命中受限词：{word}）（Out of course scope, blocked keyword: {word}）")

    def _persist_log(self, session_id: int, message_id: int, **fields: float) -> None:
        """异步写问答日志，不阻塞答案返回。"""
        # 这里刻意不碰数据库：
        #   1) 统计指标已通过 message_repo.update_status 写进 messages 表（单一事实来源）；
        #   2) 若在此再开一次写事务，会拉长请求 RT 且在只读从库场景下容易踩锁。
        # 因此本方法只做「可观测性打点」：结构化日志 + 进程内计数，
        # 并丢给默认线程池执行，保证即使日志 handler 阻塞磁盘也不拖慢答案返回。
        payload = {
            "event": "qa_turn",
            "session_id": session_id,
            "message_id": message_id,
            **{k: v for k, v in fields.items()},
        }
        line = json.dumps(payload, ensure_ascii=False)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # 同步上下文（脚本/单测直接调用）下没有事件循环，退化为直接写
            logger.info("qa_turn %s", line)
            return
        try:
            loop.run_in_executor(None, functools.partial(logger.info, "qa_turn %s", line))
        except RuntimeError:
            # 事件循环已关闭（如请求收尾阶段），直接写日志即可
            logger.info("qa_turn %s", line)
