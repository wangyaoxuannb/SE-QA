# ── 文件说明 ────────────────────────────────────────────────
# 所在层：服务层（service 业务逻辑）：所有业务流程都写在这一层
# 干什么：学情与测评服务。
# ────────────────────────────────────────────────────────────
"""【服务层】学情与测评服务。

职责：按知识点抽题、批改（客观题同步 / 主观题异步）、掌握度更新（α=0.3）、
错题本与班级看板聚合。

原型简化（已在 README「原型 vs 生产」中登记）：
- 没有独立题库表（questions），题目由知识单元即时生成，
  因此 `QuestionOut.question_id` 复用 `knowledge_unit_id`，
  作答提交时也按这个约定反查单元；
- 判分用「关键词覆盖率」而非标准答案比对——没有题库就没有标准答案，
  这一条是课程作业的显式取舍，生产必须换成题库 + 人工/模型批改。
"""

from __future__ import annotations

import re
import time
from collections import Counter

from app.core.config import AppConfig
from app.core.exceptions import AppError, NotFoundError
from app.core.logging import get_logger
from app.models.enums import AssessmentStatus, KUState, QuestionType
from app.models.orm.assessment import Assessment
from app.models.schemas.assessment import (
    AnswerRecordOut,
    AssessmentDetailOut,
    AssessmentResultOut,
    AssessmentSubmitRequest,
    AutoGradeResultOut,
    DashboardOut,
    GradeRequest,
    MasteryOut,
    QuestionOut,
)
from app.repositories.interfaces import (
    AssessmentRepositoryProtocol,
    KnowledgeUnitRepositoryProtocol,
    MasteryRepositoryProtocol,
)

logger = get_logger("service.assessment")

# 单题满分（原型固定 10 分，答辩演示够用）
_DEFAULT_MAX_SCORE = 10.0
# 掌握度指数滑动平均系数：new = (1-α)*old + α*本次
_ALPHA = 0.3
# 关键词提取：中文按 2-4 字滑窗取候选（无分词依赖），英文数字按词
_CJK = re.compile(r"[\u4e00-\u9fff]+")
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_+#.]*|\d+(?:\.\d+)?")
# 中文停用词：这些词出现在任何答案里都不算「命中要点」
_STOP = {"的", "了", "是", "和", "与", "在", "有", "对", "把", "被", "为", "以", "及", "或", "一个", "这个", "可以", "我们"}


