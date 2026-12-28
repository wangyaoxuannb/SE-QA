# ── 文件说明 ────────────────────────────────────────────────
# 所在层：数据访问层（repository 仓库）：唯一能碰 MySQL / FAISS 的地方
# 干什么：会话仓库：sessions 表。
# ────────────────────────────────────────────────────────────
"""【数据层】会话仓库：sessions 表。

软删除约定：is_deleted=1 而非物理删除，历史问答日志保留 1 个学期后再归档，
这样学情统计不会因为用户点「删除会话」而丢数据。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.exceptions import AppError
from app.models.orm.session import ChatSession
from app.repositories.base import BaseRepository


class SessionRepository(BaseRepository[ChatSession]):
    """会话仓储。"""

    def __init__(self, session: Session) -> None:
        """绑定 sessions 表。"""
        super().__init__(session, ChatSession)

    def create(self, user_id: int, title: str, course_id: str | None = None) -> ChatSession:
        """新建会话，last_active_at 初始化为当前时间。"""
        try:
            entity = ChatSession(
                user_id=user_id,
                title=title or "新会话",
                course_id=course_id,
                turn_count=0,
                is_deleted=False,
                last_active_at=datetime.now(),
            )
            with self._session.begin_nested():
                self._session.add(entity)
                self._session.flush()
            return entity
        except SQLAlchemyError as exc:
            raise AppError("创建会话失败") from exc

    def list_by_user(self, user_id: int, page: int, size: int) -> tuple[list[ChatSession], int]:
        """按用户分页取会话，最近活跃优先（已删除的不返回）。"""
        try:
            total = self._session.scalar(
                select(func.count())
                .select_from(ChatSession)
                .where(ChatSession.user_id == user_id, ChatSession.is_deleted.is_(False))
            ) or 0
            stmt = (
                select(ChatSession)
                .where(ChatSession.user_id == user_id, ChatSession.is_deleted.is_(False))
                .order_by(ChatSession.last_active_at.desc(), ChatSession.id.desc())
                .offset(max(page - 1, 0) * size)
                .limit(size)
            )
            return list(self._session.scalars(stmt).all()), int(total)
        except SQLAlchemyError as exc:
            raise AppError("查询用户会话列表失败") from exc

    def touch(self, session_id: int, incr_turn: bool = True) -> None:
        """刷新 last_active_at 并累加轮次。

        用 SQL 层的 turn_count + 1 而不是「读出来再写回」，避免并发两问互相覆盖计数。
        """
        try:
            entity = self._session.get(ChatSession, session_id)
            if entity is None:
                raise AppError(f"会话不存在: {session_id}")
            with self._session.begin_nested():
                entity.last_active_at = datetime.now()
                if incr_turn:
                    entity.turn_count = (entity.turn_count or 0) + 1
                self._session.flush()
        except AppError:
            raise
        except SQLAlchemyError as exc:
            raise AppError("更新会话活跃时间失败") from exc

    def soft_delete(self, session_id: int) -> None:
        """软删除会话，保留消息与引用供审计与学情统计。"""
        try:
            entity = self._session.get(ChatSession, session_id)
            if entity is None:
                raise AppError(f"会话不存在: {session_id}")
            with self._session.begin_nested():
                entity.is_deleted = True
                self._session.flush()
        except AppError:
            raise
        except SQLAlchemyError as exc:
            raise AppError("删除会话失败") from exc

    def count_by_user(self, user_id: int) -> int:
        """用户有效会话数（新建会话前的配额校验）。"""
        try:
            stmt = (
                select(func.count())
                .select_from(ChatSession)
                .where(ChatSession.user_id == user_id, ChatSession.is_deleted.is_(False))
            )
            return int(self._session.scalar(stmt) or 0)
        except SQLAlchemyError as exc:
            raise AppError("统计用户会话数量失败") from exc
