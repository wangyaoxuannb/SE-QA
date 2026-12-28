# ── 文件说明 ────────────────────────────────────────────────
# 所在层：应用层（controller 路由）：只做参数校验、调 service、包装返回值
# 干什么：FastAPI 依赖注入。
# ────────────────────────────────────────────────────────────
"""【应用层】FastAPI 依赖注入。

所有依赖都在这里集中定义，路由函数通过 Depends 取用；
业务对象一律来自 AppContainer，路由内不 new 任何仓库或服务。

关于「当前用户怎么传到路由体」：骨架里除 /auth/me 外，路由函数签名都没有
`user` 参数（签名已锁定不能改），因此这里用 ContextVar 传递：
main.py 在 include_router 时挂 `dependencies=[Depends(get_current_user)]`，
该依赖解析完令牌后把 UserOut 写进 ContextVar，路由体再调用 `current_user()` 取。
ContextVar 天然按请求协程隔离，不会串号。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from fastapi import Depends, Header
from sqlalchemy.orm import Session

from app.core.config import AppConfig, get_config
from app.core.container import AppContainer, get_container_singleton
from app.core.exceptions import PermissionDeniedError, UnauthorizedError
from app.core.logging import get_logger
from app.core.security import decode_access_token, role_allows
from app.models.enums import UserRole
from app.models.schemas.auth import UserOut

logger = get_logger("api.deps")

# 当前请求的登录用户（由 get_current_user 写入）
_CURRENT_USER: ContextVar[UserOut | None] = ContextVar("seqa_current_user", default=None)


def get_config_dep() -> AppConfig:
    """取全局配置。"""
    return get_config()


def get_container() -> AppContainer:
    """取全局容器（进程内单例）。"""
    return get_container_singleton()


def get_db() -> Iterator[Session]:
    """每请求一个 ORM 会话，请求结束自动关闭。

    事务边界定在请求级（这是仓库层「只 begin_nested 不 commit」的前提）：
    - 正常返回：commit 后关闭；
    - 抛异常：rollback 后关闭，异常继续往上交给全局 handler。
    """
    container = get_container_singleton()
    session = container.session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


async def get_current_user(
    authorization: str | None = Header(default=None),
    container: AppContainer = Depends(get_container),
) -> Any:
    """解析 Bearer token 得到当前用户；auth.enabled=false 时返回 demo 用户。

    **为什么必须是 async**（踩过的坑，别改回同步）：
    本函数用 ContextVar 把用户传给「签名里没有 user 参数」的路由。
    Starlette 会把**同步**依赖丢进线程池执行，而线程池拿到的是当前上下文的
    *副本*，在线程里 `set()` 的值不会回传到请求主上下文——路由体随后调用
    `current_user()` 只能读到 None，于是一切接口都 401。
    写成 async 后，依赖跑在事件循环的请求上下文里，`set()` 才能被子线程中的
    路由体看见。
    """
    config: AppConfig = container.config

    # 关掉鉴权时给一个固定 demo 学生，方便本地联调与答辩演示
    if not config.auth.enabled:
        demo = UserOut(id=1, username="demo", display_name="演示用户（Demo User）", role=UserRole.STUDENT, dept="软件工程（Software Engineering）")
        _CURRENT_USER.set(demo)
        return demo

    token = _extract_bearer(authorization)
    if not token:
        raise UnauthorizedError("未登录或缺少 Authorization: Bearer <token>（Not logged in or missing Authorization header）")

    payload = decode_access_token(token, config.auth)
    try:
        user_id = int(payload.get("sub"))
    except (TypeError, ValueError) as exc:
        raise UnauthorizedError("令牌中的用户标识不合法（Invalid user identifier in token）") from exc

    # 用户信息每请求回查数据库：能及时反映「被停用/改角色」，代价是一次主键查询
    session = container.session_factory()
    try:
        user = container.user_repo(session).get(user_id)
        if user is None:
            raise UnauthorizedError("用户不存在（User not found）")
        if not bool(getattr(user, "is_active", True)):
            raise UnauthorizedError("账号已停用（Account disabled）")
        current = UserOut(
            id=int(user.id),
            username=str(user.username),
            display_name=user.display_name,
            role=_as_role(user.role),
            dept=user.dept,
        )
    finally:
        session.close()

    _CURRENT_USER.set(current)
    return current


def require_roles(roles: list[UserRole]) -> Any:
    """角色校验依赖工厂：用于教师/管理员专属接口。"""
    required = [str(getattr(item, "value", item)) for item in roles or []]

    def _checker(user: UserOut = Depends(get_current_user)) -> UserOut:
        """角色校验内层函数：判断当前用户角色是否在白名单内。"""
        role = str(getattr(user.role, "value", user.role))
        if not role_allows(role, required):
            raise PermissionDeniedError(f"需要角色 {required}，当前为 {role}（Required role: {required}, current: {role}）")
        return user

    return _checker


def current_user() -> UserOut:
    """路由体内取当前用户（读取 get_current_user 写入的 ContextVar）。"""
    user = _CURRENT_USER.get()
    if user is None:
        # 说明该路由没有挂鉴权依赖，属于装配遗漏：直接 401 比默默放行安全
        raise UnauthorizedError("当前请求未经过鉴权（Request not authenticated）")
    return user


def get_chat_service(
    db: Session = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> Any:
    """构造问答编排服务。"""
    return container.chat_service(db)


def get_retrieval_service(
    db: Session = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> Any:
    """构造检索服务（调试接口用）。"""
    return container.retrieval_service(db)


def get_generation_service(
    db: Session = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> Any:
    """构造生成与引用服务。"""
    return container.generation_service(db)


def get_knowledge_build_service(
    db: Session = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> Any:
    """构造知识构建服务（教师后台使用）。"""
    return container.knowledge_build_service(db)


def get_assessment_service(
    db: Session = Depends(get_db),
    container: AppContainer = Depends(get_container),
) -> Any:
    """构造学情与测评服务。"""
    return container.assessment_service(db)


def ensure_roles(user: UserOut, roles: list[UserRole]) -> UserOut:
    """在路由体内做角色校验（骨架里这些路由没有 Depends 参数，只能显式调用）。"""
    role = str(getattr(user.role, "value", user.role))
    required = [str(getattr(item, "value", item)) for item in roles or []]
    if not role_allows(role, required):
        raise PermissionDeniedError(f"需要角色 {required}，当前为 {role}（Required role: {required}, current: {role}）")
    return user


@contextmanager
def unit_of_work() -> Iterator[tuple[AppContainer, Session]]:
    """自管事务的会话作用域（给「签名里没有 Depends 参数」的路由用）。

    行为与 get_db 完全一致：正常结束 commit、异常 rollback、最终 close。
    为什么要它：骨架里多数路由函数没有 `db: Session = Depends(get_db)` 参数，
    而签名已锁定不能改，只能由路由体自己开一个同语义的事务边界。
    """
    container = get_container_singleton()
    session = container.session_factory()
    try:
        yield container, session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _extract_bearer(authorization: str | None) -> str:
    """从 Authorization 头里取出 Bearer token。"""
    if not authorization:
        return ""
    parts = str(authorization).strip().split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    # 兼容前端直接把裸 token 塞进来的写法（demo 常见）
    return parts[0].strip() if len(parts) == 1 else ""


def _as_role(value: Any) -> UserRole:
    """把数据库里的角色字符串转成枚举，未知值按学生处理。"""
    text = str(getattr(value, "value", value) or "")
    for item in UserRole:
        if item.value == text:
            return item
    logger.warning("未知角色值 %s，按学生处理", text)
    return UserRole.STUDENT
