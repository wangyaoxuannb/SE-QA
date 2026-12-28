# ── 文件说明 ────────────────────────────────────────────────
# 所在层：数据访问层（repository 仓库）：唯一能碰 MySQL / FAISS 的地方
# 干什么：测评仓库：assessments 表。
# ────────────────────────────────────────────────────────────
"""【数据层】测评仓库：assessments 表。

批改与掌握度更新属于服务层；本仓库只负责「取题源、落成绩、出统计」。
"""

from __future__ import annotations

from sqlalchemy import case, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.exceptions import AppError
from app.models.enums import AssessmentStatus
from app.models.orm.assessment import Assessment
from app.repositories.base import BaseRepository


class AssessmentRepository(BaseRepository[Assessment]):
    """测评仓储。"""

    def __init__(self, session: Session) -> None:
        """绑定 assessments 表。"""
        super().__init__(session, Assessment)

    def list_by_user(self, user_id: int, page: int, size: int) -> tuple[list[Assessment], int]:
        """分页取用户作答记录，最近作答在前。"""
        try:
            total = self._session.scalar(
                select(func.count()).select_from(Assessment).where(Assessment.user_id == user_id)
            ) or 0
            stmt = (
                select(Assessment)
                .where(Assessment.user_id == user_id)
                .order_by(Assessment.created_at.desc(), Assessment.id.desc())
                .offset(max(page - 1, 0) * size)
                .limit(size)
            )
            return list(self._session.scalars(stmt).all()), int(total)
        except SQLAlchemyError as exc:
            raise AppError("查询用户测评记录失败") from exc

    def list_wrong(self, user_id: int, limit: int) -> list[Assessment]:
        """错题：得分 < 满分 60%。

        用 SQL 里直接算比例（score < max_score * 0.6），不把全部记录拉回来再筛，
        错题本规模会随学期增长，必须在库内过滤。
        """
        try:
            stmt = (
                select(Assessment)
                .where(
                    Assessment.user_id == user_id,
                    Assessment.score < Assessment.max_score * 0.6,
                )
                .order_by(Assessment.created_at.desc(), Assessment.id.desc())
                .limit(max(1, limit))
            )
            return list(self._session.scalars(stmt).all())
        except SQLAlchemyError as exc:
            raise AppError("查询错题失败") from exc

    def list_pending(self, limit: int) -> list[Assessment]:
        """待批改的主观题（异步批改队列的取数入口）。"""
        try:
            stmt = (
                select(Assessment)
                .where(Assessment.status == AssessmentStatus.PENDING.value)
                .order_by(Assessment.id.asc())
                .limit(max(1, limit))
            )
            return list(self._session.scalars(stmt).all())
        except SQLAlchemyError as exc:
            raise AppError("查询待批改测评失败") from exc

    def update_grade(self, assessment_id: int, score: float, comment: str) -> None:
        """回填分数与批改意见（批改完成后状态置「已批改」）。"""
        try:
            entity = self._session.get(Assessment, assessment_id)
            if entity is None:
                raise AppError(f"测评记录不存在: {assessment_id}")
            with self._session.begin_nested():
                entity.score = score
                entity.comment = comment
                entity.status = AssessmentStatus.GRADED.value
                self._session.flush()
        except AppError:
            raise
        except SQLAlchemyError as exc:
            raise AppError("回填测评批改结果失败") from exc

    def stats_by_user(self, user_id: int) -> dict:
        """统计作答数、正确数、平均分（学情看板）。

        正确判据与 ORM 的 Assessment.is_correct 保持一致：得分 ≥ 满分 60%。
        一次聚合查询算完，避免把明细拉回 Python 再统计。
        """
        try:
            stmt = select(
                func.count(Assessment.id),
                func.coalesce(
                    func.sum(case((Assessment.score >= Assessment.max_score * 0.6, 1), else_=0)),
                    0,
                ),
                func.coalesce(func.avg(Assessment.score), 0),
            ).where(Assessment.user_id == user_id)
            row = self._session.execute(stmt).one()
            return {
                "attempts": int(row[0] or 0),
                "correct": int(row[1] or 0),
                "avg_score": float(row[2] or 0),
            }
        except SQLAlchemyError as exc:
            raise AppError("统计用户测评数据失败") from exc
