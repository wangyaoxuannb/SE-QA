# ── 文件说明 ────────────────────────────────────────────────
# 所在层：应用层（controller 路由）：只做参数校验、调 service、包装返回值
# 干什么：引用溯源：只读定位，不触发检索与生成。
# ────────────────────────────────────────────────────────────
"""【应用层】引用溯源：只读定位，不触发检索与生成。

点击角标 → GET /api/v1/citations/{id} → 前端滚动到目标段落并高亮，
整条链路目标时延不超过 1 秒。

实现要点：全部是主键查询 + 一次文档/单元回表，无检索、无模型调用；
归属校验通过 citation → message → session → user 三段主键追踪完成。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.api.deps import current_user, unit_of_work
from app.core.exceptions import NotFoundError, PermissionDeniedError
from app.core.logging import get_logger
from app.models.enums import UserRole
from app.models.schemas.citation import CitationLocateOut, CitationOut
from app.models.schemas.common import ApiResponse

router = APIRouter(prefix="/citations", tags=["引用溯源（Citations）"])
logger = get_logger("api.citations")


@router.get("/{citation_id}", response_model=ApiResponse[CitationLocateOut], summary="原文定位信息（Citation Location）")
def locate(citation_id: int) -> ApiResponse[CitationLocateOut]:
    """返回文档、页码、锚点，供前端跳转。"""
    user = current_user()
    with unit_of_work() as (container, session):
        citation = _load_citation(container, session, citation_id)
        _assert_owner(container, session, int(citation.message_id), user)

        document = container.document_repo(session).get(int(citation.document_id))
        chapter = None
        if citation.knowledge_unit_id:
            unit = container.knowledge_unit_repo(session).get(int(citation.knowledge_unit_id))
            chapter = getattr(unit, "chapter", None) if unit is not None else None

        return ApiResponse(
            data=CitationLocateOut(
                document_id=int(citation.document_id),
                document_title=str(getattr(document, "title", "") or f"文档（Document）{citation.document_id}"),
                page_no=citation.page_no,
                anchor=citation.anchor,
                chapter=chapter,
            )
        )


@router.get("/{citation_id}/detail", response_model=ApiResponse[CitationOut], summary="引用详情（Citation Detail）")
def detail(citation_id: int) -> ApiResponse[CitationOut]:
    """返回引用全文片段与相似度得分。"""
    user = current_user()
    with unit_of_work() as (container, session):
        citation = _load_citation(container, session, citation_id)
        _assert_owner(container, session, int(citation.message_id), user)
        return ApiResponse(data=_to_citation_out(container, session, citation))


@router.get("", response_model=ApiResponse[list[CitationOut]], summary="按消息查引用（Citations by Message）")
def list_by_message(message_id: int) -> ApiResponse[list[CitationOut]]:
    """返回某条答案的全部引用，按角标序号排序。"""
    user = current_user()
    with unit_of_work() as (container, session):
        _assert_owner(container, session, message_id, user)
        citations = container.citation_repo(session).list_by_message(message_id)
        # 仓库已按 rank_no 排序；这里再兜一次，避免前端依赖仓库实现细节
        citations = sorted(citations, key=lambda item: int(item.rank_no or 0))
        return ApiResponse(data=[_to_citation_out(container, session, item) for item in citations])


def _load_citation(container: Any, session: Any, citation_id: int) -> Any:
    """按主键取引用，取不到抛 404。"""
    citation = container.citation_repo(session).get(citation_id)
    if citation is None:
        raise NotFoundError(f"引用不存在（Citation not found）: {citation_id}")
    return citation


def _assert_owner(container: Any, session: Any, message_id: int, user: Any) -> None:
    """校验引用的归属：citation → message → session → user。

    教师与管理员可查看全部（便于教研与抽查），学生只能看自己的。
    """
    role = str(getattr(user.role, "value", user.role))
    if role in {UserRole.TEACHER.value, UserRole.ASSISTANT.value, UserRole.ADMIN.value}:
        return

    message = container.message_repo(session).get(message_id)
    if message is None:
        raise NotFoundError(f"消息不存在（Message not found）: {message_id}")
    chat_session = container.session_repo(session).get(int(message.session_id))
    if chat_session is None:
        raise NotFoundError("会话不存在（Session not found）")
    if int(chat_session.user_id) != int(user.id):
        raise PermissionDeniedError("无权查看他人答案的引用（No permission to view others' citations）")


def _to_citation_out(container: Any, session: Any, citation: Any) -> CitationOut:
    """ORM Citation → CitationOut（补文档标题与单元名）。"""
    document = container.document_repo(session).get(int(citation.document_id))
    unit = None
    if citation.knowledge_unit_id:
        unit = container.knowledge_unit_repo(session).get(int(citation.knowledge_unit_id))
    return CitationOut(
        id=int(citation.id),
        rank_no=int(citation.rank_no or 0),
        message_id=int(citation.message_id),
        chunk_id=int(citation.chunk_id),
        document_id=int(citation.document_id),
        document_title=getattr(document, "title", None),
        knowledge_unit_id=citation.knowledge_unit_id,
        unit_name=getattr(unit, "name", None),
        chapter=getattr(unit, "chapter", None),
        page_no=citation.page_no,
        anchor=citation.anchor,
        quote=str(citation.quote or ""),
        score=float(citation.score or 0.0),
    )
