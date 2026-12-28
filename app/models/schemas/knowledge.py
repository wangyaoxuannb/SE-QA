# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（接口出入参的 pydantic 模型）
# 干什么：知识单元与审核发布 DTO。
# ────────────────────────────────────────────────────────────
"""【模型层-Schemas】知识单元与审核发布 DTO。

KUState 的五态迁移是本模块的核心约束：候选→待审核→已发布→已失效→归档。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from app.models.enums import KUState


class KnowledgeUnitOut(BaseModel):
    """知识单元视图（含原文定位）。"""

    id: int
    document_id: int
    parent_id: int | None = None
    chapter: str | None = None
    section: str | None = None
    name: str
    level: int
    summary: str | None = None
    page_no: int
    anchor: str | None = None
    state: KUState
    element_score: float
    created_at: datetime


class KnowledgeUnitTreeNode(KnowledgeUnitOut):
    """章节树节点。"""

    children: list["KnowledgeUnitTreeNode"] = Field(default_factory=list)


class KnowledgeUnitUpdate(BaseModel):
    """人工修正单元标题/摘要/章节归属。"""

    name: str | None = Field(default=None, max_length=120)
    summary: str | None = Field(default=None, max_length=500)
    chapter: str | None = None
    section: str | None = None


class UnitReviewRequest(BaseModel):
    """审核动作：通过或退回（退回必须填理由）。"""

    unit_ids: list[int] = Field(min_length=1)
    approve: bool
    reason: str | None = Field(default=None, max_length=300, description="退回理由，退回时必填（Rejection reason, required when rejecting）")


class UnitStateChangeRequest(BaseModel):
    """显式状态迁移请求（如已发布→已失效需教师确认）。"""

    unit_ids: list[int] = Field(min_length=1)
    target_state: KUState
    reason: str | None = None


class PublishRequest(BaseModel):
    """发布请求：整批发布并触发索引切换。"""

    unit_ids: list[int] = Field(min_length=1)
    version_note: str | None = Field(default=None, max_length=200)


class PublishResult(BaseModel):
    """发布结果。"""

    version: str = Field(description="新索引版本号，如 ku_v20261222（New index version, e.g. ku_v20261222）")
    published_count: int
    switched: bool = Field(description="别名是否切换成功（Whether index alias switched successfully）")
    message: str = ""
