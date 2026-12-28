# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（接口出入参的 pydantic 模型）
# 干什么：引用溯源 DTO。
# ────────────────────────────────────────────────────────────
"""【模型层-Schemas】引用溯源 DTO。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class CitationOut(BaseModel):
    """引用完整视图（含原文定位）。"""

    id: int
    rank_no: int
    message_id: int
    chunk_id: int
    document_id: int
    document_title: str | None = None
    knowledge_unit_id: int | None = None
    unit_name: str | None = None
    chapter: str | None = None
    page_no: int | None = None
    anchor: str | None = None
    quote: str = ""
    score: float = 0.0


class CitationLocateOut(BaseModel):
    """原文跳转所需的定位信息（不触发检索与生成）。"""

    document_id: int
    document_title: str
    page_no: int | None = None
    anchor: str | None = None
    chapter: str | None = None
