# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（数据库表对应的 Python 类）
# 干什么：documents 课程文档表。
# ────────────────────────────────────────────────────────────
"""【模型层-ORM】documents 课程文档表。"""

from __future__ import annotations

from sqlalchemy import BigInteger, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.enums import DocType, DocumentStatus
from app.models.orm.base import Base, TimestampMixin, enum_column


class Document(Base, TimestampMixin):
    """课件/教材/试题等原始文档的元数据。"""

    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    doc_type: Mapped[str] = mapped_column(enum_column(DocType), nullable=False, default=DocType.SLIDE)
    semester: Mapped[str] = mapped_column(String(16), nullable=False, default="2026-2027-1")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_path: Mapped[str] = mapped_column(String(500), nullable=False, comment="本地磁盘路径")
    checksum: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, comment="SHA-256")
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    course_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(
        enum_column(DocumentStatus), nullable=False, default=DocumentStatus.UPLOADED
    )
    error_msg: Mapped[str | None] = mapped_column(String(500), nullable=True)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    uploader_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    def is_indexable(self) -> bool:
        """是否满足进入索引构建的前置条件（已解析且切片数大于 0）。"""
        # 状态字段可能被 ORM 存成枚举，取值前做一次兼容
        status = str(getattr(self.status, "value", self.status) or "")
        return status == DocumentStatus.PARSED.value and int(self.chunk_count or 0) > 0
