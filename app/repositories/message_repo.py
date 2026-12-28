# ── 文件说明 ────────────────────────────────────────────────
# 所在层：数据访问层（repository 仓库）：唯一能碰 MySQL / FAISS 的地方
# 干什么：消息仓库：messages 表。
# ────────────────────────────────────────────────────────────
"""【数据层】消息仓库：messages 表。

上下文窗口的取数顺序很容易写错，这里统一约定：
SQL 用 id DESC + LIMIT 取最近 N 条（走主键索引，快），
返回前再反转成时间升序，交给上层拼 Prompt 时不用再关心顺序。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.exceptions import AppError
from app.models.enums import MessageRole, MessageStatus
from app.models.orm.message import Message
from app.repositories.base import BaseRepository


class MessageRepository(BaseRepository[Message]):
    """消息仓储。"""

    def __init__(self, session: Session) -> None:
        """绑定 messages 表。"""
        super().__init__(session, Message)

    def list_recent(self, session_id: int, turns: int) -> list[Message]:
        """取最近 N 轮（用户+助手各算一条），按时间升序返回供拼上下文。"""
        try:
            # 一轮 = 1 问 + 1 答，故取 turns * 2 条；+1 是防御「只有问还没答」的半轮
            limit = max(1, int(turns)) * 2 + 1
            stmt = (
                select(Message)
                .where(Message.session_id == session_id)
                .order_by(Message.id.desc())
                .limit(limit)
            )
            rows = list(self._session.scalars(stmt).all())
            rows.reverse()
            return rows
        except SQLAlchemyError as exc:
            raise AppError("查询最近对话消息失败") from exc

    def list_page(self, session_id: int, page: int, size: int) -> tuple[list[Message], int]:
        """分页取历史消息（前端从旧到新展示）。"""
        try:
            total = self._session.scalar(
                select(func.count()).select_from(Message).where(Message.session_id == session_id)
            ) or 0
            stmt = (
                select(Message)
                .where(Message.session_id == session_id)
                .order_by(Message.id.asc())
                .offset(max(page - 1, 0) * size)
                .limit(size)
            )
            return list(self._session.scalars(stmt).all()), int(total)
        except SQLAlchemyError as exc:
            raise AppError("分页查询会话消息失败") from exc

    def set_feedback(self, message_id: int, value: int) -> None:
        """写入反馈值（1 有用 / -1 无用）。"""
        try:
            entity = self._session.get(Message, message_id)
            if entity is None:
                raise AppError(f"消息不存在: {message_id}")
            if entity.role != MessageRole.ASSISTANT.value:
                # 只允许对答案点反馈，防止前端传错 id 污染数据
                raise AppError("只能对助手回答提交反馈")
            with self._session.begin_nested():
                entity.feedback = value
                self._session.flush()
        except AppError:
            raise
        except SQLAlchemyError as exc:
            raise AppError("提交消息反馈失败") from exc

    def update_status(self, message_id: int, status: str, **fields: Any) -> None:
        """更新状态与耗时/token 统计。

        fields 白名单限制在「统计类字段」，避免通过本方法改写 role / session_id 这类结构性字段。
        """
        allowed = {"content", "max_score", "token_in", "token_out", "latency_ms", "retrieve_ms", "model_name"}
        try:
            entity = self._session.get(Message, message_id)
            if entity is None:
                raise AppError(f"消息不存在: {message_id}")
            with self._session.begin_nested():
                entity.status = status
                for key, value in fields.items():
                    if key not in allowed:
                        raise AppError(f"不允许更新的消息字段: {key}")
                    setattr(entity, key, value)
                self._session.flush()
        except AppError:
            raise
        except SQLAlchemyError as exc:
            raise AppError("更新消息状态失败") from exc

    def list_unanswered(self, limit: int = 20) -> list[Message]:
        """取拒答消息（学情分析中最有价值的「未命中」信号）。

        判据：已生成完成的答案，但其最高相关度低于门槛 τ（config 默认 0.62）。
        这里用常量而不是读配置，是因为仓库层不依赖配置对象；
        τ 调整时需同步本处常量，已在 README「已知取舍」中登记。
        """
        try:
            stmt = (
                select(Message)
                .where(
                    Message.role == MessageRole.ASSISTANT.value,
                    Message.status == MessageStatus.COMPLETED.value,
                    Message.max_score.is_not(None),
                    Message.max_score < 0.62,
                )
                .order_by(Message.id.desc())
                .limit(max(1, limit))
            )
            return list(self._session.scalars(stmt).all())
        except SQLAlchemyError as exc:
            raise AppError("查询未命中问题失败") from exc
