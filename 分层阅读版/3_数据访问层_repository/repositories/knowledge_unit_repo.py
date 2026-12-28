# ── 文件说明 ────────────────────────────────────────────────
# 所在层：数据访问层（repository 仓库）：唯一能碰 MySQL / FAISS 的地方
# 干什么：知识单元仓库：knowledge_units 表。
# ────────────────────────────────────────────────────────────
"""【数据层】知识单元仓库：knowledge_units 表。

状态迁移（KUState）的合法性判定在 ORM 实体 can_transition_to 中，
本仓库只负责「按条件批量落库」，不做业务判断——这是分层边界。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.exceptions import AppError
from app.models.enums import KUState
from app.models.orm.document import Document
from app.models.orm.knowledge_unit import KnowledgeUnit
from app.repositories.base import BaseRepository


class KnowledgeUnitRepository(BaseRepository[KnowledgeUnit]):
    """知识单元仓储（含状态批量迁移）。"""

    def __init__(self, session: Session) -> None:
        """绑定 knowledge_units 表。"""
        super().__init__(session, KnowledgeUnit)

    def list_by_document(self, document_id: int) -> list[KnowledgeUnit]:
        """按文档取全部单元，order_no 升序（章节树按此顺序拼装）。"""
        try:
            stmt = (
                select(KnowledgeUnit)
                .where(KnowledgeUnit.document_id == document_id)
                .order_by(KnowledgeUnit.order_no.asc(), KnowledgeUnit.id.asc())
            )
            return list(self._session.scalars(stmt).all())
        except SQLAlchemyError as exc:
            raise AppError("按文档查询知识单元失败") from exc

    def list_by_state(self, state: str, page: int, size: int) -> tuple[list[KnowledgeUnit], int]:
        """按状态分页（审核队列：待审核）。"""
        try:
            base_stmt = select(KnowledgeUnit).where(KnowledgeUnit.state == state)
            total = self._session.scalar(
                select(func.count()).select_from(base_stmt.subquery())
            ) or 0
            stmt = (
                base_stmt.order_by(KnowledgeUnit.document_id.asc(), KnowledgeUnit.order_no.asc())
                .offset(max(page - 1, 0) * size)
                .limit(size)
            )
            return list(self._session.scalars(stmt).all()), int(total)
        except SQLAlchemyError as exc:
            raise AppError("按状态查询知识单元失败") from exc

    def list_published_by_course(self, course_id: str) -> list[KnowledgeUnit]:
        """取某课程已发布单元，供检索过滤。

        这里必须 JOIN documents：课程归属存在 documents.course_id 上，
        知识单元表没有冗余 course_id，直接查会取到别的课程。
        """
        try:
            stmt = (
                select(KnowledgeUnit)
                .join(Document, Document.id == KnowledgeUnit.document_id)
                .where(
                    Document.course_id == course_id,
                    KnowledgeUnit.state == KUState.PUBLISHED.value,
                )
                .order_by(KnowledgeUnit.document_id.asc(), KnowledgeUnit.order_no.asc())
            )
            return list(self._session.scalars(stmt).all())
        except SQLAlchemyError as exc:
            raise AppError("查询课程已发布知识单元失败") from exc

    def bulk_add(self, units: list[KnowledgeUnit]) -> list[KnowledgeUnit]:
        """批量写入候选单元，返回带自增 id 的实体列表。"""
        if not units:
            return []
        try:
            with self._session.begin_nested():
                self._session.add_all(units)
                self._session.flush()
            return units
        except SQLAlchemyError as exc:
            raise AppError("批量写入知识单元失败") from exc

    def bulk_update_state(self, unit_ids: list[int], target_state: str, **extra: Any) -> int:
        """批量迁移状态，返回影响行数。

        extra 用于携带审核人、审核时间、退回理由等附字段；
        用一条 UPDATE 而不是逐条改，避免整批提交时半途失败留下「章节断裂」。
        """
        if not unit_ids:
            return 0
        values: dict[str, Any] = {"state": target_state}
        for key, value in extra.items():
            if not hasattr(KnowledgeUnit, key):
                raise AppError(f"状态迁移携带了不存在的字段: {key}")
            values[key] = value
        try:
            with self._session.begin_nested():
                result = self._session.execute(
                    update(KnowledgeUnit).where(KnowledgeUnit.id.in_(unit_ids)).values(**values)
                )
                self._session.flush()
            return int(result.rowcount or 0)
        except AppError:
            raise
        except SQLAlchemyError as exc:
            raise AppError("批量迁移知识单元状态失败") from exc

    def update_basic(self, unit_id: int, **fields: Any) -> None:
        """修正名称/摘要/章节等基础字段（人工校对用）。"""
        allowed = {"name", "summary", "chapter", "section", "level", "anchor", "page_no"}
        try:
            unit = self._session.get(KnowledgeUnit, unit_id)
            if unit is None:
                raise AppError(f"知识单元不存在: {unit_id}")
            with self._session.begin_nested():
                for key, value in fields.items():
                    if key not in allowed:
                        # 白名单之外（尤其是 state）一律拒绝，防止绕过状态机
                        raise AppError(f"不允许通过本方法修改字段: {key}")
                    setattr(unit, key, value)
                self._session.flush()
        except AppError:
            raise
        except SQLAlchemyError as exc:
            raise AppError("更新知识单元基础字段失败") from exc

    def count_by_state(self, state: str) -> int:
        """统计某状态单元数（看板与发布前校验）。"""
        try:
            stmt = select(func.count()).select_from(KnowledgeUnit).where(KnowledgeUnit.state == state)
            return int(self._session.scalar(stmt) or 0)
        except SQLAlchemyError as exc:
            raise AppError("统计知识单元状态数量失败") from exc
