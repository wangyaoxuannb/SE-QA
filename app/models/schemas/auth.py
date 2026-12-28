# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（接口出入参的 pydantic 模型）
# 干什么：鉴权相关 DTO。
# ────────────────────────────────────────────────────────────
"""【模型层-Schemas】鉴权相关 DTO。"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.models.enums import UserRole


class RegisterRequest(BaseModel):
    """注册请求。"""

    username: str = Field(min_length=3, max_length=64, description="登录名/学号（Username / Student ID）")
    password: str = Field(min_length=6, max_length=64)
    display_name: str | None = Field(default=None, max_length=64)
    role: UserRole = UserRole.STUDENT


class LoginRequest(BaseModel):
    """登录请求。"""

    username: str
    password: str


class UserOut(BaseModel):
    """用户对外视图。"""

    id: int
    username: str
    display_name: str | None = None
    role: UserRole
    dept: str | None = None


class TokenResponse(BaseModel):
    """登录成功返回的令牌。"""

    access_token: str
    token_type: str = "bearer"
    expires_in: int = Field(description="有效期秒数（Expiry in seconds）")
    user: UserOut
