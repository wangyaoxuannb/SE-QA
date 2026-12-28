# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（数据库表对应的 Python 类）
# 干什么：knowledge_units 知识单元表。
# ────────────────────────────────────────────────────────────
"""【模型层-ORM】knowledge_units 知识单元表。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.exceptions import StateTransitionError
from app.models.enums import KUState
from app.models.orm.base import Base, TimestampMixin, enum_column

# 五态迁移放行表（设计说明书 3.4 节）：
#   候选 → 待审核 → 已发布 → 已失效 → 归档
#   待审核 → 候选（退回，需理由）
#   已失效 → 已发布（整改后重新发布）
_ALLOWED_TRANSITIONS: dict[KUState, set[KUState]] = {
    KUState.CANDIDATE: {KUState.PENDING_REVIEW, KUState.ARCHIVED},
    KUState.PENDING_REVIEW: {KUState.PUBLISHED, KUState.CANDIDATE, KUState.ARCHIVED},
    KUState.PUBLISHED: {KUState.DEPRECATED, KUState.ARCHIVED},
    KUState.DEPRECATED: {KUState.PUBLISHED, KUState.ARCHIVED},
    KUState.ARCHIVED: set(),  # 归档是终态，只能由管理员在库层面恢复
}


def _as_state(value: object) -> KUState | None:
    """把库里的状态值转成枚举，无法识别返回 None。"""
    text = str(getattr(value, "value", value) or "")
    for item in KUState:
        if item.value == text:
            return item
    return None


class KnowledgeUnit(Base, TimestampMixin):
    """知识单元：知识结构与原文定位的载体，状态由 KUState 约束。"""

    __tablename__ = "knowledge_units"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(nullable=False)
    parent_id: Mapped[int | None] = mapped_column(nullable=True, comment="自引用，构成章节树")
    chapter: Mapped[str | None] = mapped_column(String(120), nullable=True)
    section: Mapped[str | None] = mapped_column(String(120), nullable=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    level: Mapped[int] = mapped_column(Integer, nullable=False, default=4, comment="1~5 级")
    summary: Mapped[str | None] = mapped_column(String(500), nullable=True)
    page_no: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    anchor: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="页码+段落序号+指纹")
    state: Mapped[str] = mapped_column(
        enum_column(KUState), nullable=False, default=KUState.CANDIDATE
    )
    element_score: Mapped[float] = mapped_column(Numeric(3, 2), nullable=False, default=0)
    reject_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    reviewer_id: Mapped[int | None] = mapped_column(nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(nullable=True)
    order_no: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    source: Mapped[str] = mapped_column(String(8), nullable=False, default="rule")

    def can_transition_to(self, target: KUState) -> bool:
        """判断当前状态能否迁移到目标状态（五态迁移规则的唯一实现点）。"""
        current = _as_state(self.state)
        if current is None:
            # 脏数据：只允许从"未知"进入候选，其余一律拒绝，避免绕过审核
            return target is KUState.CANDIDATE
        allowed = _ALLOWED_TRANSITIONS.get(current, set())
        return target in allowed

    def transition_to(self, target: KUState, *, reason: str | None = None) -> None:
        """执行状态迁移；非法迁移抛 StateTransitionError。"""
        current = _as_state(self.state)
        if not self.can_transition_to(target):
            raise StateTransitionError(
                f"知识单元状态不可从「{getattr(current, 'value', current)}」迁移到「{target.value}」"
            )
        # 退回候选与下线失效都必须留痕，否则事后无法追溯"为什么没了"
        if target in {KUState.CANDIDATE, KUState.DEPRECATED} and not (reason or "").strip():
            raise StateTransitionError(f"迁移到「{target.value}」必须填写理由")
        self.state = target.value
        if target is KUState.CANDIDATE and reason:
            self.reject_reason = reason[:300]
        if target is KUState.PUBLISHED:
            # 重新发布时清掉上次的退回理由，避免已发布单元还挂着"被退回"的脏字段
            self.reject_reason = None
