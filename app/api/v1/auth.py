# ── 文件说明 ────────────────────────────────────────────────
# 所在层：应用层（controller 路由）：只做参数校验、调 service、包装返回值
# 干什么：注册、登录、当前用户。
# ────────────────────────────────────────────────────────────
"""【应用层】注册、登录、当前用户。

原型用本地账号 + JWT；生产应接学校统一认证（见 README 的「原型 vs 生产」表）。
注册开关由 config.auth.allow_register 控制：答辩演示时可临时关闭，避免被乱注册。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import current_user, get_current_user, unit_of_work
from app.core.exceptions import ConflictError, PermissionDeniedError, UnauthorizedError
from app.core.logging import get_logger
from app.core.security import create_access_token, hash_password, verify_password
from app.models.enums import UserRole
from app.models.orm.user import User
from app.models.schemas.auth import LoginRequest, RegisterRequest, TokenResponse, UserOut
from app.models.schemas.common import ApiResponse

router = APIRouter(prefix="/auth", tags=["鉴权（Authentication）"])
logger = get_logger("api.auth")


@router.post("/register", response_model=ApiResponse[UserOut], summary="注册（Register）")
def register(payload: RegisterRequest) -> ApiResponse[UserOut]:
    """创建账号；auth.allow_register=false 时返回 403。"""
    with unit_of_work() as (container, session):
        config = container.config
        if not config.auth.allow_register:
            raise PermissionDeniedError("当前环境已关闭注册，请联系教师开通账号（Registration disabled, contact teacher for an account）")

        repo = container.user_repo(session)
        if repo.get_by_username(payload.username) is not None:
            raise ConflictError("用户名已被占用（Username already taken）")

        # 原型允许注册时自选角色（便于演示教师/学生两条链路）；
        # 生产必须由管理员审批，不能由请求体决定角色
        user = User(
            username=payload.username,
            password_hash=hash_password(payload.password),
            display_name=payload.display_name or payload.username,
            role=payload.role.value if isinstance(payload.role, UserRole) else str(payload.role),
            is_active=True,
        )
        saved = repo.add(user)
        logger.info("新用户注册 username=%s role=%s", saved.username, saved.role)
        return ApiResponse(data=_to_user_out(saved))


@router.post("/login", response_model=ApiResponse[TokenResponse], summary="登录（Login）")
def login(payload: LoginRequest) -> ApiResponse[TokenResponse]:
    """校验密码并签发 JWT。"""
    with unit_of_work() as (container, session):
        config = container.config
        repo = container.user_repo(session)
        user = repo.get_by_username(payload.username)

        # 用户不存在与密码错误返回同一句提示：避免被枚举出哪些学号注册过
        if user is None or not verify_password(payload.password, str(user.password_hash)):
            raise UnauthorizedError("用户名或密码错误（Invalid username or password）")
        if not bool(getattr(user, "is_active", True)):
            raise UnauthorizedError("账号已停用（Account disabled）")

        role = str(getattr(user.role, "value", user.role) or UserRole.STUDENT.value)
        token = create_access_token(str(user.id), role, config.auth)
        return ApiResponse(
            data=TokenResponse(
                access_token=token,
                token_type="bearer",
                expires_in=int(config.auth.access_token_expire_minutes) * 60,
                user=_to_user_out(user),
            )
        )


@router.get("/me", response_model=ApiResponse[UserOut], summary="当前用户（Current User）")
def me(user: UserOut = Depends(get_current_user)) -> ApiResponse[UserOut]:
    """返回当前登录用户信息。"""
    # 依赖已经解析出 UserOut，直接回显即可（ContextVar 里也存了同一份）
    return ApiResponse(data=current_user() if user is None else user)


def _to_user_out(user: object) -> UserOut:
    """ORM User → UserOut（角色做枚举兜底）。"""
    raw_role = str(getattr(user, "role", "") or "")
    role = UserRole.STUDENT
    for item in UserRole:
        if item.value == raw_role:
            role = item
            break
    return UserOut(
        id=int(getattr(user, "id", 0) or 0),
        username=str(getattr(user, "username", "")),
        display_name=getattr(user, "display_name", None),
        role=role,
        dept=getattr(user, "dept", None),
    )
