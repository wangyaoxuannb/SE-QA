# ── 文件说明 ────────────────────────────────────────────────
# 所在层：数据访问层（repository 仓库）：唯一能碰 MySQL / FAISS 的地方
# 干什么：掌握度仓库：mastery 表（user_id + knowledge_unit_id 联合主键）。
# ────────────────────────────────────────────────────────────
"""【数据层】掌握度仓库：mastery 表（user_id + knowledge_unit_id 联合主键）。

注意：本类的 get 覆盖了基类的 get(entity_id)，因为主键是复合键，
这是骨架里既定的签名，实现时按 (user_id, unit_id) 取值。
"""

from __future__ import annotations

from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.exceptions import AppError
from app.models.orm.document import Document
from app.models.orm.knowledge_unit import KnowledgeUnit
from app.models.orm.mastery import Mastery
from app.repositories.base import BaseRepository


class MasteryRepository(BaseRepository[Mastery]):
    """掌握度仓储。"""

    def __init__(self, session: Session) -> None:
        """绑定 mastery 表。"""
        super().__init__(session, Mastery)

    def get(self, user_id: int, unit_id: int) -> Mastery | None:
        """联合主键查询（覆盖基类单主键 get）。"""
        try:
            stmt = (
                select(Mastery)
                .where(Mastery.user_id == user_id, Mastery.knowledge_unit_id == unit_id)
                .limit(1)
            )
            return self._session.scalars(stmt).first()
        except SQLAlchemyError as exc:
            raise AppError("查询知识点掌握度失败") from exc

    def upsert(self, user_id: int, unit_id: int, value: float, attempts: int, correct: int) -> None:
        """存在则更新，不存在则插入。

        用 INSERT ... ON DUPLICATE KEY UPDATE 一条语句完成，
        避免「先查再写」在并发答题时产生两条记录。
        VALUES() 写法在 MySQL 8.0 中仍可用（8.0.20 起提示弃用，但未移除）。
        """
        try:
            sql = text(
                "INSERT INTO mastery (user_id, knowledge_unit_id, value, attempts, correct, updated_at) "
                "VALUES (:uid, :kid, :val, :att, :cor, NOW()) "
                "ON DUPLICATE KEY UPDATE "
                "  value = VALUES(value), attempts = VALUES(attempts), "
                "  correct = VALUES(correct), updated_at = NOW()"
            )
            with self._session.begin_nested():
                self._session.execute(
                    sql,
                    {
                        "uid": user_id,
                        "kid": unit_id,
                        "val": round(float(value), 3),
                        "att": int(attempts),
                        "cor": int(correct),
                    },
                )
                self._session.flush()
        except SQLAlchemyError as exc:
            raise AppError("写入知识点掌握度失败") from exc

    def list_by_user(self, user_id: int, limit: int = 50) -> list[Mastery]:
        """取用户掌握度列表，掌握度低的排前面（先补短板）。"""
        try:
            stmt = (
                select(Mastery)
                .where(Mastery.user_id == user_id)
                .order_by(Mastery.value.asc(), Mastery.updated_at.desc())
                .limit(max(1, limit))
            )
            return list(self._session.scalars(stmt).all())
        except SQLAlchemyError as exc:
            raise AppError("查询用户掌握度列表失败") from exc

    def list_weak_by_course(self, course_id: str, limit: int) -> list[Mastery]:
        """按课程取薄弱知识点（班级看板）。

        两跳 JOIN：mastery → knowledge_units → documents，
        因为课程归属只在 documents 上，不冗余进 mastery。
        """
        try:
            stmt = (
                select(Mastery)
                .join(KnowledgeUnit, KnowledgeUnit.id == Mastery.knowledge_unit_id)
                .join(Document, Document.id == KnowledgeUnit.document_id)
                .where(Document.course_id == course_id)
                .order_by(Mastery.value.asc(), Mastery.updated_at.desc())
                .limit(max(1, limit))
            )
            return list(self._session.scalars(stmt).all())
        except SQLAlchemyError as exc:
            raise AppError("查询课程薄弱知识点失败") from exc

    def list_weak_all(self, limit: int) -> list[Mastery]:
        """全库掌握度最低的记录（教师没指定课程时的班级看板兜底）。

        单课程原型里课程维度只有一个，教师页面不带 course_id 时不能直接空白，
        因此用「全库最低」代替「本课程最低」，口径差异已在 README 简化点中说明。
        """
        try:
            stmt = (
                select(Mastery)
                .order_by(Mastery.value.asc(), Mastery.updated_at.desc())
                .limit(max(1, limit))
            )
            return list(self._session.scalars(stmt).all())
        except SQLAlchemyError as exc:
            raise AppError("查询薄弱知识点失败") from exc
