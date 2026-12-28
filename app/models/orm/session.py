# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（数据库表对应的 Python 类）
# 干什么：sessions 会话表。
# ────────────────────────────────────────────────────────────
"""【模型层-ORM】sessions 会话表。

类名用 ChatSession，避免与 sqlalchemy.orm.Session 混淆。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.orm.base import Base, TimestampMixin


class ChatSession(Base, TimestampMixin):
    """一次多轮对话的容器。"""

    __tablename__ = "sessions"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False, default="新会话")
    course_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    turn_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_deleted: Mapped[bool] = mapped_column(default=False)
    last_active_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )

    def reach_turn_limit(self, limit: int) -> bool:
        """是否已达轮次上限（超过应提示开启新会话）。"""
        # limit<=0 视为不限轮次（配置里可用 0 表示关闭该限制）
        if int(limit or 0) <= 0:
            return False
        return int(self.turn_count or 0) >= int(limit)
