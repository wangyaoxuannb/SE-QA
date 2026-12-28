# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（接口出入参的 pydantic 模型）
# 干什么：测评与学情 DTO。
# ────────────────────────────────────────────────────────────
"""【模型层-Schemas】测评与学情 DTO。

类定义顺序即依赖顺序：单题 → 答卷 → 逐题解析 → 汇总结果 → 掌握度/看板。
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.models.enums import QuestionType


class QuestionOut(BaseModel):
    """抽到的一道题。"""

    question_id: int
    knowledge_unit_id: int
    unit_name: str
    question_type: QuestionType
    question: str
    max_score: float = 10


class AnswerItem(BaseModel):
    """单题作答。"""

    question_id: int
    answer: str


class AssessmentSubmitRequest(BaseModel):
    """提交答卷：客观题同步批改，主观题异步。"""

    answers: list[AnswerItem] = Field(min_length=1)


class AssessmentDetailOut(BaseModel):
    """逐题解析。"""

    question_id: int
    knowledge_unit_id: int
    score: float
    max_score: float
    correct: bool
    comment: str = ""


class AssessmentResultOut(BaseModel):
    """批改结果：先返回客观题成绩，主观题标注待批改。"""

    total_score: float
    max_score: float
    details: list[AssessmentDetailOut] = Field(default_factory=list)
    pending_count: int = 0


class MasteryOut(BaseModel):
    """知识点掌握度视图。"""

    knowledge_unit_id: int
    unit_name: str
    value: float
    attempts: int
    correct: int


class DashboardOut(BaseModel):
    """班级学情看板聚合结果。"""

    class_id: str | None = None
    weak_units: list[MasteryOut] = Field(default_factory=list)
    top_unanswered_questions: list[str] = Field(default_factory=list)


class AnswerRecordOut(BaseModel):
    """一条作答记录（「我的答卷」与「答卷批改」两个列表共用同一结构）。"""

    id: int
    knowledge_unit_id: int
    unit_name: str
    question: str
    answer: str
    score: float
    max_score: float
    status: str          # 待批改 / 已批改
    comment: str = ""
    created_at: str | None = None


class GradeRequest(BaseModel):
    """教师批改一条答卷的入参。"""

    score: float = Field(ge=0, description="打分（不得超过该题满分）")
    comment: str = Field(default="", description="批改意见")


class AutoGradeResultOut(BaseModel):
    """一键自动批改的结果统计。"""

    graded: int          # 成功批改条数
    failed: int          # 失败条数（单条失败不影响其它条）
