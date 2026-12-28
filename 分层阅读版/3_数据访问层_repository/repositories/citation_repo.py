# ── 文件说明 ────────────────────────────────────────────────
# 所在层：数据访问层（repository 仓库）：唯一能碰 MySQL / FAISS 的地方
# 干什么：引用仓库：citations 表。
# ────────────────────────────────────────────────────────────
"""【数据层】引用仓库：citations 表。

引用是「答案可信度」的物证，因此这里不做任何自动修正：
写入什么就是什么，是否可定位的校验在服务层（generation_service.validate_citations）。
"""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.exceptions import AppError, ConflictError
from app.models.orm.citation import Citation
from app.repositories.base import BaseRepository


class CitationRepository(BaseRepository[Citation]):
    """引用仓储。"""

    def __init__(self, session: Session) -> None:
        """绑定 citations 表。"""
        super().__init__(session, Citation)

    def list_by_message(self, message_id: int) -> list[Citation]:
        """按消息取引用，rank_no 升序（对应答案里的 [1][2][3]）。"""
        try:
            stmt = (
                select(Citation)
                .where(Citation.message_id == message_id)
                .order_by(Citation.rank_no.asc(), Citation.id.asc())
            )
            return list(self._session.scalars(stmt).all())
        except SQLAlchemyError as exc:
            raise AppError("查询消息引用失败") from exc

    def bulk_add(self, citations: list[Citation]) -> list[Citation]:
        """批量写入引用（一条答案的多个角标一次性落库）。"""
        if not citations:
            return []
        try:
            with self._session.begin_nested():
                self._session.add_all(citations)
                self._session.flush()
            return citations
        except IntegrityError as exc:
            # 同一 message 的 rank_no 唯一，重复绑定说明装配逻辑有 bug，必须暴露
            raise ConflictError("引用角标重复：同一答案的 rank_no 不能重复") from exc
        except SQLAlchemyError as exc:
            raise AppError("批量写入引用失败") from exc

    def delete_by_message(self, message_id: int) -> int:
        """删除某条消息的全部引用（重新生成前清理旧引用，避免角标错位）。"""
        try:
            with self._session.begin_nested():
                result = self._session.execute(
                    delete(Citation).where(Citation.message_id == message_id)
                )
                self._session.flush()
            return int(result.rowcount or 0)
        except SQLAlchemyError as exc:
            raise AppError("删除消息引用失败") from exc
