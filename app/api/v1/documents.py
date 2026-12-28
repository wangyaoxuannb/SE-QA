# ── 文件说明 ────────────────────────────────────────────────
# 所在层：应用层（controller 路由）：只做参数校验、调 service、包装返回值
# 干什么：课件上传与解析任务管理（教师后台）。
# ────────────────────────────────────────────────────────────
"""【应用层】课件上传与解析任务管理（教师后台）。

分层说明：本模块只做「HTTP 参数 → 服务调用 → DTO」的转译。
- 上传 / 解析 / 进度 / 删除：复用 KnowledgeBuildService，不碰数据库；
- 列表 / 详情 / 修改元信息 / 重建索引：骨架里没有对应的服务方法，
  这里通过容器取仓库与向量服务完成，仍然不写 SQL、不直连驱动。
- 由于这些路由函数签名里没有 Depends 参数（签名已锁定），
  事务边界由 deps.unit_of_work() 自管，语义与 get_db 完全相同。
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, File, Form, Query, UploadFile, status
from fastapi.responses import FileResponse

from app.api.deps import current_user, ensure_roles, unit_of_work
from app.core.exceptions import InvalidFileError, NotFoundError
from app.core.logging import get_logger
from app.models.enums import DocType, DocumentStatus, UserRole
from app.models.schemas.common import ApiResponse, Page, PageMeta
from app.models.schemas.document import DocumentOut, DocumentUpdate, ParseTaskOut

router = APIRouter(prefix="/documents", tags=["知识库-文档（Knowledge Base - Documents）"])
logger = get_logger("api.documents")


@router.post("", response_model=ApiResponse[DocumentOut], status_code=status.HTTP_201_CREATED, summary="上传课件（Upload Courseware）")
async def upload_document(
    file: UploadFile = File(..., description="PDF 文件（PDF file）"),
    title: str | None = Form(default=None),
    doc_type: DocType = Form(default=DocType.SLIDE),
    course_id: str | None = Form(default=None),
) -> ApiResponse[DocumentOut]:
    """保存文件 → 算 checksum 去重 → 建记录 → 触发解析。"""
    user = ensure_roles(current_user(), [UserRole.TEACHER, UserRole.ASSISTANT, UserRole.ADMIN])
    content = await file.read()

    with unit_of_work() as (container, session):
        service = container.knowledge_build_service(session)
        document = service.upload_document(
            uploader_id=int(user.id),
            filename=file.filename or "upload.pdf",
            content=content,
            title=title,
            doc_type=doc_type,
            course_id=course_id,
        )
        document_id = int(document.id)

        # 原型：登记任务后同步解析（≤50 页 pypdf 抽取通常 1~3 秒，答辩现场可接受）。
        # 生产改成 BackgroundTasks / 独立 worker：这里不引 celery，避免多进程依赖。
        service.enqueue_parse_task(document_id)
        try:
            # 放进线程池执行，避免阻塞事件循环导致同进程的 SSE 请求卡住
            await asyncio.to_thread(service.parse_document, document_id)
        except Exception as exc:  # 解析失败不撤销上传：记录已存在，前端可重试
            logger.warning("上传后自动解析失败 document_id=%s: %s", document_id, exc)

        refreshed = container.document_repo(session).get(document_id)
        if refreshed is None:
            raise NotFoundError(f"文档不存在（Document not found）: {document_id}")
        return ApiResponse(data=_to_document_out(refreshed))


@router.get("", response_model=ApiResponse[Page[DocumentOut]], summary="文档列表（Document List）")
def list_documents(
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    course_id: str | None = None,
    status_: str | None = Query(default=None, alias="status"),
) -> ApiResponse[Page[DocumentOut]]:
    """分页查询文档及其解析状态。"""
    # 文档列表是后台功能，但学生端「知识地图」也会用到，故登录即可读
    current_user()
    with unit_of_work() as (container, session):
        repo = container.document_repo(session)
        items, total = repo.list_page(page, size, course_id=course_id, status=status_)
        return ApiResponse(
            data=Page[DocumentOut](
                items=[_to_document_out(item) for item in items],
                meta=PageMeta(
                    page=page,
                    size=size,
                    total=int(total),
                    pages=(int(total) + size - 1) // size if total else 0,
                ),
            )
        )


@router.get("/{document_id}", response_model=ApiResponse[DocumentOut], summary="文档详情（Document Detail）")
def get_document(document_id: int) -> ApiResponse[DocumentOut]:
    """按 id 取文档。"""
    current_user()
    with unit_of_work() as (container, session):
        document = container.document_repo(session).get(document_id)
        if document is None:
            raise NotFoundError(f"文档不存在（Document not found）: {document_id}")
        return ApiResponse(data=_to_document_out(document))


@router.patch("/{document_id}", response_model=ApiResponse[DocumentOut], summary="修改文档元信息（Update Document Metadata）")
def update_document(document_id: int, payload: DocumentUpdate) -> ApiResponse[DocumentOut]:
    """修改标题、课程归属、文档类型。"""
    ensure_roles(current_user(), [UserRole.TEACHER, UserRole.ASSISTANT, UserRole.ADMIN])
    with unit_of_work() as (container, session):
        repo = container.document_repo(session)
        document = repo.get(document_id)
        if document is None:
            raise NotFoundError(f"文档不存在（Document not found）: {document_id}")

        fields: dict[str, Any] = {}
        if payload.title is not None:
            fields["title"] = payload.title[:200]
        if payload.course_id is not None:
            fields["course_id"] = payload.course_id
        if payload.doc_type is not None:
            fields["doc_type"] = payload.doc_type.value
        if fields:
            repo.update(document, **fields)
        return ApiResponse(data=_to_document_out(document))


@router.get("/{document_id}/task", response_model=ApiResponse[ParseTaskOut], summary="解析进度（Parsing Progress）")
def get_parse_task(document_id: int) -> ApiResponse[ParseTaskOut]:
    """轮询解析进度（前端大文件场景）。"""
    current_user()
    with unit_of_work() as (container, session):
        service = container.knowledge_build_service(session)
        return ApiResponse(data=service.get_parse_task(document_id))


@router.get("/{document_id}/file", summary="查看/下载原文（Open Original File）")
def open_document_file(document_id: int, download: bool = False, source: bool = False) -> FileResponse:
    """把磁盘上的原件直接返回给浏览器。

    - 默认 inline：PDF 会在浏览器内置阅读器里直接打开（可加 #page=N 跳到引用页）；
    - download=true：以附件形式下载，文件名用「文档标题 + 真实后缀」；
    - source=true：优先给 PPT/DOC 原件，没有时退回入库用的 PDF。

    说明：本接口直接返回二进制，不套 ApiResponse，所以 /docs 里看不到 JSON 结构。
    """
    current_user()  # 三种角色都允许看原文：文档列表本来就登录即可读
    with unit_of_work() as (container, session):
        service = container.knowledge_build_service(session)
        # 事务里只做路径解析与存在性校验，真正的读文件由 FileResponse 负责
        path, filename, mime = service.open_original(document_id, source=source)

    return FileResponse(
        path=str(path),
        media_type=mime,
        filename=filename,
        content_disposition_type="attachment" if download else "inline",
        headers={"Cache-Control": "private, max-age=60"},
    )


@router.post("/{document_id}/reindex", response_model=ApiResponse[ParseTaskOut], summary="重建索引（Rebuild Index）")
def reindex_document(document_id: int) -> ApiResponse[ParseTaskOut]:
    """解析失败重试或索引重建。"""
    ensure_roles(current_user(), [UserRole.TEACHER, UserRole.ASSISTANT, UserRole.ADMIN])
    with unit_of_work() as (container, session):
        service = container.knowledge_build_service(session)
        document = container.document_repo(session).get(document_id)
        if document is None:
            raise NotFoundError(f"文档不存在（Document not found）: {document_id}")

        # 重解析：删切片 + 摘向量 + 重建（服务内部幂等），随后整库重建索引
        service.parse_document(document_id)
        service.rebuild_index(None)
        return ApiResponse(data=service.get_parse_task(document_id))


@router.delete("/{document_id}", response_model=ApiResponse[dict], summary="删除文档（Delete Document）")
def delete_document(document_id: int) -> ApiResponse[dict]:
    """删除文档并级联清理切片、引用、图谱与向量。"""
    ensure_roles(current_user(), [UserRole.TEACHER, UserRole.ADMIN])
    with unit_of_work() as (container, session):
        service = container.knowledge_build_service(session)
        if container.document_repo(session).get(document_id) is None:
            raise NotFoundError(f"文档不存在（Document not found）: {document_id}")
        service.delete_document(document_id)
        return ApiResponse(data={"deleted": document_id})


def _to_document_out(document: Any) -> DocumentOut:
    """ORM Document → DocumentOut（枚举字段做一次兜底转换）。"""
    try:
        doc_type = DocType(getattr(document.doc_type, "value", document.doc_type))
    except ValueError:
        # 库里有历史脏值时不炸接口，按课件展示
        doc_type = DocType.SLIDE
    try:
        doc_status = DocumentStatus(getattr(document.status, "value", document.status))
    except ValueError:
        doc_status = DocumentStatus.UPLOADED
    return DocumentOut(
        id=int(document.id),
        title=str(document.title),
        doc_type=doc_type,
        filename=str(document.filename),
        page_count=int(document.page_count or 0),
        chunk_count=int(document.chunk_count or 0),
        course_id=document.course_id,
        status=doc_status,
        error_msg=document.error_msg,
        created_at=document.created_at,
    )
