# ── 文件说明 ────────────────────────────────────────────────
# 所在层：服务层（service 业务逻辑）：所有业务流程都写在这一层
# 干什么：生成与引用服务（对应设计的「生成服务 + 引用装配器」）。
# ────────────────────────────────────────────────────────────
"""【服务层】生成与引用服务（对应设计的「生成服务 + 引用装配器」）。

关键约束（DD-02）：
- 生成阶段按片段编号写入 ${c1}、${c2} 占位符，而不是前端事后拼接；
- 装配阶段把占位符替换为引用对象，并校验「每个引用都能定位到真实片段」；
- 校验不通过的答案移除无依据句并标注「该处依据不足」。

编号口径提醒：retrieval_service.build_context 产出的是 `[1] 文档3 · 第12页`，
而占位符是 `${c1}`。两者差一个前缀，本类在 build_prompt 里统一把 `[N]`
改写成 `[cN]`，让模型"看到什么编号就写什么编号"，装配端再按 cN 反查。
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import AsyncIterator
from typing import Any

from app.core.config import AppConfig
from app.core.exceptions import AppError, GenerationTimeoutError, UpstreamError
from app.core.logging import get_logger
from app.core.text import best_sentence, dedupe_repeated_lines
from app.models.enums import AnswerDecision, MessageStatus
from app.models.llm.base import ChatMessage, LLMProvider
from app.models.orm.citation import Citation
from app.models.schemas.chat import AskResult, CitationPayload
from app.repositories.interfaces import (
    ChunkRepositoryProtocol,
    CitationRepositoryProtocol,
    DocumentRepositoryProtocol,
    MessageRepositoryProtocol,
)

logger = get_logger("service.generation")

# 上下文块头部：[1] 文档3 · 第12页
_CONTEXT_HEADER = re.compile(r"^\[(\d+)\]", re.MULTILINE)
# 答案里的占位符 ${c1} / ${ c2 }
_PLACEHOLDER = re.compile(r"\$\{\s*c(\d+)\s*\}")
# 答案里的展示角标 [1]（校验后重排用；排除 markdown 链接 [1](url) 的情况）
_MARKER = re.compile(r"\[(\d+)\](?!\()")
# 引用原文入库存 500 字上限（citations.quote 字段长度）
_QUOTE_MAX = 500

_SYSTEM_PROMPT = """你是《软件工程》课程的知识库助教，只依据给定材料回答。

