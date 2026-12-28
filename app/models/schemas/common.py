# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（接口出入参的 pydantic 模型）
# 干什么：通用响应结构、分页与错误体。
# ────────────────────────────────────────────────────────────
"""【模型层-Schemas】通用响应结构、分页与错误体。"""

from __future__ import annotations

from typing import Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class ErrorDetail(BaseModel):
    """错误明细，便于前端定位字段。"""

    code: str = Field(description="业务错误码（Business error code）")
    message: str = Field(description="用户可读文案（User-readable message）")
    field: str | None = Field(default=None, description="出错的请求字段（Request field in error）")


class ApiResponse(BaseModel, Generic[T]):
    """统一响应体：{code, message, data, trace_id}。"""

    code: int = 0
    message: str = "ok"
    data: T | None = None
    trace_id: str | None = None


class PageMeta(BaseModel):
    """分页元信息。"""

    page: int = 1
    size: int = 20
    total: int = 0
    pages: int = 0


class Page(BaseModel, Generic[T]):
    """分页数据体。"""

    items: list[T] = Field(default_factory=list)
    meta: PageMeta = Field(default_factory=PageMeta)


class PageQuery(BaseModel):
    """通用分页查询参数。"""

    page: int = Field(default=1, ge=1)
    size: int = Field(default=20, ge=1, le=100)


class IdResponse(BaseModel):
    """仅返回新建资源 id 的响应。"""

    id: int
