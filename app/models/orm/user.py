# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（数据库表对应的 Python 类）
# 干什么：users 用户表。
# ────────────────────────────────────────────────────────────
"""【模型层-ORM】users 用户表。"""

from __future__ import annotations

from sqlalchemy import JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.orm.base import Base, TimestampMixin


class User(Base, TimestampMixin):
    """用户实体：学生 / 教师 / 助教 / 管理员。"""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, comment="登录名/学号")
    password_hash: Mapped[str] = mapped_column(String(128), nullable=False, comment="bcrypt 哈希")
    display_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    role: Mapped[str] = mapped_column(String(8), nullable=False, default="学生")
    dept: Mapped[str | None] = mapped_column(String(80), nullable=True)
    course_scope: Mapped[dict | None] = mapped_column(JSON, nullable=True, comment="可访问课程/班级")
    is_active: Mapped[bool] = mapped_column(default=True)

    def to_public_dict(self) -> dict:
        """转换为对外可见字段（不含 password_hash）。"""
        # 白名单式输出：新增字段时不会因为忘记排除而把密码/权限外泄
        return {
            "id": int(self.id),
            "username": self.username,
            "display_name": self.display_name,
            "role": str(getattr(self.role, "value", self.role) or ""),
            "dept": self.dept,
            "is_active": bool(self.is_active),
        }
