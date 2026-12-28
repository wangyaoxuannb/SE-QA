# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（接口出入参的 pydantic 模型）
# 干什么：文档上传与管理 DTO。
# ────────────────────────────────────────────────────────────
"""【模型层-Schemas】文档上传与管理 DTO。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from app.models.enums import DocType, DocumentStatus


class DocumentUploadMeta(BaseModel):
    """上传时随文件一起提交的表单字段（multipart 的 form 部分）。"""

    title: str | None = Field(default=None, max_length=200)
    doc_type: DocType = DocType.SLIDE
    course_id: str | None = None
    semester: str = "2026-2027-1"


class DocumentOut(BaseModel):
    """文档列表/详情视图。"""

    id: int
    title: str
    doc_type: DocType
    filename: str
    page_count: int
    chunk_count: int
    course_id: str | None = None
    status: DocumentStatus
    error_msg: str | None = None
    created_at: datetime


class DocumentUpdate(BaseModel):
    """文档元信息修改。"""

    title: str | None = Field(default=None, max_length=200)
    course_id: str | None = None
    doc_type: DocType | None = None


class ParseTaskOut(BaseModel):
    """解析任务进度（前端轮询用）。"""

    document_id: int
    stage: str = Field(description="版面/表格/切片/抽取（Stage: layout / table / chunk / extraction）")
    progress: int = Field(ge=0, le=100)
    error_msg: str | None = None
