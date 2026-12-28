# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（数据库表对应的 Python 类）
# 干什么：messages 消息表。
# ────────────────────────────────────────────────────────────
"""【模型层-ORM】messages 消息表。

注意：本表只有 created_at，没有 updated_at，故不继承 TimestampMixin。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, Numeric, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.enums import MessageRole, MessageStatus
from app.models.orm.base import Base, enum_column


class Message(Base):
    """一个问题或一条答案；答案正文中保留 ${c1} 形式的引用占位符。"""

    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(nullable=False)
    role: Mapped[str] = mapped_column(enum_column(MessageRole), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        enum_column(MessageStatus), nullable=False, default=MessageStatus.COMPLETED
    )
    max_score: Mapped[float | None] = mapped_column(Numeric(4, 3), nullable=True)
    token_in: Mapped[int | None] = mapped_column(Integer, nullable=True)
    token_out: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    retrieve_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    model_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    feedback: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), comment="创建时间"
    )

    def mark_finished(self, status: MessageStatus, latency_ms: int) -> None:
        """标记生成结束并回填耗时（内存对象操作，落库由仓库负责）。"""
        self.status = status
        self.latency_ms = latency_ms