硬性规则：
1. 只能使用材料中的内容，不得补充材料之外的事实；材料不足时直接说明"材料未覆盖"。
2. 按固定结构作答：定义 / 原文引用 / 通俗解释 / 示例 / 易错点 / 延伸阅读（没有材料支撑的段落省略）。
3. 每条结论后必须紧跟来源占位符，格式为 ${cN}，N 是材料块编号；一处结论引用多条材料就并排写 ${c1}${c2}。
4. 不要自己编造 ${cN} 之外的编号，也不要输出 [1] 这类角标（角标由系统替换）。
5. 面向本科生，语言简洁，避免空话。"""


class GenerationService:
    """提示词组装、流式生成、引用绑定与一致性校验。"""

    def __init__(
        self,
        llm: LLMProvider,
        chunk_repo: ChunkRepositoryProtocol,
        citation_repo: CitationRepositoryProtocol,
        document_repo: DocumentRepositoryProtocol,
        message_repo: MessageRepositoryProtocol,
        config: AppConfig,
    ) -> None:
        """注入模型、仓库与配置（模板、字数上限、超时）。"""
        self._llm = llm
        self._chunk_repo = chunk_repo
        self._citation_repo = citation_repo
        self._document_repo = document_repo
        self._message_repo = message_repo
        self._config = config

        # 预取配置，避免每次请求做属性链访问；改配置需重启（容器重建）
        self._timeout: int = int(config.llm.timeout)
        self._max_answer_chars: int = int(config.llm.max_answer_chars)
        self._temperature: float = float(config.llm.temperature)
        self._max_tokens: int = int(config.llm.max_tokens)

    def build_prompt(
        self,
        question: str,
        context: str,
        history: list[dict[str, str]] | None = None,
    ) -> list[dict[str, str]]:
        """组装系统提示 + 上下文片段 + 历史 + 当前问题。

        系统提示固定要求：只依据给定材料作答、按「定义/原文/解释/示例/易错点/延伸」结构、
        每条结论后标注 ${cN}、材料不足时明确说明。
        """
        messages: list[dict[str, str]] = [{"role": "system", "content": _SYSTEM_PROMPT}]

        # 历史只放最近几轮纯文本问答；chat_service 已裁剪，这里只做格式兜底
        for item in history or []:
            role = str(item.get("role") or "").strip()
            content = str(item.get("content") or "").strip()
            if role in {"user", "assistant"} and content:
                messages.append({"role": role, "content": content})

        # 关键一步：[N] → [cN]，让模型与占位符编号口径一致
        numbered = _CONTEXT_HEADER.sub(lambda m: f"[c{m.group(1)}]", context or "")

        user_content = (
            f"材料片段（编号即引用占位符，如 [c1] 对应 ${{c1}}）：\n{numbered}\n\n"
            f"问题：{question}\n\n"
            f"请严格按系统要求的结构与引用格式作答。"
        )
        messages.append({"role": "user", "content": user_content})
        return messages

    async def generate(self, messages: list[dict[str, str]], message_id: int) -> AskResult:
        """非流式生成，落库并绑定引用。"""
        chat_messages = _to_chat_messages(messages)
        try:
            result = await asyncio.wait_for(
                self._llm.chat(
                    chat_messages,
                    temperature=self._temperature,
                    max_tokens=self._max_tokens,
                    timeout=self._timeout,
                ),
                timeout=self._timeout + 1,  # 比模型自身超时多 1s，让模型有机会先抛自己的错
            )
        except asyncio.TimeoutError as exc:
            raise GenerationTimeoutError("生成超时（Generation timeout: model response exceeded budget）") from exc
        except AppError:
            raise
        except Exception as exc:
            # 适配器内部异常（网络、解析）统一转上游错误，避免把 500 抛给用户
            raise UpstreamError(f"生成失败（Generation failed）: {exc}") from exc

        answer = _clip(result.text, self._max_answer_chars)

        # 只回填统计字段，不改 content：
        # 正文由调用方（chat_service）在引用装配完成后统一写入，避免写两次、覆盖装配结果
        try:
            self._message_repo.update_status(
                message_id,
                MessageStatus.GENERATING.value,
                token_in=int(result.token_in or 0),
                token_out=int(result.token_out or 0),
                model_name=result.model_name or self._llm.model_name,
                latency_ms=int(result.latency_ms or 0),
            )
        except AppError as exc:
            # 统计写失败不能影响答案返回
            logger.warning("生成统计回填失败 message_id=%s: %s", message_id, exc)

        message = self._message_repo.get(message_id)
        return AskResult(
            message_id=message_id,
            session_id=int(getattr(message, "session_id", 0) or 0),
            answer=answer,
            decision=AnswerDecision.ANSWER,
            max_score=0.0,
            citations=[],
            latency_ms=int(result.latency_ms or 0),
            degraded=bool(result.degraded),
        )

    async def generate_stream(self, messages: list[dict[str, str]], message_id: int) -> AsyncIterator[str]:
        """流式生成，逐段产出文本；超过 config.llm.timeout 抛 GenerationTimeoutError。"""
        chat_messages = _to_chat_messages(messages)
        deadline = time.perf_counter() + self._timeout
        produced: list[str] = []

        try:
            stream = self._llm.chat_stream(
                chat_messages,
                temperature=self._temperature,
                max_tokens=self._max_tokens,
                timeout=self._timeout,
            )
            iterator = stream.__aiter__()
            while True:
                remaining = deadline - time.perf_counter()
                if remaining <= 0:
                    raise GenerationTimeoutError("生成超时（Generation timeout: streaming not finished within budget）")
                try:
                    chunk = await asyncio.wait_for(iterator.__anext__(), timeout=remaining)
                except StopAsyncIteration:
                    break
                except asyncio.TimeoutError as exc:
                    raise GenerationTimeoutError("生成超时（Generation timeout: waiting for next chunk）") from exc
                if not chunk:
                    continue
                produced.append(chunk)
                # 超字数上限就收尾：宁可截断也不能让答案撑爆前端
                if sum(len(item) for item in produced) > self._max_answer_chars:
                    yield await self._finish_stream(message_id, produced, truncated=True)
                    return
                yield chunk
        except GenerationTimeoutError:
            raise
        except AppError:
            raise
        except Exception as exc:
            raise UpstreamError(f"流式生成失败（Streaming generation failed）: {exc}") from exc

        await self._finish_stream(message_id, produced, truncated=False)

    def bind_citations(
        self,
        answer: str,
        candidates: list[Any],
        message_id: int,
    ) -> tuple[str, list[CitationPayload]]:
        """把 ${cN} 替换为 [N] 角标，生成 CitationPayload 列表并落库。"""
        text = answer or ""
        if not text:
            return "", []

        # cN 是「上下文块序号」，与 candidates 下标（从 1 开始）一一对应
        index_to_candidate = {position: cand for position, cand in enumerate(candidates or [], start=1)}
        used: list[int] = []
        for match in _PLACEHOLDER.finditer(text):
            position = int(match.group(1))
            if position in index_to_candidate and position not in used:
                used.append(position)
        if not used:
            # 模型没写占位符（或全写错）：不硬塞引用，交给校验阶段标"依据不足"
            return text, []

        used.sort()
        # 角标序号按「首次出现顺序」排，读者的阅读顺序才自然
        order_by_first_seen = _first_seen_order(text, used)
        rank_map = {position: rank for rank, position in enumerate(order_by_first_seen, start=1)}

        # 文档标题批量取，避免逐条查库（N+1）
        documents = self._load_documents([index_to_candidate[position].document_id for position in used])

        payloads: list[CitationPayload] = []
        entities: list[Citation] = []
        for position in order_by_first_seen:
            cand = index_to_candidate[position]
            document = documents.get(int(cand.document_id))
            # 引用原文要给人看：先压掉 PPT 动画叠字，再截断。
            # 注意 quote 因此不再等于 chunk 原文前缀，校验改由 _locatable 的窗口比对负责。
            quote = _clip(dedupe_repeated_lines((cand.content or "").strip()), _QUOTE_MAX)
            entities.append(
                Citation(
                    message_id=message_id,
                    chunk_id=int(cand.chunk_id),
                    knowledge_unit_id=cand.knowledge_unit_id,
                    document_id=int(cand.document_id),
                    rank_no=rank_map[position],
                    score=float(getattr(cand, "score", 0.0) or 0.0),
                    quote=quote,
                    page_no=cand.page_no,
                    anchor=cand.anchor,
                )
            )
            payloads.append(
                CitationPayload(
                    index=rank_map[position],
                    document_id=int(cand.document_id),
                    document_title=getattr(document, "title", None),
                    knowledge_unit_id=cand.knowledge_unit_id,
                    unit_name=None,  # 单元名由接口层按需补，避免这里多一次联表
                    page_no=cand.page_no,
                    anchor=cand.anchor,
                    quote=quote,
                    score=float(getattr(cand, "score", 0.0) or 0.0),
                )
            )

        # 落库：引用是答案的组成部分，写失败必须让调用方知道（chat_service 会保留正文并置降级）
        saved = self._citation_repo.bulk_add(entities)
        for payload, entity in zip(payloads, saved):
            payload.citation_id = int(getattr(entity, "id", 0) or 0) or None

        # 替换占位符：把 ${cN} 换成 [rank]
        def _replace(match: re.Match[str]) -> str:
            """把正文里的 ${cN} 占位符替换成最终角标 [rank]。"""
            position = int(match.group(1))
            rank = rank_map.get(position)
            return f"[{rank}]" if rank else ""

        text = _PLACEHOLDER.sub(_replace, text)
        # 清理替换后可能留下的空括号与多余空格（"${c9}" 变成 "" 时常见）
        text = re.sub(r"[ \t]{2,}", " ", text)
        return text, payloads

    def validate_citations(self, answer: str, citations: list[CitationPayload]) -> tuple[str, list[CitationPayload]]:
        """校验引用可定位性，剔除无效引用并在原句标注「依据不足」。"""
        text = answer or ""
        if not citations:
            return text, []

        # 一次性把引用对应的 chunk 取回来比对：anchor 与 quote 都能落地才算有效
        entities = {}
        for payload in citations:
            if not payload.citation_id:
                continue
            try:
                entity = self._citation_repo.get(int(payload.citation_id))
            except AppError as exc:
                logger.warning("读取引用失败 citation_id=%s: %s", payload.citation_id, exc)
                continue
            if entity is not None:
                entities[int(payload.citation_id)] = entity

        chunk_ids = [int(entity.chunk_id) for entity in entities.values()]
        chunks = {}
        if chunk_ids:
            try:
                chunks = {int(item.id): item for item in self._chunk_repo.get_many(chunk_ids)}
            except AppError as exc:
                # 取不到切片等于"无法定位"：全部按无效处理，走标注分支
                logger.warning("批量回表切片失败，引用全部按无效处理: %s", exc)

        valid: list[CitationPayload] = []
        invalid_ranks: list[int] = []
        for payload in citations:
            entity = entities.get(int(payload.citation_id or 0))
            chunk = chunks.get(int(entity.chunk_id)) if entity is not None else None
            if chunk is None or not _locatable(payload, chunk):
                invalid_ranks.append(int(payload.index))
                continue
            valid.append(payload)

        if not invalid_ranks and len(valid) == len(citations):
            return text, citations

        # 无效引用的角标就地改成提示，读者能立刻看出这句话没依据
        for rank in invalid_ranks:
            text = re.sub(rf"\[{rank}\](?!\()", "〔依据不足〕", text)

        # 有效引用重新连续编号，并把正文角标同步改掉（两阶段替换，避免 [1]→[2] 后又变回 [1]）
        rank_map = {int(item.index): new for new, item in enumerate(valid, start=1)}
        token_map = {rank: f"\x00CITE{rank}\x00" for rank in rank_map}
        for old_rank, token in token_map.items():
            text = re.sub(rf"\[{old_rank}\](?!\()", token, text)
        for old_rank, new_rank in rank_map.items():
            text = text.replace(token_map[old_rank], f"[{new_rank}]")
            valid[new_rank - 1].index = new_rank

        if invalid_ranks:
            logger.info("引用校验剔除 %d 条无效引用 message_citations=%d", len(invalid_ranks), len(valid))
        return text, valid

    def fallback_summary(self, candidates: list[Any], question: str) -> str:
        """降级方案：生成超时时直接拼接检索片段做摘要式回答。"""
        if not candidates:
            # 没材料可摘：给一句诚实的说明，比返回空字符串强
            return "模型响应超时，且没有可用的检索片段，请稍后重试或换个问法。"

        lines = [f"**（降级回答：模型超时，以下为检索片段摘要）**", f"问题：{question}", ""]
        lines.append("**原文引用**：")
        for position, cand in enumerate(candidates, start=1):
            snippet = _first_sentence(cand.content or "", 120)
            page = f"第{cand.page_no}页" if cand.page_no else "页码未知"
            lines.append(f"- {snippet}${{c{position}}}（文档{cand.document_id} · {page}）")
        lines.append("")
        lines.append("**通俗解释**：以上为课件原文摘录，未经过模型改写；若需完整解释请稍后重试。")
        return _clip("\n".join(lines), self._max_answer_chars)

    def build_refusal(self, question: str, nearest_chapter: str | None) -> str:
        """拒答文案：说明未命中，并给出最接近的章节与追问建议。"""
        topic = (question or "").strip()[:50] or "该问题"
        parts = [
            f"知识库中暂未检索到与「{topic}」直接相关且可靠的课件内容，因此不作答，避免给出没有依据的结论。"
        ]
        if nearest_chapter:
            parts.append(f"最接近的章节是「{nearest_chapter}」，可以确认是否想了解这部分内容。")
        parts.append("建议：换用课件中的术语提问、缩小到具体章节，或补充更明确的限定词。")
        return "\n\n".join(parts)

    def estimate_tokens(self, text: str) -> int:
        """粗估 token 数（中文按 1.5 字/token），用于 messages.token_in。"""
        if not text:
            return 0
        # 中文一 token 约 1.5 字，英文一 token 约 4 字符；两者加权取近似值
        chinese = len(re.findall(r"[\u4e00-\u9fff]", text))
        others = max(0, len(text) - chinese)
        return int(chinese / 1.5 + others / 4) or 1

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------
    async def _finish_stream(self, message_id: int, produced: list[str], *, truncated: bool) -> str:
        """流式结束时的收口：回填 token 统计，返回尾部提示（若被截断）。"""
        draft = "".join(produced)
        try:
            self._message_repo.update_status(
                message_id,
                MessageStatus.GENERATING.value,
                token_out=self.estimate_tokens(draft),
                model_name=self._llm.model_name,
            )
        except AppError as exc:
            logger.warning("流式统计回填失败 message_id=%s: %s", message_id, exc)
        # 截断时给用户一句明确提示，避免以为答案被吞了
        return "\n\n（回答已到达长度上限，后续内容已省略）" if truncated else ""

    def _load_documents(self, document_ids: list[int]) -> dict[int, Any]:
        """批量取文档（只要标题），失败时返回空字典而不是抛错。"""
        unique = sorted({int(item) for item in document_ids if item})
        if not unique:
            return {}
        documents: dict[int, Any] = {}
        for document_id in unique:
            try:
                document = self._document_repo.get(document_id)
            except AppError as exc:
                logger.warning("读取文档失败 document_id=%s: %s", document_id, exc)
                continue
            if document is not None:
                documents[document_id] = document
        return documents


def _to_chat_messages(messages: list[dict[str, str]]) -> list[ChatMessage]:
    """把 dict 提示词转成模型层 ChatMessage。"""
    return [
        ChatMessage(role=str(item.get("role") or "user"), content=str(item.get("content") or ""))
        for item in messages or []
    ]


def _clip(text: str, limit: int) -> str:
    """按字符数截断（limit<=0 表示不限）。"""
    value = text or ""
    if limit > 0 and len(value) > limit:
        return value[:limit]
    return value


def _first_seen_order(text: str, positions: list[int]) -> list[int]:
    """按占位符在答案中首次出现的顺序排列。"""
    seen: list[int] = []
    for match in _PLACEHOLDER.finditer(text or ""):
        position = int(match.group(1))
        if position in positions and position not in seen:
            seen.append(position)
    # 理论上 positions 都出现过；兜底把漏掉的补到末尾，避免引用被静默丢弃
    for position in positions:
        if position not in seen:
            seen.append(position)
    return seen


def _locatable(payload: CitationPayload, chunk: Any) -> bool:
    """判断一条引用能否定位到真实片段：anchor 一致 + quote 确实出自该片段。

    为什么不再用「quote 前 40 字 in chunk.content」：
        引用原文入库前做了去重复清洗（压掉 PPT 动画叠字），
        它已经不等于 chunk 原文的前缀，再用前缀比对会把正常引用全部判无效。
    现在的口径是窗口覆盖率：
        把 quote 切成连续 12 字窗口，≥60% 能在 chunk 原文里找到，就算出自该片段；
        同时 anchor 必须完全一致（课件重解析后锚点变了，说明原文已不在原位）。
    """
    chunk_anchor = getattr(chunk, "anchor", None)
    if payload.anchor and chunk_anchor and payload.anchor != chunk_anchor:
        # 课件重解析后锚点变了：说明这段原文已不在原位，引用作废
        return False
    quote = (payload.quote or "").strip()
    if not quote:
        return False
    content = getattr(chunk, "content", "") or ""
    if not content:
        return False
    # 口径必须与写入端一致：quote 是「切片原文经过去重复清洗后的前 500 字」，
    # 所以这里先把 chunk 原文做同样的清洗，再判断包含关系，否则会因清洗顺序不同全部误杀。
    normalized_quote = re.sub(r"\s+", "", quote)
    normalized_content = re.sub(r"\s+", "", dedupe_repeated_lines(content))
    if normalized_quote in normalized_content:
        return True
    # 兜底：清洗实现将来若有调整，仍用 12 字窗口覆盖率确认来源（不要求连续）
    if len(normalized_quote) <= 12:
        return False
    windows = [normalized_quote[i : i + 12] for i in range(0, len(normalized_quote) - 11, 12)]
    hits = sum(1 for window in windows if window in normalized_content)
    return hits / len(windows) >= 0.6


def _first_sentence(text: str, limit: int) -> str:
    """取首句并截断。"""
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return ""
    match = re.search(r"[^。！？；]+[。！？；]?", cleaned)
    return (match.group(0) if match else cleaned)[:limit]
