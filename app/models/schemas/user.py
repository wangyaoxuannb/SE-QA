# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（接口出入参的 pydantic 模型）
# 干什么：后台用户管理（用户与角色管理页）的出入参。
# ────────────────────────────────────────────────────────────
"""【模型层-Schemas】后台用户管理 DTO。

为什么单独一个文件：`auth.py` 里的 UserOut 是「我是谁」的精简视图，
后台表格还需要 is_active / created_at 等管理字段，混在一起会让登录接口
多返回敏感信息，所以拆成 UserAdminOut。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from app.models.enums import UserRole


class UserAdminOut(BaseModel):
    """后台用户列表项（管理员可见）。"""

    id: int
    username: str
    display_name: str | None = None
    role: UserRole
    dept: str | None = None
    is_active: bool = True
    created_at: datetime | None = None


class UserCreateRequest(BaseModel):
    """管理员新增用户。"""

    username: str = Field(min_length=3, max_length=64, description="登录名/学号（Username / Student ID）")
    password: str = Field(min_length=6, max_length=64, description="初始密码（Initial password）")
    display_name: str | None = Field(default=None, max_length=64)
    role: UserRole = UserRole.STUDENT
    dept: str | None = Field(default=None, max_length=80)


class UserUpdateRequest(BaseModel):
    """管理员修改用户（只传要改的字段）。"""

    role: UserRole | None = None
    is_active: bool | None = None
    display_name: str | None = Field(default=None, max_length=64)
    dept: str | None = Field(default=None, max_length=80)


class PasswordResetRequest(BaseModel):
    """管理员重置密码。"""

    new_password: str = Field(min_length=6, max_length=64, description="新密码（New password）")


class UserStatsOut(BaseModel):
    """用户管理页顶部的统计卡片数据。"""

    total: int = 0
    teachers: int = 0
    pending_units: int = 0
    published_units: int = 0
