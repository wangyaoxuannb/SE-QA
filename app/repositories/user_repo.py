# ── 文件说明 ────────────────────────────────────────────────
# 所在层：数据访问层（repository 仓库）：唯一能碰 MySQL / FAISS 的地方
# 干什么：用户仓库：users 表。
# ────────────────────────────────────────────────────────────
"""【数据层】用户仓库：users 表。

只做数据访问，密码哈希与令牌签发属于服务层（security.py）职责。
"""

from __future__ import annotations

from sqlalchemy import func, or_, select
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

    # ---------- 后台用户管理（前端「用户与角色管理」页用） ----------
    def list_users(
        self,
        page: int,
        size: int,
        keyword: str | None = None,
        role: str | None = None,
    ) -> tuple[list[User], int]:
        """按关键字（登录名/姓名）与角色分页查询用户。

        :param page: 页码，从 1 开始
        :param size: 每页条数
        :param keyword: 模糊关键字，命中 username 或 display_name
        :param role: 角色值（学生/教师/助教/管理员）
        :return: (当前页用户列表, 总条数)
        """
        try:
            stmt = select(User)
            count_stmt = select(func.count(User.id))

            conditions = []
            if keyword:
                like = f"%{keyword.strip()}%"
                conditions.append(or_(User.username.like(like), User.display_name.like(like)))
            if role:
                conditions.append(User.role == role)
            for cond in conditions:
                stmt = stmt.where(cond)
                count_stmt = count_stmt.where(cond)

            stmt = stmt.order_by(User.id.asc()).offset((page - 1) * size).limit(size)
            items = list(self._session.scalars(stmt).all())
            total = int(self._session.scalar(count_stmt) or 0)
            return items, total
        except SQLAlchemyError as exc:
            raise AppError("分页查询用户列表失败") from exc

    def update_fields(self, user_id: int, **fields: object) -> User:
        """按字段更新用户（角色、姓名、院系等），返回更新后的实体。

        只允许白名单字段，避免调用方顺手把 password_hash 改坏。
        """
        allowed = {"role", "display_name", "dept", "is_active"}
        clean = {key: value for key, value in fields.items() if key in allowed and value is not None}
        try:
            user = self._session.get(User, user_id)
            if user is None:
                raise AppError(f"用户不存在: {user_id}")
            with self._session.begin_nested():
                for key, value in clean.items():
                    setattr(user, key, value)
                self._session.flush()
            return user
        except AppError:
            raise
        except SQLAlchemyError as exc:
            raise AppError("更新用户信息失败") from exc

    def set_password_hash(self, user_id: int, password_hash: str) -> None:
        """写入新的密码哈希（重置密码用；哈希计算在服务层）。"""
        try:
            user = self._session.get(User, user_id)
            if user is None:
                raise AppError(f"用户不存在: {user_id}")
            with self._session.begin_nested():
                user.password_hash = password_hash
                self._session.flush()
        except AppError:
            raise
        except SQLAlchemyError as exc:
            raise AppError("重置用户密码失败") from exc

    def count_by_role(self, role: str) -> int:
        """统计某个角色的用户数量。"""
        try:
            stmt = select(func.count(User.id)).where(User.role == role)
            return int(self._session.scalar(stmt) or 0)
        except SQLAlchemyError as exc:
            raise AppError("统计角色人数失败") from exc
