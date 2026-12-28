# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（大模型适配：mock 与 OpenAI 兼容接口）
# 干什么：生成模型统一接口。
# ────────────────────────────────────────────────────────────
"""【模型层-LLM】生成模型统一接口。

上层（generation_service）只依赖 LLMProvider，
换供应商、换本地 vLLM 均不改业务代码（设计目标 DG-02）。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass, field


@dataclass(slots=True)
class ChatMessage:
    """一条对话消息。"""

    role: str
    content: str


@dataclass(slots=True)
class LLMResult:
    """一次生成的结果与计费信息。"""

    text: str
    model_name: str
    token_in: int = 0
    token_out: int = 0
    latency_ms: int = 0
    degraded: bool = False
    extra: dict = field(default_factory=dict)


class LLMProvider(ABC):
    """生成模型抽象基类。"""

    @property
    @abstractmethod
    def model_name(self) -> str:
        """返回模型标识，写入 messages.model_name 便于对比。"""
        pass

    @abstractmethod
    async def chat(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float = 0.2,
        max_tokens: int = 1024,
        timeout: int = 6,
    ) -> LLMResult:
        """一次性生成（非流式）。超时抛 GenerationTimeoutError。"""
        pass

    @abstractmethod
    async def chat_stream(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float = 0.2,
        max_tokens: int = 1024,
        timeout: int = 6,
    ) -> AsyncIterator[str]:
        """流式生成，按增量文本片段产出，供 SSE 转发。"""
        pass

    @abstractmethod
    async def health_check(self) -> bool:
        """探活：/health 与降级判断使用。"""
        pass
