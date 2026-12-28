# ── 文件说明 ────────────────────────────────────────────────
# 所在层：数据访问层（repository 仓库）：唯一能碰 MySQL / FAISS 的地方
# 干什么：文档仓库：documents 表。
# ────────────────────────────────────────────────────────────
"""【数据层】文档仓库：documents 表。

本表的状态机（已上传 → 解析中 → 已解析 / 解析失败）只在 update_status 一处落地，
避免多处随手改 status 造成状态乱跳。
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.exceptions import AppError
from app.models.enums import DocumentStatus
from app.models.orm.document import Document
from app.repositories.base import BaseRepository


class DocumentRepository(BaseRepository[Document]):
    """文档仓储。"""

    def __init__(self, session: Session) -> None:
        """绑定 documents 表。"""
        super().__init__(session, Document)

    def get_by_checksum(self, checksum: str) -> Document | None:
        """按 SHA-256 查询，实现秒传与去重。"""
        try:
            stmt = select(Document).where(Document.checksum == checksum).limit(1)
            return self._session.scalars(stmt).first()
        except SQLAlchemyError as exc:
            raise AppError("按 checksum 查询文档失败") from exc

    def update_status(self, document_id: int, status: str, error_msg: str | None = None) -> None:
        """更新解析状态（已上传/解析中/已解析/解析失败）。

        error_msg 仅在失败时写入；成功流转时显式清空，避免上次失败原因残留。
        """
        try:
            document = self._session.get(Document, document_id)
            if document is None:
                raise AppError(f"文档不存在: {document_id}")
            with self._session.begin_nested():
                document.status = status
                document.error_msg = error_msg if status == DocumentStatus.FAILED else None
                self._session.flush()
        except AppError:
            raise
        except SQLAlchemyError as exc:
            raise AppError("更新文档状态失败") from exc

    def update_chunk_count(self, document_id: int, count: int) -> None:
        """回填切片数量（解析完成后调用，供列表页展示）。"""
        try:
            document = self._session.get(Document, document_id)
            if document is None:
                raise AppError(f"文档不存在: {document_id}")
            with self._session.begin_nested():
                document.chunk_count = count
                self._session.flush()
        except AppError:
            raise
        except SQLAlchemyError as exc:
            raise AppError("回填切片数量失败") from exc

    def list_by_course(self, course_id: str, page: int, size: int) -> tuple[list[Document], int]:
        """按课程分页取文档，新上传的在前。"""
        try:
            total = self._session.scalar(
                select(func.count()).select_from(Document).where(Document.course_id == course_id)
            ) or 0
            stmt = (
                select(Document)
                .where(Document.course_id == course_id)
                .order_by(Document.created_at.desc(), Document.id.desc())
                .offset(max(page - 1, 0) * size)
                .limit(size)
            )
            return list(self._session.scalars(stmt).all()), int(total)
        except SQLAlchemyError as exc:
            raise AppError("按课程查询文档失败") from exc

    def list_by_status(self, status: str, limit: int = 50) -> list[Document]:
        """按状态取文档（解析失败重试、待索引扫描用）。"""
        try:
            stmt = (
                select(Document)
                .where(Document.status == status)
                .order_by(Document.id.asc())
                .limit(limit)
            )
            return list(self._session.scalars(stmt).all())
        except SQLAlchemyError as exc:
            raise AppError("按状态查询文档失败") from exc
