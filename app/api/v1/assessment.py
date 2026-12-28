# ── 文件说明 ────────────────────────────────────────────────
# 所在层：应用层（controller 路由）：只做参数校验、调 service、包装返回值
# 干什么：测评与学情。
# ────────────────────────────────────────────────────────────
"""【应用层】测评与学情。

学生接口：抽题 / 提交 / 错题本 / 我的掌握度（只操作自己的数据）；
教师接口：学情看板（传 course_id 看班级维度）。
"""

from __future__ import annotations

from fastapi import APIRouter, Query

from app.api.deps import current_user, ensure_roles, unit_of_work
from app.core.logging import get_logger
from app.models.enums import QuestionType, UserRole
from app.models.schemas.assessment import (
    AssessmentResultOut,
    AssessmentSubmitRequest,
    DashboardOut,
    MasteryOut,
    QuestionOut,
)
from app.models.schemas.common import ApiResponse

router = APIRouter(prefix="/assessment", tags=["测评与学情（Assessment & Mastery）"])
logger = get_logger("api.assessment")


@router.get("/questions", response_model=ApiResponse[list[QuestionOut]], summary="抽题（Draw Questions）")
def pick_questions(
    unit_ids: list[int] | None = Query(default=None),
    count: int = Query(default=5, ge=1, le=20),
    question_type: QuestionType = QuestionType.SHORT_ANSWER,
) -> ApiResponse[list[QuestionOut]]:
    """按知识点与题型抽题，薄弱知识点优先。"""
    user = current_user()
    with unit_of_work() as (container, session):
        service = container.assessment_service(session)
        questions = service.pick_questions(int(user.id), unit_ids, count, question_type)
        return ApiResponse(data=questions)


@router.post("/submit", response_model=ApiResponse[AssessmentResultOut], summary="提交答卷（Submit Assessment）")
def submit(payload: AssessmentSubmitRequest) -> ApiResponse[AssessmentResultOut]:
    """客观题同步出分，主观题异步批改。"""
    user = current_user()
    with unit_of_work() as (container, session):
        service = container.assessment_service(session)
        return ApiResponse(data=service.submit(int(user.id), payload))


@router.get("/wrong", response_model=ApiResponse[list[AssessmentResultOut]], summary="错题本（Wrong Questions）")
def wrong_questions(limit: int = Query(default=50, ge=1, le=200)) -> ApiResponse[list[AssessmentResultOut]]:
    """按遗忘曲线排序返回错题。"""
    user = current_user()
    with unit_of_work() as (container, session):
        service = container.assessment_service(session)
        return ApiResponse(data=service.list_wrong_questions(int(user.id), limit))


@router.get("/mastery", response_model=ApiResponse[list[MasteryOut]], summary="掌握度（Mastery）")
def mastery() -> ApiResponse[list[MasteryOut]]:
    """返回当前用户各知识点掌握度。"""
    user = current_user()
    with unit_of_work() as (container, session):
        service = container.assessment_service(session)
        return ApiResponse(data=service.list_mastery(int(user.id)))


@router.get("/dashboard", response_model=ApiResponse[DashboardOut], summary="学情看板（Learning Dashboard）")
def dashboard(course_id: str | None = None) -> ApiResponse[DashboardOut]:
    """教师视角：薄弱知识点与高频未命中问题。"""
    user = current_user()
    role = str(getattr(user.role, "value", user.role))
    if role in {UserRole.TEACHER.value, UserRole.ASSISTANT.value, UserRole.ADMIN.value}:
        # 教师：看班级（课程）维度的薄弱项
        with unit_of_work() as (container, session):
            service = container.assessment_service(session)
            return ApiResponse(data=service.dashboard(course_id))
    # 学生：只能看自己的薄弱项，course_id 参数对其无意义，故显式忽略
    with unit_of_work() as (container, session):
        service = container.assessment_service(session)
        return ApiResponse(data=service.dashboard(None, int(user.id)))
