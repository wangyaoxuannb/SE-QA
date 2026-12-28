# ── 文件说明 ────────────────────────────────────────────────
# 所在层：应用层（controller 路由）：只做参数校验、调 service、包装返回值
# 干什么：问答入口与会话管理。
# ────────────────────────────────────────────────────────────
"""【应用层】问答入口与会话管理。

POST /api/v1/chat 是本系统的主入口，支持 SSE 流式；
事件顺序：token* → citation* → done（异常时 error）。

流式接口的事务边界要特别处理：SSE 生成器在响应开始之后才逐步执行，
如果用普通请求级依赖（请求结束就 close session），消息落库会失败。
因此这里为流式请求单独持有 session，等生成器迭代完再 commit + close。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse

from app.api.deps import current_user, unit_of_work
from app.core.exceptions import NotFoundError, PermissionDeniedError
from app.core.logging import get_logger
from app.models.schemas.chat import (
    AskRequest,
    AskResult,
    FeedbackRequest,
    MessageOut,
    SessionCreateRequest,
    SessionOut,
)
from app.models.schemas.common import ApiResponse, Page, PageMeta

router = APIRouter(tags=["问答（Q&A）"])
logger = get_logger("api.chat")

# SSE 响应头：关掉 Nginx/代理缓冲，否则流式会攒成一坨一次性返回
_SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}


@router.post("/chat", response_model=None, summary="提问（支持流式）（Ask Question, SSE Streaming Supported）")
async def ask(payload: AskRequest) -> AskResult | StreamingResponse:
    """主问答入口：stream=true 返回 text/event-stream，否则返回完整结果。"""
    user = current_user()

    if not payload.stream:
        with unit_of_work() as (container, session):
            service = container.chat_service(session)
            return await service.ask(int(user.id), payload)

    # ---- 流式：session 必须活到生成器结束 ----
    from app.core.container import get_container_singleton

    container = get_container_singleton()
    session = container.session_factory()
    service = container.chat_service(session)
    agen = service.ask_stream(int(user.id), payload)
    return StreamingResponse(
        _stream_with_scope(session, agen),
        media_type="text/event-stream",
        headers=_SSE_HEADERS,
    )


@router.post("/sessions", response_model=ApiResponse[SessionOut], summary="新建会话（Create Session）")
def create_session(payload: SessionCreateRequest) -> ApiResponse[SessionOut]:
    """新建会话，返回会话 id。"""
    user = current_user()
    with unit_of_work() as (container, session):
        service = container.chat_service(session)
        return ApiResponse(data=service.create_session(int(user.id), payload.title, payload.course_id))


@router.get("/sessions", response_model=ApiResponse[list[SessionOut]], summary="我的会话列表（My Sessions）")
def list_sessions(
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=50),
) -> ApiResponse[list[SessionOut]]:
    """按最近活跃时间倒序返回。"""
    user = current_user()
    with unit_of_work() as (container, session):
        service = container.chat_service(session)
        items, total = service.list_sessions(int(user.id), page, size)
        # response_model 固定为 list[SessionOut]（骨架约定），总数按契约不放进响应体；
        # 前端翻页用「返回条数 < size 即到底」判断，避免为加 meta 而改契约
        logger.debug("会话列表 user=%s page=%s size=%s total=%s", user.id, page, size, total)
        return ApiResponse(data=items)


@router.get("/sessions/{session_id}/messages", response_model=ApiResponse[list[MessageOut]], summary="历史消息（Message History）")
def list_messages(
    session_id: int,
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=50),
) -> ApiResponse[list[MessageOut]]:
    """取会话内消息，校验归属。"""
    user = current_user()
    with unit_of_work() as (container, session):
        service = container.chat_service(session)
        return ApiResponse(data=service.get_history(int(user.id), session_id, page, size))


@router.delete("/sessions/{session_id}", response_model=ApiResponse[dict], summary="删除会话（Delete Session）")
def delete_session(session_id: int) -> ApiResponse[dict]:
    """软删除会话。"""
    user = current_user()
    with unit_of_work() as (container, session):
        repo = container.session_repo(session)
        chat_session = repo.get(session_id)
        # 归属校验放在接口层：越权访问必须给 403，而不是静默成功
        if chat_session is None or getattr(chat_session, "is_deleted", False):
            raise NotFoundError("会话不存在或已删除（Session not found or deleted）")
        if int(chat_session.user_id) != int(user.id):
            raise PermissionDeniedError("无权删除他人会话（No permission to delete others' sessions）")
        repo.soft_delete(session_id)
        return ApiResponse(data={"deleted": session_id})


@router.post("/messages/{message_id}/feedback", response_model=ApiResponse[dict], summary="答案反馈（Answer Feedback）")
def feedback(message_id: int, payload: FeedbackRequest) -> ApiResponse[dict]:
    """写入 👍/👎，供后续效果分析。"""
    user = current_user()
    with unit_of_work() as (container, session):
        service = container.chat_service(session)
        service.submit_feedback(int(user.id), message_id, int(payload.value))
        return ApiResponse(data={"message_id": message_id, "feedback": int(payload.value)})


@router.post("/messages/{message_id}/stop", response_model=ApiResponse[dict], summary="中止生成（Stop Generation）")
def stop_generation(message_id: int) -> ApiResponse[dict]:
    """中止流式生成：保留已输出内容，状态置「已中止」。"""
    user = current_user()
    with unit_of_work() as (container, session):
        service = container.chat_service(session)
        service.stop_generation(int(user.id), message_id)
        return ApiResponse(data={"message_id": message_id, "status": "已中止（Stopped）"})


async def _stream_with_scope(session: Any, agen: AsyncIterator[str]) -> AsyncIterator[str]:
    """包一层会话作用域：流式结束（或客户端断开）后统一收口。

    客户端断开时 FastAPI 会关闭生成器，这里 finally 仍会执行，
    保证「已生成的部分答案」落库、连接归还。
    """
    try:
        async for frame in agen:
            yield frame
        session.commit()
    except Exception as exc:
        session.rollback()
        # 生成器内部已尽量把异常转成 event: error，走到这里说明是框架级异常
        logger.error("SSE 流式异常终止: %s", exc)
        yield f"event: error\ndata: {exc}\n\n"
    finally:
        session.close()
