# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（大模型适配：mock 与 OpenAI 兼容接口）
# 干什么：OpenAI 协议兼容适配器。
# ────────────────────────────────────────────────────────────
"""【模型层-LLM】OpenAI 协议兼容适配器。

可对接：豆包（火山方舟）、DeepSeek、通义、本地 vLLM / LM Studio。
API Key 只从环境变量读取（config.llm.api_key_env）。
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator

from app.core.exceptions import GenerationTimeoutError, UpstreamError
from app.models.llm.base import ChatMessage, LLMProvider, LLMResult

try:  # pragma: no cover - 取决于是否安装 httpx（fastapi 的测试依赖里通常有）
    import httpx
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore[assignment]


class OpenAICompatibleProvider(LLMProvider):
    """通过 /chat/completions 调用远端模型。"""

    def __init__(
        self,
        model: str,
        base_url: str,
        api_key: str,
        *,
        default_temperature: float = 0.2,
        default_max_tokens: int = 1024,
        default_timeout: int = 6,
    ) -> None:
        """保存连接参数，复用同一个 httpx.AsyncClient。"""
        if httpx is None:
            raise RuntimeError("httpx 未安装，无法使用 openai_compatible 适配器")
        self._model = model
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._default_temperature = default_temperature
        self._default_max_tokens = default_max_tokens
        self._default_timeout = default_timeout
        # 连接池复用：问答是高频小请求，每次新建 TLS 握手会明显拖慢首字延迟
        self._client: object | None = httpx.AsyncClient(
            base_url=self._base_url,
            timeout=httpx.Timeout(default_timeout),
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        )

    @property
    def model_name(self) -> str:
        """模型标识。"""
        return self._model

    async def chat(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float = 0.2,
        max_tokens: int = 1024,
        timeout: int = 6,
    ) -> LLMResult:
        """非流式调用；非 2xx 或超时抛 UpstreamError / GenerationTimeoutError。"""
        payload = {
            "model": self._model,
            "messages": _to_payload(messages),
            "temperature": temperature if temperature is not None else self._default_temperature,
            "max_tokens": max_tokens or self._default_max_tokens,
            "stream": False,
        }
        started = time.perf_counter()
        try:
            response = await self._client.post("/chat/completions", json=payload, timeout=timeout or self._default_timeout)
        except httpx.TimeoutException as exc:
            raise GenerationTimeoutError("上游模型响应超时") from exc
        except httpx.HTTPError as exc:
            raise UpstreamError(f"上游模型请求失败：{exc}") from exc

        if response.status_code >= 400:
            # 上游错误正文可能含敏感信息，只截 200 字进异常，不整体回给用户
            raise UpstreamError(f"上游返回 {response.status_code}：{response.text[:200]}")

        try:
            body = response.json()
            choice = (body.get("choices") or [{}])[0]
            text = (choice.get("message") or {}).get("content") or ""
            usage = body.get("usage") or {}
        except (ValueError, AttributeError, IndexError) as exc:
            raise UpstreamError("上游返回体不是预期的 chat.completion 结构") from exc

        return LLMResult(
            text=text,
            model_name=body.get("model", self._model),
            token_in=int(usage.get("prompt_tokens", 0)),
            token_out=int(usage.get("completion_tokens", 0)),
            latency_ms=int((time.perf_counter() - started) * 1000),
        )

    async def chat_stream(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float = 0.2,
        max_tokens: int = 1024,
        timeout: int = 6,
    ) -> AsyncIterator[str]:
        """按 SSE 解析 data: 行，产出 delta.content。"""
        payload = {
            "model": self._model,
            "messages": _to_payload(messages),
            "temperature": temperature if temperature is not None else self._default_temperature,
            "max_tokens": max_tokens or self._default_max_tokens,
            "stream": True,
        }
        try:
            async with self._client.stream(
                "POST", "/chat/completions", json=payload, timeout=timeout or self._default_timeout
            ) as response:
                if response.status_code >= 400:
                    detail = (await response.aread()).decode("utf-8", "ignore")[:200]
                    raise UpstreamError(f"上游返回 {response.status_code}：{detail}")
                async for line in response.aiter_lines():
                    delta = _parse_sse_line(line)
                    if delta:
                        yield delta
                    if line.strip() == "data: [DONE]":
                        break
        except httpx.TimeoutException as exc:
            raise GenerationTimeoutError("上游流式响应超时") from exc
        except httpx.HTTPError as exc:
            raise UpstreamError(f"上游流式请求失败：{exc}") from exc

    async def health_check(self) -> bool:
        """探活：请求 /models 或发一条极短消息。"""
        try:
            response = await self._client.get("/models", timeout=3)
            return response.status_code < 400
        except Exception:
            # 有些兼容实现没实现 /models，退化为极短对话探活
            try:
                result = await self.chat([ChatMessage(role="user", content="ping")], max_tokens=8, timeout=3)
                return bool(result.text)
            except Exception:
                return False

    async def close(self) -> None:
        """关闭底层 HTTP 客户端（容器 shutdown 调用）。"""
        if self._client is not None:
            await self._client.aclose()
            self._client = None


def _to_payload(messages: list[ChatMessage]) -> list[dict[str, str]]:
    """把内部 ChatMessage 转成协议要求的 dict 列表。"""
    return [{"role": item.role, "content": item.content} for item in messages or []]


def _parse_sse_line(line: str) -> str:
    """解析一行 SSE，返回增量文本；非数据行返回空串。"""
    stripped = (line or "").strip()
    if not stripped.startswith("data:"):
        return ""
    data = stripped[len("data:") :].strip()
    if not data or data == "[DONE]":
        return ""
    try:
        body = json.loads(data)
    except ValueError:
        # 个别厂商会插入空行/心跳注释，解析不了就跳过，不影响后续帧
        return ""
    try:
        choice = (body.get("choices") or [{}])[0]
        delta = choice.get("delta") or {}
        return delta.get("content") or ""
    except (AttributeError, IndexError):
        return ""
