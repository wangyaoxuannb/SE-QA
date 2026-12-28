# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（接口出入参的 pydantic 模型）
# 干什么：会话与流式问答 DTO。
# ────────────────────────────────────────────────────────────
"""【模型层-Schemas】会话与流式问答 DTO。

SSE 事件对齐设计说明书表 6：token / citation / done / error。
类定义顺序即依赖顺序，避免 Pydantic 前向引用未解析。
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.models.enums import AnswerDecision, MessageRole, MessageStatus


class SessionCreateRequest(BaseModel):
    """新建会话。"""

    course_id: str | None = None
    title: str | None = Field(default=None, max_length=200)


class SessionOut(BaseModel):
    """会话视图。"""

    id: int
    title: str
    course_id: str | None = None
    turn_count: int
    last_active_at: datetime


class AskRequest(BaseModel):
    """提问请求（POST /api/chat）。"""

    question: str = Field(min_length=1, max_length=500, description="问题文本（Question text）")
    session_id: int | None = Field(default=None, description="为空则自动建会话（Auto-create session if empty）")
    course_id: str | None = None
    chapter: str | None = Field(default=None, description="限定章节范围（Restrict to chapter）")
    stream: bool = True


class CitationPayload(BaseModel):
    """引用事件载荷，对应答案里的 ${c1} 占位符。"""

    index: int = Field(description="角标序号，从 1 开始（Citation index, starting from 1）")
    citation_id: int | None = None
    document_id: int
    document_title: str | None = None
    knowledge_unit_id: int | None = None
    unit_name: str | None = None
    page_no: int | None = None
    anchor: str | None = None
    quote: str = ""
    score: float = 0.0


class AskResult(BaseModel):
    """非流式提问的完整结果。"""

    message_id: int
    session_id: int
    answer: str
    decision: AnswerDecision
    max_score: float
    citations: list[CitationPayload] = Field(default_factory=list)
    latency_ms: int = 0
    degraded: bool = False


class AskStreamEvent(BaseModel):
    """SSE 事件体：event 取 token / citation / done / error / stopped。"""

    event: Literal["token", "citation", "done", "error", "stopped"]
    data: str | CitationPayload | AskResult | dict = ""


class MessageOut(BaseModel):
    """历史消息视图。"""

    id: int
    role: MessageRole
    content: str
    status: MessageStatus
    max_score: float | None = None
    latency_ms: int | None = None
    created_at: datetime


class FeedbackRequest(BaseModel):
    """答案反馈：1 有用 / -1 无用。"""

    value: Literal[1, -1]
    comment: str | None = Field(default=None, max_length=200)