class AssessmentService:
    """测评与学情。"""

    def __init__(
        self,
        assessment_repo: AssessmentRepositoryProtocol,
        mastery_repo: MasteryRepositoryProtocol,
        unit_repo: KnowledgeUnitRepositoryProtocol,
        config: AppConfig,
    ) -> None:
        """注入仓库与配置（掌握度平滑系数、及格线）。"""
        self._assessment_repo = assessment_repo
        self._mastery_repo = mastery_repo
        self._unit_repo = unit_repo
        self._config = config
        # 及格线用于「正确」判定，与 assessment_repo 里 score < max_score*0.6 的口径保持一致
        self._pass_ratio: float = 0.6
        # 主观题要点命中阈值：覆盖率低于它给 0 分，避免空答也拿分
        self._min_coverage: float = 0.15

    def pick_questions(self, user_id: int, unit_ids: list[int] | None, count: int, qtype: QuestionType) -> list[QuestionOut]:
        """按知识点与题型双维度抽题，薄弱知识点优先。"""
        limit = max(1, min(int(count or 5), 50))
        units = []

        if unit_ids:
            try:
                units = self._unit_repo.get_many([int(item) for item in unit_ids])
            except AppError as exc:
                raise AppError(f"读取知识点失败（Failed to load knowledge unit）: {exc}") from exc
        else:
            # 未指定知识点：用学情数据挑最薄弱的知识点（掌握度升序）
            try:
                mastery = self._mastery_repo.list_by_user(user_id, limit=100)
            except AppError as exc:
                raise AppError(f"读取学情失败（Failed to load mastery records）: {exc}") from exc
            weak_ids = [int(item.knowledge_unit_id) for item in sorted(mastery, key=lambda m: float(m.value))]
            if weak_ids:
                units = self._unit_repo.get_many(weak_ids[: limit * 2])
            if not units:
                raise AppError("未指定知识点且没有历史学情，无法抽题，请先指定 unit_ids（No unit selected and no history; please specify unit_ids）")

        # 只出「已发布」单元的题：候选/待审核内容还没过审，不能考学生
        published = [unit for unit in units if _unit_state(unit) == KUState.PUBLISHED.value]
        if not published:
            raise AppError("指定知识点中没有已发布的单元，无法抽题（No published unit in the selected knowledge points）")

        questions: list[QuestionOut] = []
        for unit in published[:limit]:
            questions.append(
                QuestionOut(
                    # question_id 复用 unit_id：原型无题库表，见模块 docstring 说明
                    question_id=int(unit.id),
                    knowledge_unit_id=int(unit.id),
                    unit_name=str(unit.name or ""),
                    question_type=qtype,
                    question=_make_question(unit, qtype),
                    max_score=_DEFAULT_MAX_SCORE,
                )
            )
        return questions

    def submit(self, user_id: int, payload: AssessmentSubmitRequest) -> AssessmentResultOut:
        """提交答卷：客观题同步出分，主观题入待批改队列并返回 pending_count。"""
        answers = list(payload.answers or [])
        if not answers:
            raise AppError("答卷为空（Answer sheet is empty）")

        unit_ids = [int(item.question_id) for item in answers]
        try:
            units = {int(unit.id): unit for unit in self._unit_repo.get_many(unit_ids)}
        except AppError as exc:
            raise AppError(f"读取知识点失败（Failed to load knowledge unit）: {exc}") from exc

        total = 0.0
        max_total = 0.0
        pending = 0
        details: list[AssessmentDetailOut] = []

        for item in answers:
            unit = units.get(int(item.question_id))
            if unit is None:
                # 单元被删/被归档：跳过而不是整份答卷报错，学生其它题的分数仍然有效
                logger.warning("提交的题目对应单元不存在 unit_id=%s", item.question_id)
                continue

            question_type = QuestionType.SHORT_ANSWER
            record = Assessment(
                user_id=user_id,
                knowledge_unit_id=int(unit.id),
                question_type=question_type.value,
                question=_make_question(unit, question_type),
                answer=(item.answer or "").strip(),
                score=0.0,
                max_score=_DEFAULT_MAX_SCORE,
                status=AssessmentStatus.PENDING.value,
            )
            try:
                saved = self._assessment_repo.add(record)
            except AppError as exc:
                raise AppError(f"保存作答失败（Failed to save answer）: {exc}") from exc

            max_total += _DEFAULT_MAX_SCORE
            # 原型只有简答题（无题库 → 无客观题标准答案），一律入待批改队列
            pending += 1
            details.append(
                AssessmentDetailOut(
                    question_id=int(unit.id),
                    knowledge_unit_id=int(unit.id),
                    score=0.0,
                    max_score=_DEFAULT_MAX_SCORE,
                    correct=False,
                    comment=f"待批改（记录 id={getattr(saved, 'id', 0)}）",
                )
            )

        if max_total == 0:
            raise AppError("答卷中没有可评分的题目（No gradable question in the answer sheet）")
        return AssessmentResultOut(
            total_score=round(total, 2),
            max_score=max_total,
            details=details,
            pending_count=pending,
        )

    def grade_objective(self, assessment_id: int, answer: str) -> tuple[float, str]:
        """客观题批改：比对标准答案，返回 (得分, 解析)。"""
        record = self._get_or_raise(assessment_id)
        unit = self._get_unit_or_raise(int(record.knowledge_unit_id))
        max_score = float(record.max_score or _DEFAULT_MAX_SCORE)

        # 无题库时，「标准答案」退化为单元名 + 摘要的关键词集合
        keywords = _keywords(f"{unit.name or ''}{unit.summary or ''}")
        coverage = _coverage(answer or "", keywords)
        score = round(max_score * min(1.0, coverage / 0.6), 2) if keywords else 0.0
        comment = f"关键词命中率 {coverage:.0%}；参考要点：{'、'.join(list(keywords)[:6]) or '无'}"

        try:
            self._assessment_repo.update_grade(assessment_id, score, comment)
        except AppError as exc:
            raise AppError(f"回填客观题成绩失败（Failed to save objective score）: {exc}") from exc
        return score, comment

    def grade_subjective(self, assessment_id: int) -> None:
        """主观题批改（异步）：按评分要点给分并写 comment。"""
        # 异步场景没有 request session：这里用同一个仓库（同一 session）执行，
        # 由调用方（后台任务）负责 commit；抛错交给上层记录，不影响主流程。
        record = self._get_or_raise(assessment_id)
        unit = self._get_unit_or_raise(int(record.knowledge_unit_id))
        max_score = float(record.max_score or _DEFAULT_MAX_SCORE)
        answer = (record.answer or "").strip()

        if not answer:
            self._assessment_repo.update_grade(assessment_id, 0.0, "未作答")
            return

        keywords = _keywords(f"{unit.name or ''}{unit.summary or ''}")
        coverage = _coverage(answer, keywords)
        # 要点覆盖 + 篇幅修正：写得越长不代表越好，但极短答案要压分
        length_factor = min(1.0, len(answer) / 80)
        raw = coverage * 0.75 + coverage * length_factor * 0.25
        score = 0.0 if coverage < self._min_coverage else round(max_score * min(1.0, raw / 0.6), 2)

        missing = [word for word in list(keywords)[:8] if word not in answer]
        comment = f"要点覆盖率 {coverage:.0%}"
        if missing:
            comment += f"；建议补充：{'、'.join(missing[:4])}"
        try:
            self._assessment_repo.update_grade(assessment_id, score, comment)
        except AppError as exc:
            raise AppError(f"回填主观题成绩失败（Failed to save subjective score）: {exc}") from exc

        # 主观题批改完才更新掌握度：避免「交了但没批」就把掌握度改高
        self.update_mastery(int(record.user_id), int(record.knowledge_unit_id), score >= max_score * self._pass_ratio)

    def update_mastery(self, user_id: int, unit_id: int, correct: bool, weight: float = 1.0) -> float:
        """指数滑动平均更新掌握度：new = 0.7*old + 0.3*本次，返回新值。"""
        current = self._mastery_repo.get(user_id, unit_id)
        old_value = float(getattr(current, "value", 0.0) or 0.0)
        attempts = int(getattr(current, "attempts", 0) or 0) + 1
        correct_count = int(getattr(current, "correct", 0) or 0) + (1 if correct else 0)

        # weight 用来放大某次更新的影响（如错题重做），但始终夹在 [0,1] 保证收敛
        alpha = max(0.0, min(1.0, _ALPHA * float(weight or 1.0)))
        observed = 1.0 if correct else 0.0
        new_value = round((1 - alpha) * old_value + alpha * observed, 3)

        try:
            self._mastery_repo.upsert(user_id, unit_id, new_value, attempts, correct_count)
        except AppError as exc:
            raise AppError(f"更新掌握度失败（Failed to update mastery）: {exc}") from exc
        return new_value

    def list_my_answers(self, user_id: int, page: int = 1, size: int = 10) -> tuple[list[AnswerRecordOut], int]:
        """学生：分页取自己的作答记录（含待批改/已批改状态与批语）。"""
        # 分页参数在这里再夹一次范围，防止前端传 0 或超大 size 把库拖慢
        page_no = max(1, int(page or 1))
        page_size = max(1, min(int(size or 10), 100))
        try:
            records, total = self._assessment_repo.list_by_user(user_id, page_no, page_size)
        except AppError as exc:
            raise AppError(f"读取我的答卷失败（Failed to list my answers）: {exc}") from exc
        return [self._to_answer_record(item) for item in records], int(total)

    def list_pending_answers(self, limit: int = 50) -> list[AnswerRecordOut]:
        """教师：取待批改的答卷列表（按提交先后排序，先交先批）。"""
        try:
            records = self._assessment_repo.list_pending(max(1, min(int(limit or 50), 200)))
        except AppError as exc:
            raise AppError(f"读取待批改答卷失败（Failed to list pending answers）: {exc}") from exc
        return [self._to_answer_record(item) for item in records]

    def grade_answer(self, assessment_id: int, payload: GradeRequest, operator_id: int) -> AnswerRecordOut:
        """教师：给单条答卷打分并写入批语，同时联动更新该学生的掌握度。"""
        # 1) 取记录与对应知识点：记录不存在抛 NotFoundError，单元缺失抛 NotFoundError
        record = self._get_or_raise(int(assessment_id))
        unit = self._get_unit_or_raise(int(record.knowledge_unit_id))
        max_score = float(record.max_score or _DEFAULT_MAX_SCORE)
        score = float(payload.score or 0.0)

        # 2) 分数必须落在 [0, 满分]，否则会污染掌握度统计
        if score < 0 or score > max_score:
            raise AppError(f"分数超出范围（Score out of range）: {score}，应在 0~{max_score} 之间")

        # 3) 批语为空时留一条可追溯的默认意见（写明是谁批的）
        comment = (payload.comment or "").strip() or f"教师批改（operator_id={operator_id}，知识点：{getattr(unit, 'name', '')}）"
        try:
            self._assessment_repo.update_grade(int(assessment_id), score, comment)
        except AppError as exc:
            raise AppError(f"写入批改结果失败（Failed to save grade）: {exc}") from exc

        # 4) 批改完成后才更新掌握度：与自动批改口径保持一致（≥满分 60% 记为正确）
        self.update_mastery(
            int(record.user_id),
            int(record.knowledge_unit_id),
            score >= max_score * self._pass_ratio,
        )

        # 5) 同一个 session 里 entity 已随 update_grade 改过，这里补一次本地同步，保证返回的是新分数
        record.score = score
        record.comment = comment
        record.status = AssessmentStatus.GRADED.value
        return self._to_answer_record(record)

    def auto_grade_pending(self, limit: int = 50) -> AutoGradeResultOut:
        """教师：对队列里的待批答卷做一次自动批改（关键词覆盖率判分）。"""
        # 取一批待批改记录：单条失败只记日志，不影响同批其它答卷，避免一条坏数据卡住整个队列
        records = self.list_pending_answers(limit)
        graded = 0
        failed = 0
        for item in records:
            try:
                self.grade_subjective(int(item.id))
                graded += 1
            except Exception as exc:  # 这里必须兜住所有异常：批改任务是批量的
                failed += 1
                logger.warning("自动批改失败 id=%s: %s", getattr(item, "id", None), exc)
        logger.info("自动批改完成 graded=%s failed=%s", graded, failed)
        return AutoGradeResultOut(graded=graded, failed=failed)

    def _mastery_to_out(self, records: list) -> list[MasteryOut]:
        """把掌握度 ORM 记录转成看板 DTO（内部复用，不对外）。

        看板的三处来源（我的掌握度 / 课程弱项 / 全库弱项）都用同一套字段，
        抽出来避免三段重复代码各自漂移。
        """
        if not records:
            return []
        unit_map = self._unit_map([int(item.knowledge_unit_id) for item in records])
        return [
            MasteryOut(
                knowledge_unit_id=int(item.knowledge_unit_id),
                unit_name=str(getattr(unit_map.get(int(item.knowledge_unit_id)), "name", "") or ""),
                value=float(item.value or 0.0),
                attempts=int(item.attempts or 0),
                correct=int(item.correct or 0),
            )
            for item in records
        ]

    def _to_answer_record(self, record: Assessment) -> AnswerRecordOut:
        """把 ORM 作答记录转成前端展示用的 DTO（内部复用，不对外）。"""
        unit_id = int(record.knowledge_unit_id)
        # 单元可能已被归档/删除，取不到名字时退回占位文案，不能让列表整体 500
        unit = self._unit_map([unit_id]).get(unit_id)
        created_at = getattr(record, "created_at", None)
        created_text = None
        if created_at is not None and hasattr(created_at, "isoformat"):
            created_text = created_at.isoformat(sep=" ", timespec="seconds")
        # status 在 ORM 里是枚举列：直接 str() 会得到 "AssessmentStatus.PENDING"，
        # 前端要的是中文值，所以优先取枚举的 .value
        raw_status = getattr(record, "status", "")
        status_text = str(getattr(raw_status, "value", raw_status) or "")
        return AnswerRecordOut(
            id=int(record.id),
            knowledge_unit_id=unit_id,
            unit_name=str(getattr(unit, "name", f"知识点 #{unit_id}")),
            question=str(record.question or ""),
            answer=str(record.answer or ""),
            score=float(record.score or 0.0),
            max_score=float(record.max_score or _DEFAULT_MAX_SCORE),
            status=status_text,
            comment=str(record.comment or ""),
            created_at=created_text,
        )

    def list_wrong_questions(self, user_id: int, limit: int = 50) -> list[AssessmentResultOut]:
        """错题本：按遗忘曲线排期，考前 7 天生成清单。"""
        try:
            records = self._assessment_repo.list_wrong(user_id, limit)
        except AppError as exc:
            raise AppError(f"读取错题失败（Failed to load wrong questions）: {exc}") from exc

        results: list[AssessmentResultOut] = []
        for record in records:
            score = float(record.score or 0.0)
            max_score = float(record.max_score or _DEFAULT_MAX_SCORE)
            results.append(
                AssessmentResultOut(
                    total_score=round(score, 2),
                    max_score=max_score,
                    details=[
                        AssessmentDetailOut(
                            question_id=int(record.knowledge_unit_id),
                            knowledge_unit_id=int(record.knowledge_unit_id),
                            score=round(score, 2),
                            max_score=max_score,
                            correct=score >= max_score * self._pass_ratio,
                            comment=str(record.comment or ""),
                        )
                    ],
                    pending_count=1 if str(record.status) == AssessmentStatus.PENDING.value else 0,
                )
            )
        # 遗忘曲线：越早做错的越靠前复习（记录已按时间倒序，这里反转成"久远的优先"）
        results.reverse()
        return results

    def dashboard(self, course_id: str | None, user_id: int | None = None) -> DashboardOut:
        """学情看板：薄弱知识点 + 高频未命中问题（聚合结果可缓存 1 小时）。"""
        weak: list[MasteryOut] = []
        try:
            if user_id is not None:
                weak = self.list_mastery(user_id)[:10]
            elif course_id:
                # 班级维度：直接取该课程下掌握度最低的记录
                records = self._mastery_repo.list_weak_by_course(course_id, limit=10)
                weak = self._mastery_to_out(records)
            else:
                # 教师没传 course_id（单课程原型的常见情况）：退回全库最低，
                # 否则教师页永远空白，看起来像“功能坏了”
                records = self._mastery_repo.list_weak_all(limit=10)
                weak = self._mastery_to_out(records)
        except AppError as exc:
            # 看板是辅助功能：查不到就给空列表 + 日志，不让页面 500
            logger.warning("学情看板聚合失败: %s", exc)

        # TODO(原型): 高频未命中问题需要 message_repo 的未命中统计，
        # 但 AssessmentService 只注入了学情仓库，此处先留空（接口契约已固定，不额外加依赖）
        return DashboardOut(class_id=course_id, weak_units=weak, top_unanswered_questions=[])

    def list_mastery(self, user_id: int) -> list[MasteryOut]:
        """取用户掌握度列表（图谱节点着色也用它）。"""
        try:
            records = self._mastery_repo.list_by_user(user_id, limit=200)
        except AppError as exc:
            raise AppError(f"读取掌握度失败（Failed to load mastery）: {exc}") from exc

        unit_map = self._unit_map([int(item.knowledge_unit_id) for item in records])
        return [
            MasteryOut(
                knowledge_unit_id=int(item.knowledge_unit_id),
                unit_name=str(getattr(unit_map.get(int(item.knowledge_unit_id)), "name", "") or ""),
                value=float(item.value or 0.0),
                attempts=int(item.attempts or 0),
                correct=int(item.correct or 0),
            )
            for item in records
        ]

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------
    def _get_or_raise(self, assessment_id: int) -> Assessment:
        """取测评记录，不存在抛 NotFoundError。"""
        try:
            record = self._assessment_repo.get(assessment_id)
        except AppError as exc:
            raise AppError(f"读取测评记录失败（Failed to load assessment record）: {exc}") from exc
        if record is None:
            raise NotFoundError(f"测评记录不存在（Assessment record not found）: {assessment_id}")
        return record

    def _get_unit_or_raise(self, unit_id: int):
        """取知识单元，不存在抛 NotFoundError。"""
        try:
            unit = self._unit_repo.get(unit_id)
        except AppError as exc:
            raise AppError(f"读取知识点失败（Failed to load knowledge unit）: {exc}") from exc
        if unit is None:
            raise NotFoundError(f"知识点不存在（Knowledge unit not found）: {unit_id}")
        return unit

    def _unit_map(self, unit_ids: list[int]) -> dict[int, object]:
        """批量取单元，返回 id → 单元。"""
        unique = sorted({int(item) for item in unit_ids if item})
        if not unique:
            return {}
        try:
            return {int(unit.id): unit for unit in self._unit_repo.get_many(unique)}
        except AppError as exc:
            logger.warning("批量读取知识点失败: %s", exc)
            return {}


