# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（大模型适配：mock 与 OpenAI 兼容接口）
# 干什么：离线兜底模型（抽取式回答）。
# ────────────────────────────────────────────────────────────
"""【模型层-LLM】离线兜底模型（抽取式回答）。

用途：无 API Key、断网、答辩现场限流时保证系统可演示。
行为约定：不编造内容，直接从传入的片段里摘取要点并保留 ${c1} 占位符。

提示词约定（与 generation_service 一致，改一处必须改两处）：
- 最后一条 user 消息里每个片段以 `[c1] ...` 起头，一行一个片段；
- 输出必须包含「定义 / 原文引用 / 通俗解释 / 示例 / 易错点 / 延伸阅读」六段；
- 引用处写 ${cN}，由装配阶段统一替换成 [N] 角标并落库。
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator

from app.core.text import best_sentence, dedupe_repeated_lines
from app.models.llm.base import ChatMessage, LLMProvider, LLMResult

# 片段标记：[c1] / [c12]
# 注意：提示词里的片段是「头部一行 + 正文多行」：
#     [c1] 文档3 · 第12页
#     软件测试是为了发现错误而执行程序的过程……
# 所以不能用 `^\[c\d+\]\s*(.+)$` 只抓一行——那只会读到「文档3 · 第12页」这个头部，
# 正文一个字都读不到（历史 bug，2026-12-29 修复）。这里改为按 [cN] 切块。
_FRAGMENT_HEAD = re.compile(r"^\[c(\d+)\]", re.MULTILINE)
# 片段块末尾会接上「问题：……」段落，切块时要在这里截断
_QUESTION_CUT = re.compile(r"\n\s*(?:问题|用户问题|Question)[：:]")
# 句末切分（中文句号/问号/叹号/分号），保留标点，避免读起来断裂
_SENTENCE = re.compile(r"[^。！？；\n]+[。！？；]?")

_SECTIONS = ("定义", "原文引用", "通俗解释", "示例", "易错点", "延伸阅读")


class MockLLMProvider(LLMProvider):
    """确定性抽取式生成器，零依赖、零网络。"""

    def __init__(self, model_name: str = "mock-extractive") -> None:
        """保存模型名，便于日志区分。"""
        self._model_name = model_name
        # 单句最长字数：过长会把「原文引用」撑成整段复制，不利于答辩时展示结构化
        self._max_sentence_chars = 120

    @property
    def model_name(self) -> str:
        """模型标识。"""
        return self._model_name

    async def chat(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float = 0.2,
        max_tokens: int = 1024,
        timeout: int = 6,
    ) -> LLMResult:
        """从最后一条 user 消息中的片段摘取句子拼成答案。"""
        started = asyncio.get_event_loop().time()
        prompt = _last_user_content(messages)
        fragments = _parse_fragments(prompt)
        question = _parse_question(prompt)

        if not fragments:
            # 没给片段就如实拒答，绝不凭空生成——这是"不编造"的底线
            text = "当前知识库中没有检索到足够可靠的片段，暂不作答。请补充或调整提问范围。"
            return LLMResult(text=text, model_name=self._model_name, token_in=len(prompt), token_out=len(text))

        text = self._compose(question, fragments, max_tokens)
        latency_ms = int((asyncio.get_event_loop().time() - started) * 1000)
        return LLMResult(
            text=text,
            model_name=self._model_name,
            token_in=len(prompt),
            token_out=len(text),
            latency_ms=latency_ms,
            # 标记降级：这个来源不是真实大模型，学情统计要能区分
            degraded=True,
            extra={"provider": "mock", "fragment_count": len(fragments)},
        )

    async def chat_stream(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float = 0.2,
        max_tokens: int = 1024,
        timeout: int = 6,
    ) -> AsyncIterator[str]:
        """把 chat() 的结果按句号切分逐段吐出，模拟流式。"""
        result = await self.chat(messages, temperature=temperature, max_tokens=max_tokens, timeout=timeout)
        for sentence in _SENTENCE.findall(result.text):
            if not sentence:
                continue
            # 每个片段后让出一次事件循环，SSE 才能真正逐帧推给前端
            await asyncio.sleep(0)
            yield sentence

    async def health_check(self) -> bool:
        """永远可用。"""
        return True

    def _compose(self, question: str, fragments: list[tuple[int, str]], max_tokens: int) -> str:
        """按六段结构拼装回答，引用写成 ${cN} 占位符。

        片段先过两遍处理再摘句：
            1) dedupe_repeated_lines 压掉 PPT 动画叠字（同一页几十行重复残片）；
            2) best_sentence 选一句像话的、且与问题关键词重合最多的句子。
        不做这两步的话，「定义」段会变成复读机。
        """
        cleaned = [(index, dedupe_repeated_lines(text)) for index, text in fragments]
        cleaned = [(index, text) for index, text in cleaned if text]
        if not cleaned:
            return "材料片段清洗后为空，暂不作答。"

        # 片段顺序不等于「可读性顺序」：检索第一名的可能是目录页碎片。
        # 按「能摘出的句子长度」排序，让正文片段来当「定义」与「原文引用」。
        ranked = sorted(
            (
                (len(best_sentence(text, self._max_sentence_chars, question)), index, text)
                for index, text in cleaned
            ),
            reverse=True,
        )
        ordered = [(index, text) for _, index, text in ranked]
        primary_index, primary_text = ordered[0]
        first_sentence = best_sentence(primary_text, self._max_sentence_chars, question)
        citations = "".join(f"${{c{index}}}" for index, _ in ordered[:3])

        sections = [
            ("定义", f"{first_sentence or primary_text[:60]}${{c{primary_index}}}"),
            (
                "原文引用",
                "；".join(
                    f"{best_sentence(text, self._max_sentence_chars, question)}${{c{index}}}"
                    for index, text in ordered[:3]
                ),
            ),
            ("通俗解释", f"用大白话说，这条知识点解决的是「{question or '该主题'}」相关的概念界定问题，注意它与相邻概念的边界。"),
            ("示例", f"结合课件示例：{best_sentence(ordered[-1][1], self._max_sentence_chars, question)}${{c{ordered[-1][0]}}}"),
            ("易错点", "常见混淆是把相近术语当同义词使用；答题时先给出定义再展开，避免只写结论。"),
            ("延伸阅读", f"可回看课件对应章节，重点看与本题相关的 {citations} 处原文。"),
        ]
        lines = [f"**{title}**：{body}" for title, body in sections if body]
        text = "\n\n".join(lines)
        # 粗略按字符数裁到 max_tokens 量级（1 token ≈ 1.5 汉字，留出安全余量）
        limit = max(120, int(max_tokens * 1.5))
        return text[:limit]


def _last_user_content(messages: list[ChatMessage]) -> str:
    """取出最后一条 user 消息内容。"""
    for message in reversed(messages or []):
        if getattr(message, "role", "") == "user":
            return str(getattr(message, "content", "") or "")
    return ""


def _parse_fragments(prompt: str) -> list[tuple[int, str]]:
    """按 `[cN]` 切块，抽出每个片段的**完整正文**（头部一行 + 后面所有行）。

    :return: [(片段编号, 正文)]，按编号升序
    """
    text = prompt or ""
    marks = list(_FRAGMENT_HEAD.finditer(text))
    fragments: list[tuple[int, str]] = []
    for order, mark in enumerate(marks):
        start = mark.end()
        # 本块的结束位置 = 下一个 [cN] 的开始；最后一块到文末
        end = marks[order + 1].start() if order + 1 < len(marks) else len(text)
        body = _QUESTION_CUT.split(text[start:end])[0].strip()
        if body:
            fragments.append((int(mark.group(1)), body))
    # 按 cN 数字升序，保证 ${c1} 对应第一个片段，装配阶段才能核对得上
    fragments.sort(key=lambda item: item[0])
    return fragments


def _parse_question(prompt: str) -> str:
    """抽出提示词里的「问题：」行，用于回答里点名主题。"""
    match = re.search(r"^(?:问题|用户问题|Question)[：:]\s*(.+)$", prompt or "", re.MULTILINE)
    return match.group(1).strip()[:60] if match else ""


def _first_sentence(text: str, limit: int) -> str:
    """取正文里第一句「像话的」句子并截断到 limit 字符。

    PDF 抽取常在段落开头留下页眉残片（如「第 5 章」「3/42」），
    直接取首句会把这些噪声当成正文，所以跳过短于 12 字的句子。
    """
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return ""
    sentences = [item.strip() for item in _SENTENCE.findall(cleaned) if item.strip()]
    for sentence in sentences:
        if len(sentence) >= 12:
            return sentence[:limit]
    # 整段都是短句（标题页）：退回第一句，聊胜于无
    return (sentences[0] if sentences else cleaned)[:limit]
