# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（数据库表对应的 Python 类）
# 干什么：chunks 切片表（检索最小单位）。
# ────────────────────────────────────────────────────────────
"""【模型层-ORM】chunks 切片表（检索最小单位）。"""

from __future__ import annotations

from sqlalchemy import BigInteger, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.orm.base import Base


class Chunk(Base):
    """文本切片；id 同时作为 FAISS 中的向量 id，避免两套映射。"""

    __tablename__ = "chunks"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(nullable=False)
    knowledge_unit_id: Mapped[int | None] = mapped_column(nullable=True)
    seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    char_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    page_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    anchor: Mapped[str | None] = mapped_column(String(64), nullable=True)
    start_offset: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_offset: Mapped[int | None] = mapped_column(Integer, nullable=True)
    vector_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    is_indexed: Mapped[bool] = mapped_column(default=False)

    def excerpt(self, limit: int = 500) -> str:
        """截取用于引用展示的片段。"""
        text = (self.content or "").strip()
        if limit <= 0 or len(text) <= limit:
            return text
        # 优先在句末截断：半句话的引用看起来像是被吃掉了一半
        window = text[:limit]
        for mark in ("。", "；", "！", "？", "\n"):
            position = window.rfind(mark)
            if position >= int(limit * 0.6):
                return window[: position + 1]
        # 找不到合适断句点就硬截，并加省略号提示"还有后文"
        return window.rstrip() + "…"
