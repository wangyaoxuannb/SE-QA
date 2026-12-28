# ── 文件说明 ────────────────────────────────────────────────
# 所在层：数据访问层（repository 仓库）：唯一能碰 MySQL / FAISS 的地方
# 干什么：用户仓库：users 表。
# ────────────────────────────────────────────────────────────
"""【数据层】用户仓库：users 表。

只做数据访问，密码哈希与令牌签发属于服务层（security.py）职责。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.exceptions import AppError
from app.models.orm.user import User
from app.repositories.base import BaseRepository


class UserRepository(BaseRepository[User]):
    """用户仓储。"""

    def __init__(self, session: Session) -> None:
        """绑定 users 表。"""
        super().__init__(session, User)

    def get_by_username(self, username: str) -> User | None:
        """按登录名查询（登录与注册查重）。"""
        try:
            stmt = select(User).where(User.username == username).limit(1)
            return self._session.scalars(stmt).first()
        except SQLAlchemyError as exc:
            raise AppError("按登录名查询用户失败") from exc

    def username_exists(self, username: str) -> bool:
        """登录名是否已占用。

        用 COUNT(1) 而不是取整行，只回一个数字，注册前校验更轻。
        """
        try:
            stmt = select(User.id).where(User.username == username).limit(1)
            return self._session.scalars(stmt).first() is not None
        except SQLAlchemyError as exc:
            raise AppError("校验登录名是否重复失败") from exc

    def set_active(self, user_id: int, active: bool) -> None:
        """启用/停用账号（管理员操作）。"""
        try:
            user = self._session.get(User, user_id)
            if user is None:
                raise AppError(f"用户不存在: {user_id}")
            with self._session.begin_nested():
                user.is_active = active
                self._session.flush()
        except AppError:
            raise
        except SQLAlchemyError as exc:
            raise AppError("更新用户启用状态失败") from exc
