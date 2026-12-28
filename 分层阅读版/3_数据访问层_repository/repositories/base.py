# ── 文件说明 ────────────────────────────────────────────────
# 所在层：数据访问层（repository 仓库）：唯一能碰 MySQL / FAISS 的地方
# 干什么：通用仓库基类：封装单表 CRUD 与分页，子类只补业务查询。
# ────────────────────────────────────────────────────────────
"""【数据层】通用仓库基类：封装单表 CRUD 与分页，子类只补业务查询。

异常与事务约定（全部实现都遵循这一套，后面不再重复解释）：
1. 读操作：SQLAlchemyError → 统一包成 AppError 抛出，不吞异常、不返回 None 冒充失败；
2. 写操作：统一用 `self._session.begin_nested()`（MySQL SAVEPOINT）包裹，
   保证单方法内部原子；整笔事务的 commit 由服务层决定，仓库不越权提交；
3. 唯一键冲突：IntegrityError → ConflictError（对应 HTTP 409），便于上层给出「重复上传」提示；
4. 所有 SQL 由 SQLAlchemy 生成并以 PyMySQL 驱动执行，不在仓库里手写游标。
"""

from __future__ import annotations

from typing import Any, Generic, TypeVar

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.exceptions import AppError, ConflictError
from app.models.orm.base import Base

T = TypeVar("T", bound=Base)


class BaseRepository(Generic[T]):
    """所有仓库的父类。

    属性：
        _session: 当前请求的 ORM 会话（由 container 注入，仓库内不 commit 整笔事务）
        _model: 对应 ORM 实体类
    """

    _session: Session
    _model: type[T]

    def __init__(self, session: Session, model: type[T]) -> None:
        """保存会话与实体类型。"""
        self._session = session
        self._model = model

    def get(self, entity_id: int) -> T | None:
        """按主键取单条，不存在返回 None。"""
        try:
            # Session.get 会先查 identity map，命中则不产生 SQL，适合高频回表
            return self._session.get(self._model, entity_id)
        except SQLAlchemyError as exc:
            raise AppError(f"{self._model.__tablename__} 按主键查询失败") from exc

    def get_many(self, ids: list[int]) -> list[T]:
        """按主键批量取，保持返回顺序与 ids 一致。"""
        if not ids:
            return []
        try:
            stmt = select(self._model).where(self._model.id.in_(ids))  # type: ignore[attr-defined]
            rows = self._session.scalars(stmt).all()
        except SQLAlchemyError as exc:
            raise AppError(f"{self._model.__tablename__} 批量查询失败") from exc
        # 数据库返回顺序不保证与入参一致，这里按 ids 重排，检索结果顺序才不会乱
        index = {row.id: row for row in rows}  # type: ignore[attr-defined]
        return [index[i] for i in ids if i in index]

    def list_page(self, page: int, size: int, **filters: Any) -> tuple[list[T], int]:
        """条件分页，返回 (列表, 总数)；filters 为等值条件，值为 None 时忽略。"""
        try:
            base_stmt = select(self._model)
            for key, value in filters.items():
                if value is None:
                    continue
                column = getattr(self._model, key, None)
                if column is None:
                    # 传了不存在的字段名：直接报错，避免静默忽略导致分页结果错误
                    raise AppError(f"分页条件字段不存在: {key}")
                base_stmt = base_stmt.where(column == value)

            total = self._session.scalar(
                select(func.count()).select_from(base_stmt.subquery())
            ) or 0
            offset = max(page - 1, 0) * size
            stmt = base_stmt.offset(offset).limit(size)
            items = list(self._session.scalars(stmt).all())
            return items, int(total)
        except AppError:
            raise
        except SQLAlchemyError as exc:
            raise AppError(f"{self._model.__tablename__} 分页查询失败") from exc

    def add(self, entity: T) -> T:
        """新增并 flush（拿到自增 id），事务由服务层提交。"""
        try:
            with self._session.begin_nested():
                self._session.add(entity)
                self._session.flush()
            return entity
        except IntegrityError as exc:
            # 唯一键冲突优先识别，上层可据此返回「已存在」
            raise ConflictError(f"{self._model.__tablename__} 记录已存在（唯一键冲突）") from exc
        except SQLAlchemyError as exc:
            raise AppError(f"{self._model.__tablename__} 新增失败") from exc

    def add_many(self, entities: list[T]) -> list[T]:
        """批量新增并 flush。"""
        if not entities:
            return []
        try:
            with self._session.begin_nested():
                self._session.add_all(entities)
                self._session.flush()
            return entities
        except IntegrityError as exc:
            raise ConflictError(f"{self._model.__tablename__} 批量写入存在唯一键冲突") from exc
        except SQLAlchemyError as exc:
            raise AppError(f"{self._model.__tablename__} 批量新增失败") from exc

    def update(self, entity: T, **fields: Any) -> T:
        """按字段更新。"""
        try:
            with self._session.begin_nested():
                for key, value in fields.items():
                    if not hasattr(entity, key):
                        raise AppError(f"更新字段不存在: {key}")
                    setattr(entity, key, value)
                self._session.flush()
            return entity
        except AppError:
            raise
        except IntegrityError as exc:
            raise ConflictError(f"{self._model.__tablename__} 更新触发唯一键冲突") from exc
        except SQLAlchemyError as exc:
            raise AppError(f"{self._model.__tablename__} 更新失败") from exc

    def delete(self, entity_id: int) -> bool:
        """按主键删除，返回是否命中。"""
        try:
            entity = self._session.get(self._model, entity_id)
            if entity is None:
                return False
            with self._session.begin_nested():
                self._session.delete(entity)
                self._session.flush()
            return True
        except SQLAlchemyError as exc:
            raise AppError(f"{self._model.__tablename__} 删除失败") from exc

    def count(self, **filters: Any) -> int:
        """条件计数。"""
        try:
            stmt = select(func.count()).select_from(self._model)
            for key, value in filters.items():
                if value is None:
                    continue
                column = getattr(self._model, key, None)
                if column is None:
                    raise AppError(f"统计条件字段不存在: {key}")
                stmt = stmt.where(column == value)
            return int(self._session.scalar(stmt) or 0)
        except AppError:
            raise
        except SQLAlchemyError as exc:
            raise AppError(f"{self._model.__tablename__} 计数失败") from exc
