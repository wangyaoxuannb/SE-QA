# ── 文件说明 ────────────────────────────────────────────────
# 所在层：应用层（controller 路由）：只做参数校验、调 service、包装返回值
# 干什么：后台用户与角色管理接口（仅管理员可用）。
# ────────────────────────────────────────────────────────────
"""【应用层】后台用户与角色管理接口。

给前端「用户与角色管理」页面使用：
- GET    /api/v1/users                 分页列表（关键字 + 角色过滤）
- GET    /api/v1/users/stats           顶部统计卡片
- POST   /api/v1/users                 新增用户
- PATCH  /api/v1/users/{user_id}       改角色 / 启停 / 姓名 / 院系
- POST   /api/v1/users/{user_id}/reset-password  重置密码

分层：本模块只做参数校验与调服务，数据访问全部在 UserRepository 里。
"""

from __future__ import annotations

from fastapi import APIRouter, Query, status

from app.api.deps import current_user, ensure_roles, unit_of_work
from app.models.enums import UserRole
from app.models.schemas.common import ApiResponse, Page, PageMeta
from app.models.schemas.user import (
    PasswordResetRequest,
    UserAdminOut,
    UserCreateRequest,
    UserStatsOut,
    UserUpdateRequest,
)

router = APIRouter(prefix="/users", tags=["用户与角色（Users & Roles）"])

# 后台管理只允许管理员进入（助教/教师不能改角色）
_ADMIN_ONLY = [UserRole.ADMIN]


@router.get("", response_model=ApiResponse[Page[UserAdminOut]], summary="用户列表（User List）")
def list_users(
    page: int = Query(default=1, ge=1),
    size: int = Query(default=10, ge=1, le=100),
    keyword: str | None = Query(default=None, description="按登录名/姓名模糊搜索（Search by username or name）"),
    role: str | None = Query(default=None, description="按角色过滤，如 学生/教师/管理员（Filter by role）"),
) -> ApiResponse[Page[UserAdminOut]]:
    """分页查询用户（管理员）。"""
    ensure_roles(current_user(), _ADMIN_ONLY)
    with unit_of_work() as (container, session):
        service = container.user_service(session)
        items, total = service.list_users(page, size, keyword=keyword, role=role)
        return ApiResponse(
            data=Page[UserAdminOut](
                items=items,
                meta=PageMeta(
                    page=page,
                    size=size,
                    total=int(total),
                    pages=(int(total) + size - 1) // size if total else 0,
                ),
            )
        )


@router.get("/stats", response_model=ApiResponse[UserStatsOut], summary="用户统计（User Stats）")
def user_stats() -> ApiResponse[UserStatsOut]:
    """用户管理页顶部四个统计卡片。"""
    ensure_roles(current_user(), _ADMIN_ONLY)
    with unit_of_work() as (container, session):
        service = container.user_service(session)
        return ApiResponse(data=service.stats())


@router.post("", response_model=ApiResponse[UserAdminOut], status_code=status.HTTP_201_CREATED, summary="新增用户（Create User）")
def create_user(payload: UserCreateRequest) -> ApiResponse[UserAdminOut]:
    """管理员新增账号（用户名唯一、密码至少 6 位）。"""
    ensure_roles(current_user(), _ADMIN_ONLY)
    with unit_of_work() as (container, session):
        service = container.user_service(session)
        return ApiResponse(data=service.create_user(payload))


@router.patch("/{user_id}", response_model=ApiResponse[UserAdminOut], summary="修改用户（Update User）")
def update_user(user_id: int, payload: UserUpdateRequest) -> ApiResponse[UserAdminOut]:
    """改角色、启停账号、改姓名与院系。"""
    ensure_roles(current_user(), _ADMIN_ONLY)
    with unit_of_work() as (container, session):
        service = container.user_service(session)
        return ApiResponse(data=service.update_user(user_id, payload))


@router.post("/{user_id}/reset-password", response_model=ApiResponse[dict], summary="重置密码（Reset Password）")
def reset_password(user_id: int, payload: PasswordResetRequest) -> ApiResponse[dict]:
    """把指定用户的密码重置为新密码（不回显明文）。"""
    ensure_roles(current_user(), _ADMIN_ONLY)
    with unit_of_work() as (container, session):
        service = container.user_service(session)
        service.reset_password(user_id, payload.new_password)
        return ApiResponse(data={"user_id": user_id, "reset": True})