def _unit_state(unit: object) -> str:
    """取单元状态字符串（ORM 用 Enum(DocType) 风格存储，可能是枚举也可能是 str）。"""
    value = getattr(unit, "state", "")
    return str(getattr(value, "value", value) or "")


def _make_question(unit: object, qtype: QuestionType) -> str:
    """按题型模板生成题干（原型无题库，故用统一模板）。"""
    name = str(getattr(unit, "name", "") or "该知识点")
    chapter = str(getattr(unit, "chapter", "") or "")
    prefix = f"【{chapter}】" if chapter else ""
    if qtype == QuestionType.CASE:
        return f"{prefix}结合软件工程实践，给出一个体现「{name}」的案例，并说明它在项目中的落地方式。"
    if qtype == QuestionType.UML:
        return f"{prefix}用 UML 图（类图/用例图/时序图任选）表达「{name}」涉及的结构或交互，并说明图例含义。"
    if qtype == QuestionType.CHOICE:
        return f"{prefix}关于「{name}」，下列说法正确的是？（按选项字母作答：A/B/C/D）"
    return f"{prefix}请说明「{name}」的含义、适用场景，并举一个课件中的例子。"


def _keywords(text: str, limit: int = 12) -> set[str]:
    """从文本里抽关键词：中文 2-3 字滑窗 + 英文/数字词，按出现频次取前 limit。"""
    source = text or ""
    counter: Counter[str] = Counter()

    for token in _WORD.findall(source):
        lowered = token.lower()
        if len(lowered) >= 2 and lowered not in _STOP:
            counter[lowered] += 2  # 英文/数字术语区分度高，加权

    for segment in _CJK.findall(source):
        # 中文不依赖分词：2 字与 3 字滑窗都收，覆盖「黑盒测试」「等价类」这类术语
        for size in (2, 3):
            for start in range(0, max(0, len(segment) - size + 1)):
                piece = segment[start : start + size]
                if piece and piece not in _STOP:
                    counter[piece] += 1

    return {word for word, _ in counter.most_common(limit)}


def _coverage(answer: str, keywords: set[str]) -> float:
    """答案对要点关键词的覆盖率（0~1）。"""
    if not keywords:
        return 0.0
    text = (answer or "").lower()
    hit = sum(1 for word in keywords if word in text)
    return hit / len(keywords)
