# ── 文件说明 ────────────────────────────────────────────────
# 所在层：服务层（service 业务逻辑）：所有业务流程都写在这一层
# 干什么：后台用户与角色管理服务（给前端「用户与角色管理」页使用）。
# ────────────────────────────────────────────────────────────
"""【服务层】用户与角色管理服务。

职责：管理员视角的用户增删改查、重置密码、统计卡片数据。
约束（沿用项目永久规则）：
- 不写 SQL、不 import pymysql，全部数据访问交给 UserRepository；
- 密码哈希属于安全工具（core.security），在这一层完成；
- 数据库异常在仓库层已转成 AppError，这里只补充业务校验。
"""

from __future__ import annotations

from typing import Any

from app.core.exceptions import AppError, ConflictError, NotFoundError
from app.core.logging import get_logger
from app.core.security import hash_password
from app.models.enums import KUState, UserRole
from app.models.schemas.user import (
    UserAdminOut,
    UserCreateRequest,
    UserStatsOut,
    UserUpdateRequest,
)
from app.repositories.interfaces import (
    KnowledgeUnitRepositoryProtocol,
    UserRepositoryProtocol,
)

logger = get_logger("service.user")

# 密码最短长度：与服务层校验保持一致，避免出现 5 位密码能登录的漏洞
_MIN_PASSWORD_LEN = 6


class UserService:
    """用户与角色管理（管理员后台）。"""

    def __init__(
        self,
        user_repo: UserRepositoryProtocol,
        knowledge_unit_repo: KnowledgeUnitRepositoryProtocol | None = None,
    ) -> None:
        """注入仓库。

        :param user_repo: 用户仓库
        :param knowledge_unit_repo: 知识单元仓库（仅用于统计待审核/已发布数量，可为空）
        """
        self._users = user_repo
        self._units = knowledge_unit_repo

    # ---------------- 查询 ----------------
    def list_users(
        self,
        page: int = 1,
        size: int = 20,
        keyword: str | None = None,
        role: str | None = None,
    ) -> tuple[list[UserAdminOut], int]:
        """分页查询用户，返回 (当前页 DTO 列表, 总条数)。"""
        try:
            items, total = self._users.list_users(page, size, keyword=keyword, role=role)
            return [self._to_dto(item) for item in items], int(total)
        except AppError:
            raise
        except Exception as exc:  # noqa: BLE001 - 兜底：任何意外都转成业务异常，不裸抛给接口
            logger.error("查询用户列表失败: %s", exc)
            raise AppError("查询用户列表失败（Failed to list users）") from exc

    def stats(self) -> UserStatsOut:
        """统计卡片：用户总数、教师人数、待审核单元、已发布单元。"""
        total = 0
        teachers = 0
        pending = 0
        published = 0
        try:
            total = int(self._users.count())
            teachers = int(self._users.count_by_role(UserRole.TEACHER.value))
            if self._units is not None:
                _, pending_total = self._units.list_by_state(KUState.PENDING_REVIEW.value, 1, 1)
                _, published_total = self._units.list_by_state(KUState.PUBLISHED.value, 1, 1)
                pending = int(pending_total)
                published = int(published_total)
        except AppError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.error("统计用户数据失败: %s", exc)
            raise AppError("统计用户数据失败（Failed to collect user stats）") from exc

        return UserStatsOut(total=total, teachers=teachers, pending_units=pending, published_units=published)

    # ---------------- 增删改 ----------------
    def create_user(self, payload: UserCreateRequest) -> UserAdminOut:
        """管理员创建账号（用户名唯一、密码长度校验）。"""
        username = payload.username.strip()
        if len(payload.password) < _MIN_PASSWORD_LEN:
            raise AppError(f"密码至少 {_MIN_PASSWORD_LEN} 位（Password must be at least {_MIN_PASSWORD_LEN} chars）")
        if self._users.username_exists(username):
            raise ConflictError(f"用户名已被占用（Username already taken）: {username}")

        try:
            from app.models.orm.user import User  # 局部导入：保持模块顶部依赖干净

            entity = User(
                username=username,
                password_hash=hash_password(payload.password),
                display_name=(payload.display_name or username)[:64],
                role=payload.role.value,
                dept=(payload.dept or None),
                is_active=True,
            )
            saved = self._users.add(entity)
            logger.info("管理员新增用户 username=%s role=%s", saved.username, saved.role)
            return self._to_dto(saved)
        except AppError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.error("创建用户失败 username=%s: %s", username, exc)
            raise AppError("创建用户失败（Failed to create user）") from exc

    def update_user(self, user_id: int, payload: UserUpdateRequest) -> UserAdminOut:
        """修改角色 / 启停 / 姓名 / 院系。"""
        if self._users.get(user_id) is None:
            raise NotFoundError(f"用户不存在（User not found）: {user_id}")

        fields: dict[str, Any] = {}
        if payload.role is not None:
            fields["role"] = payload.role.value
        if payload.is_active is not None:
            fields["is_active"] = bool(payload.is_active)
        if payload.display_name is not None:
            fields["display_name"] = payload.display_name[:64]
        if payload.dept is not None:
            fields["dept"] = payload.dept[:80]

        if not fields:
            current = self._users.get(user_id)
            if current is None:
                raise NotFoundError(f"用户不存在（User not found）: {user_id}")
            return self._to_dto(current)

        try:
            updated = self._users.update_fields(user_id, **fields)
            logger.info("管理员修改用户 user_id=%s fields=%s", user_id, list(fields))
            return self._to_dto(updated)
        except AppError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.error("修改用户失败 user_id=%s: %s", user_id, exc)
            raise AppError("修改用户失败（Failed to update user）") from exc

    def reset_password(self, user_id: int, new_password: str) -> None:
        """管理员重置密码（只改哈希，不回显明文）。"""
        if len(new_password) < _MIN_PASSWORD_LEN:
            raise AppError(f"新密码至少 {_MIN_PASSWORD_LEN} 位（Password must be at least {_MIN_PASSWORD_LEN} chars）")
        if self._users.get(user_id) is None:
            raise NotFoundError(f"用户不存在（User not found）: {user_id}")

        try:
            self._users.set_password_hash(user_id, hash_password(new_password))
            logger.info("管理员重置密码 user_id=%s", user_id)
        except AppError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.error("重置密码失败 user_id=%s: %s", user_id, exc)
            raise AppError("重置密码失败（Failed to reset password）") from exc

    # ---------------- 内部工具 ----------------
    def _to_dto(self, user: Any) -> UserAdminOut:
        """ORM User → UserAdminOut（角色字符串做枚举兜底）。"""
        raw_role = str(getattr(user, "role", "") or "")
        role = UserRole.STUDENT
        for item in UserRole:
            if item.value == raw_role:
                role = item
                break
        return UserAdminOut(
            id=int(getattr(user, "id", 0) or 0),
            username=str(getattr(user, "username", "")),
            display_name=getattr(user, "display_name", None),
            role=role,
            dept=getattr(user, "dept", None),
            is_active=bool(getattr(user, "is_active", True)),
            created_at=getattr(user, "created_at", None),
        )
