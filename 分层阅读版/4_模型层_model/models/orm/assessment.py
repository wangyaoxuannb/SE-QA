# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（数据库表对应的 Python 类）
# 干什么：assessments 测评记录表。
# ────────────────────────────────────────────────────────────
"""【模型层-ORM】assessments 测评记录表。

注意：本表只有 created_at，没有 updated_at。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Numeric, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.enums import AssessmentStatus, QuestionType
from app.models.orm.base import Base, enum_column


class Assessment(Base):
    """一次作答的明细；题干做快照，避免题库变更导致历史记录失真。"""

    __tablename__ = "assessments"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(nullable=False)
    knowledge_unit_id: Mapped[int] = mapped_column(nullable=False)
    question_type: Mapped[str] = mapped_column(
        enum_column(QuestionType), nullable=False, default=QuestionType.SHORT_ANSWER
    )
    question: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    score: Mapped[float] = mapped_column(Numeric(5, 2), nullable=False, default=0)
    max_score: Mapped[float] = mapped_column(Numeric(5, 2), nullable=False, default=10)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        enum_column(AssessmentStatus), nullable=False, default=AssessmentStatus.GRADED
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), comment="作答时间"
    )

    def is_correct(self) -> bool:
        """得分是否达到满分的 60%（掌握度更新的对错判据）。"""
        if not self.max_score:
            return False
        return float(self.score or 0) >= float(self.max_score) * 0.6
