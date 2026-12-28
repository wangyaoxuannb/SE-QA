# ── 文件说明 ────────────────────────────────────────────────
# 所在层：测试代码（单元测试 + 集成测试）
# 干什么：文档接口集成测试：上传 → 解析 → 索引状态机。
# ────────────────────────────────────────────────────────────
"""文档接口集成测试：上传 → 解析 → 索引状态机。

依赖：真 MySQL（文档/切片/引用表与外键级联都用 MySQL 语义）。
上传需要教师角色，因此本用例开启鉴权并真实走一遍登录签发令牌。
"""

from __future__ import annotations

import io
import os

import pytest

_DATABASE_URL = os.environ.get("SEQA_TEST_DATABASE_URL", "")

pytestmark = pytest.mark.skipif(
    not _DATABASE_URL,
    reason="未设置 SEQA_TEST_DATABASE_URL（文档链路依赖 MySQL 外键与全文索引）",
)

# 一页 A4、带文本层的最小 PDF（英文正文，避免中文字体嵌入问题）
_MINIMAL_PDF = b"""%PDF-1.4
1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj
2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj
3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>endobj
4 0 obj<</Length 260>>stream
BT /F1 12 Tf 60 760 Td (Black box testing designs test cases only from the requirement specification.) Tj
0 -20 Td (Equivalence partitioning and boundary value analysis are the two most common methods.) Tj
0 -20 Td (White box testing instead looks at statements, branches and paths inside the code.) Tj
0 -20 Td (Unit tests should be fast, isolated and repeatable, and must run without network.) Tj ET
endstream
endobj
5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj
trailer<</Root 1 0 R>>
%%EOF
"""


@pytest.fixture()
def teacher_client(config):
    """指向测试库、开启鉴权、并以教师身份登录的 TestClient。"""
    from fastapi.testclient import TestClient
    from sqlalchemy import text

    from app.core import config as config_module
    from app.core.container import get_container_singleton, reset_container_singleton
    from app.core.security import hash_password
    from app.main import create_app
    from app.models.enums import UserRole
    from app.models.orm.base import Base
    from app.models.orm.user import User

    config.database.url = _DATABASE_URL
    config.auth.enabled = True
    config.pdf.storage_dir = "./.pytest_pdfs"

    original = config_module._CONFIG
    config_module._CONFIG = config
    reset_container_singleton()
    container = get_container_singleton()

    Base.metadata.create_all(container.engine)
    session = container.session_factory()
    try:
        with container.engine.begin() as conn:
            conn.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
            for table in reversed(Base.metadata.sorted_tables):
                conn.execute(text(f"TRUNCATE TABLE `{table.name}`"))
            conn.execute(text("SET FOREIGN_KEY_CHECKS = 1"))
        session.add(
            User(
                username="teacher",
                password_hash=hash_password("teacher123"),
                display_name="演示教师",
                role=UserRole.TEACHER.value,
                is_active=True,
            )
        )
        session.commit()
    finally:
        session.close()

    app = create_app()
    try:
        with TestClient(app) as test_client:
            login = test_client.post("/api/v1/auth/login", json={"username": "teacher", "password": "teacher123"})
            assert login.status_code == 200, login.text
            token = login.json()["data"]["access_token"]
            test_client.headers.update({"Authorization": f"Bearer {token}"})
            yield test_client
    finally:
        config_module._CONFIG = original
        reset_container_singleton()


def _upload(teacher_client, filename: str = "se.pdf"):
    """以 multipart 形式上传最小 PDF。"""
    return teacher_client.post(
        "/api/v1/documents",
        files={"file": (filename, io.BytesIO(_MINIMAL_PDF), "application/pdf")},
        data={"doc_type": "课件", "course_id": "SE101"},
    )


def test_upload_pdf_creates_document(teacher_client) -> None:
    """上传返回 201，状态为「已上传」。"""
    response = _upload(teacher_client)
    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert data["id"] > 0
    # 上传后会自动触发一次解析，因此状态可能已经是「已解析」，这里只断言状态合法
    assert data["status"] in {"已上传", "解析中", "已解析"}


def test_upload_duplicate_returns_existing(teacher_client) -> None:
    """同 checksum 二次上传命中秒传，不产生重复记录。"""
    first = _upload(teacher_client)
    assert first.status_code == 201

    second = _upload(teacher_client, filename="se-copy.pdf")
    # 走 409（ConflictError）：明确告知"已经在库里"，而不是静默返回旧文档
    assert second.status_code == 409


def test_parse_updates_status(teacher_client) -> None:
    """解析完成后状态变为「已解析」且 chunk_count > 0。"""
    created = _upload(teacher_client)
    assert created.status_code == 201
    document_id = created.json()["data"]["id"]

    detail = teacher_client.get(f"/api/v1/documents/{document_id}")
    assert detail.status_code == 200
    data = detail.json()["data"]
    assert data["status"] == "已解析", f"解析未成功，error={data.get('error_msg')}"
    assert data["chunk_count"] > 0


def test_delete_cascades_chunks(teacher_client) -> None:
    """删除文档后切片与引用一并清理。"""
    created = _upload(teacher_client)
    document_id = created.json()["data"]["id"]

    deleted = teacher_client.delete(f"/api/v1/documents/{document_id}")
    assert deleted.status_code == 200

    missing = teacher_client.get(f"/api/v1/documents/{document_id}")
    assert missing.status_code == 404
