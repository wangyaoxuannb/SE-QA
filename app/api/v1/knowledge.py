# ── 文件说明 ────────────────────────────────────────────────
# 所在层：应用层（controller 路由）：只做参数校验、调 service、包装返回值
# 干什么：知识单元浏览、审核、发布与回滚。
# ────────────────────────────────────────────────────────────
"""【应用层】知识单元浏览、审核、发布与回滚。

状态迁移只允许通过本模块的接口进行，禁止在别处直接改 state 字段。

映射关系（与 KUState 五态严格对应）：
- /units/review approve=true  → 待审核 → 已发布（内部还会触发索引重建）
- /units/review approve=false → 待审核 → 候选（理由必填）
- /units/state target=已失效  → deprecate_units（理由必填）
- /units/state target=归档    → archive_units
- /units/publish              → 整批发布 + 索引别名切换
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from app.api.deps import current_user, ensure_roles, unit_of_work
from app.core.exceptions import AppError, NotFoundError, StateTransitionError
from app.core.logging import get_logger
from app.models.enums import KUState, UserRole
from app.models.schemas.common import ApiResponse, Page, PageMeta
from app.models.schemas.knowledge import (
    KnowledgeUnitOut,
    KnowledgeUnitTreeNode,
    KnowledgeUnitUpdate,
    PublishRequest,
    PublishResult,
    UnitReviewRequest,
    UnitStateChangeRequest,
)

router = APIRouter(prefix="/knowledge", tags=["知识库-知识单元（Knowledge Base - Knowledge Units）"])
logger = get_logger("api.knowledge")

# 审核类接口的最小角色集：助教可初审，教师/管理员可终审
_REVIEW_ROLES = [UserRole.TEACHER, UserRole.ASSISTANT, UserRole.ADMIN]


@router.get("/units", response_model=ApiResponse[Page[KnowledgeUnitOut]], summary="知识单元列表（Knowledge Unit List）")
def list_units(
    document_id: int | None = None,
    state: str | None = Query(default=None, description="按 KUState 过滤（Filter by KUState）"),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
) -> ApiResponse[Page[KnowledgeUnitOut]]:
    """按文档或状态分页列出知识单元。"""
    current_user()
    if state is not None and state not in {item.value for item in KUState}:
        raise AppError(f"非法的状态值（Invalid state value）: {state}")

    with unit_of_work() as (container, session):
        repo = container.knowledge_unit_repo(session)
        if document_id is not None:
            # 单文档场景单元数量有限（几十条），取全量后在内存分页，
            # 省掉一个「文档 + 状态 + 分页」三条件组合的仓库方法
            all_units = repo.list_by_document(document_id)
            if state is not None:
                all_units = [unit for unit in all_units if _state_of(unit) == state]
            total = len(all_units)
            start = (page - 1) * size
            items = all_units[start : start + size]
        elif state is not None:
            items, total = repo.list_by_state(state, page, size)
        else:
            items, total = repo.list_page(page, size)

        return ApiResponse(
            data=Page[KnowledgeUnitOut](
                items=[_to_unit_out(unit) for unit in items],
                meta=PageMeta(
                    page=page,
                    size=size,
                    total=int(total),
                    pages=(int(total) + size - 1) // size if total else 0,
                ),
            )
        )


@router.get("/units/tree", response_model=ApiResponse[list[KnowledgeUnitTreeNode]], summary="章节树（Chapter Tree）")
def unit_tree(document_id: int) -> ApiResponse[list[KnowledgeUnitTreeNode]]:
    """返回某文档的章节树（知识地图懒加载用）。"""
    current_user()
    with unit_of_work() as (container, session):
        units = container.knowledge_unit_repo(session).list_by_document(document_id)
        return ApiResponse(data=_build_tree(units))


@router.patch("/units/{unit_id}", response_model=ApiResponse[KnowledgeUnitOut], summary="人工修正单元（Manual Unit Correction）")
def update_unit(unit_id: int, payload: KnowledgeUnitUpdate) -> ApiResponse[KnowledgeUnitOut]:
    """修正标题、摘要、章节归属。"""
    ensure_roles(current_user(), _REVIEW_ROLES)
    with unit_of_work() as (container, session):
        repo = container.knowledge_unit_repo(session)
        unit = repo.get(unit_id)
        if unit is None:
            raise NotFoundError(f"知识单元不存在（Knowledge unit not found）: {unit_id}")

        fields: dict[str, Any] = {}
        for name in ("name", "summary", "chapter", "section"):
            value = getattr(payload, name)
            if value is not None:
                fields[name] = value
        if fields:
            repo.update_basic(unit_id, **fields)

        refreshed = repo.get(unit_id)
        return ApiResponse(data=_to_unit_out(refreshed if refreshed is not None else unit))


@router.post("/units/submit", response_model=ApiResponse[dict], summary="提交审核（候选→待审核）（Submit for Review: Candidate → Pending）")
def submit_units(document_id: int = Query(description="文档 id：整批提交该文档下的候选单元（Document ID: submit all candidate units of this document）")) -> ApiResponse[dict]:
    """把某份文档下的候选单元整批推入待审核队列。

    为什么单独开一个接口：状态机里「候选 → 待审核」只能整批按文档推进
    （单条提交会把章节结构切碎），而 /units/state 是按 unit_ids 迁移的，
    语义对不上，所以这里用 document_id 作为入参。
    """
    ensure_roles(current_user(), _REVIEW_ROLES)
    with unit_of_work() as (container, session):
        service = container.knowledge_build_service(session)
        count = service.submit_for_review(int(document_id))
        return ApiResponse(
            data={"count": int(count), "target_state": KUState.PENDING_REVIEW.value}
        )


@router.post("/units/review", response_model=ApiResponse[dict], summary="审核（通过/退回）（Review: Approve / Reject）")
def review_units(payload: UnitReviewRequest) -> ApiResponse[dict]:
    """通过 → 已发布；退回 → 候选并记录理由（理由必填）。"""
    user = ensure_roles(current_user(), _REVIEW_ROLES)
    if not payload.approve and not (payload.reason or "").strip():
        # 提前拦一道：服务层也会拒，但接口层给出更明确的 400 文案
        raise StateTransitionError("退回必须填写理由（Rejection reason is required）")

    with unit_of_work() as (container, session):
        service = container.knowledge_build_service(session)
        count = service.review_units(int(user.id), payload.unit_ids, payload.approve, payload.reason)
        return ApiResponse(
            data={
                "approved": bool(payload.approve),
                "count": int(count),
                "target_state": (KUState.PUBLISHED if payload.approve else KUState.CANDIDATE).value,
            }
        )


@router.post("/units/state", response_model=ApiResponse[dict], summary="显式状态迁移（Explicit State Transition）")
def change_state(payload: UnitStateChangeRequest) -> ApiResponse[dict]:
    """教师显式迁移状态，如已发布 → 已失效。"""
    user = ensure_roles(current_user(), [UserRole.TEACHER, UserRole.ADMIN])
    target = payload.target_state

    with unit_of_work() as (container, session):
        service = container.knowledge_build_service(session)
        if target is KUState.PUBLISHED:
            # 重新发布 / 首次发布都按发布链路走，保证索引跟着更新
            result = service.publish(int(user.id), payload.unit_ids, payload.reason)
            return ApiResponse(data={"count": int(result.published_count), "target_state": target.value})
        if target is KUState.DEPRECATED:
            if not (payload.reason or "").strip():
                raise StateTransitionError("下线（已失效）必须填写理由（Reason is required when deprecating）")
            count = service.deprecate_units(int(user.id), payload.unit_ids, payload.reason or "")
            return ApiResponse(data={"count": int(count), "target_state": target.value})
        if target is KUState.ARCHIVED:
            count = service.archive_units(payload.unit_ids)
            return ApiResponse(data={"count": int(count), "target_state": target.value})
        if target is KUState.CANDIDATE:
            if not (payload.reason or "").strip():
                raise StateTransitionError("退回候选必须填写理由（Reason is required when returning to candidate）")
            count = service.review_units(int(user.id), payload.unit_ids, False, payload.reason)
            return ApiResponse(data={"count": int(count), "target_state": target.value})
        raise StateTransitionError(f"不支持直接迁移到 {target.value}，请调用 /units/submit 提交审核（Cannot transition directly to {target.value}; call /units/submit first）")


@router.post("/units/publish", response_model=ApiResponse[PublishResult], summary="发布并切换索引（Publish and Switch Index）")
def publish_units(payload: PublishRequest) -> ApiResponse[PublishResult]:
    """整批发布：校验要素与锚点 → 提交事务 → 构建索引 → 切换别名。"""
    user = ensure_roles(current_user(), [UserRole.TEACHER, UserRole.ADMIN])
    with unit_of_work() as (container, session):
        service = container.knowledge_build_service(session)
        return ApiResponse(data=service.publish(int(user.id), payload.unit_ids, payload.version_note))


@router.post("/units/rollback", response_model=ApiResponse[PublishResult], summary="版本回滚（Version Rollback）")
def rollback(version: str = Query(description="目标索引版本号，如 ku_v20261201（Target index version, e.g. ku_v20261201）")) -> ApiResponse[PublishResult]:
    """把索引别名指回上一版本。"""
    user = ensure_roles(current_user(), [UserRole.TEACHER, UserRole.ADMIN])
    with unit_of_work() as (container, session):
        service = container.knowledge_build_service(session)
        return ApiResponse(data=service.rollback(int(user.id), version))


def _build_tree(units: list[Any]) -> list[KnowledgeUnitTreeNode]:
    """把扁平单元列表按 parent_id 组装成树；孤儿节点提升为根。"""
    nodes: dict[int, KnowledgeUnitTreeNode] = {}
    for unit in units:
        nodes[int(unit.id)] = KnowledgeUnitTreeNode(**_to_unit_out(unit).model_dump(), children=[])

    roots: list[KnowledgeUnitTreeNode] = []
    for unit in units:
        node = nodes[int(unit.id)]
        parent_id = getattr(unit, "parent_id", None)
        parent = nodes.get(int(parent_id)) if parent_id else None
        if parent is not None and int(parent.id) != int(node.id):
            parent.children.append(node)
        else:
            roots.append(node)

    # 同级按 order_no → page_no 排序，前端展开顺序才和课件一致
    def _sort(items: list[KnowledgeUnitTreeNode]) -> None:
        """按 order_no 递归排序章节树节点。"""
        items.sort(key=lambda node: (int(getattr(node, "page_no", 0) or 0), int(node.id)))
        for item in items:
            if item.children:
                _sort(item.children)

    _sort(roots)
    return roots


def _state_of(unit: Any) -> str:
    """取单元状态字符串（ORM 可能存枚举实例）。"""
    value = getattr(unit, "state", "")
    return str(getattr(value, "value", value) or "")


def _to_unit_out(unit: Any) -> KnowledgeUnitOut:
    """ORM KnowledgeUnit → KnowledgeUnitOut。"""
    state_value = _state_of(unit)
    try:
        state = KUState(state_value)
    except ValueError:
        # 脏数据兜底：按候选处理，至少不会让接口 500
        state = KUState.CANDIDATE
    return KnowledgeUnitOut(
        id=int(unit.id),
        document_id=int(unit.document_id),
        parent_id=unit.parent_id,
        chapter=unit.chapter,
        section=unit.section,
        name=str(unit.name or ""),
        level=int(unit.level or 4),
        summary=unit.summary,
        page_no=int(unit.page_no or 0),
        anchor=unit.anchor,
        state=state,
        element_score=float(unit.element_score or 0.0),
        created_at=unit.created_at,
    )
