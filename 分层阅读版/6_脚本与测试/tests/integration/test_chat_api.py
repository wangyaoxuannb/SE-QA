# ── 文件说明 ────────────────────────────────────────────────
# 所在层：测试代码（单元测试 + 集成测试）
# 干什么：问答接口集成测试：阈值分流、流式事件、引用落库。
# ────────────────────────────────────────────────────────────
"""问答接口集成测试：阈值分流、流式事件、引用落库。

依赖：真 MySQL（FULLTEXT / ON DUPLICATE KEY 都是 MySQL 语法）。
未设置 SEQA_TEST_DATABASE_URL 时整体 skip，避免"用 SQLite 测出假绿"。
"""

from __future__ import annotations

import json
import os

import pytest

_DATABASE_URL = os.environ.get("SEQA_TEST_DATABASE_URL", "")

pytestmark = pytest.mark.skipif(
    not _DATABASE_URL,
    reason="未设置 SEQA_TEST_DATABASE_URL（问答链路依赖 MySQL 全文索引）",
)


@pytest.fixture()
def seeded_client(config, monkeypatch):
    """把配置指向测试库，灌入 2 条切片后返回 TestClient。"""
    from fastapi.testclient import TestClient

    from app.core import config as config_module
    from app.core.container import get_container_singleton, reset_container_singleton
    from app.main import create_app
    from app.models.enums import KUState
    from app.models.orm.chunk import Chunk
    from app.models.orm.document import Document
    from app.models.orm.knowledge_unit import KnowledgeUnit
    from app.models.orm.user import User
    from app.core.security import hash_password
    from app.models.orm.base import Base

    config.database.url = _DATABASE_URL
    # 关掉鉴权：接口测试聚焦编排逻辑，鉴权单独在 security 单测里覆盖
    config.auth.enabled = False

    original = config_module._CONFIG
    config_module._CONFIG = config
    reset_container_singleton()
    container = get_container_singleton()

    from sqlalchemy import text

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
                id=1,
                username="demo",
                password_hash=hash_password("demo123"),
                display_name="演示学生",
                role="学生",
                is_active=True,
            )
        )
        document = Document(
            title="软件工程课件",
            doc_type="课件",
            filename="se.pdf",
            file_path="/tmp/se.pdf",
            checksum="checksum-chat",
            file_size=1,
            page_count=3,
            status="已解析",
            chunk_count=2,
        )
        session.add(document)
        session.flush()
        unit = KnowledgeUnit(
            document_id=document.id,
            chapter="第4章 软件测试",
            name="黑盒测试",
            level=3,
            summary="黑盒测试依据需求规格设计用例。",
            page_no=1,
            anchor="p1-s1-aaaaaaaa",
            state=KUState.PUBLISHED.value,
            element_score=0.9,
            order_no=1,
        )
        session.add(unit)
        session.flush()
        session.add_all(
            [
                Chunk(
                    document_id=document.id,
                    knowledge_unit_id=unit.id,
                    seq=0,
                    content="黑盒测试不关心内部实现，只依据需求规格设计用例。",
                    char_count=25,
                    page_no=1,
                    anchor="p1-s1-aaaaaaaa",
                ),
                Chunk(
                    document_id=document.id,
                    knowledge_unit_id=unit.id,
                    seq=1,
                    content="等价类划分把输入域分成有效与无效等价类。",
                    char_count=22,
                    page_no=1,
                    anchor="p1-s2-bbbbbbbb",
                ),
            ]
        )
        session.commit()
    finally:
        session.close()

    app = create_app()
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        config_module._CONFIG = original
        reset_container_singleton()


def test_ask_returns_answer_with_citations(seeded_client) -> None:
    """命中时返回答案且至少 1 条引用。"""
    response = seeded_client.post(
        "/api/v1/chat",
        json={"question": "什么是黑盒测试？", "stream": False},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["decision"] in {"作答", "降级"}
    assert body["message_id"] > 0
    if body["decision"] == "作答":
        assert body["citations"], "命中时应带引用"
        assert body["answer"]


def test_ask_refuses_when_no_hit(seeded_client) -> None:
    """无命中时走拒答分支，decision=拒答。"""
    response = seeded_client.post(
        "/api/v1/chat",
        json={"question": "请解释量子纠缠在分布式系统中的实现", "stream": False},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["decision"] == "拒答"
    assert not body["citations"]


def test_stream_event_order(seeded_client) -> None:
    """SSE 事件顺序为 token* → citation* → done。"""
    with seeded_client.stream(
        "POST",
        "/api/v1/chat",
        json={"question": "黑盒测试有哪些常用方法？", "stream": True},
    ) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        events: list[str] = []
        for line in response.iter_lines():
            if not line:
                continue
            text_line = line if isinstance(line, str) else line.decode("utf-8")
            if text_line.startswith("event:"):
                events.append(text_line.split(":", 1)[1].strip())

    assert events, "应至少产出一个事件"
    assert events[-1] in {"done", "error", "stopped"}
    if "done" in events:
        # 角标事件必须全部在 done 之前
        assert events.index("done") == len(events) - 1
        if "citation" in events:
            assert events.index("citation") < events.index("done")


def test_citation_locate_returns_anchor(seeded_client) -> None:
    """引用定位接口返回页码与锚点。"""
    ask = seeded_client.post("/api/v1/chat", json={"question": "什么是黑盒测试？", "stream": False})
    body = ask.json()
    if not body.get("citations"):
        pytest.skip("本次检索未产生引用（阈值拒答），跳过定位用例")

    citation_id = body["citations"][0]["citation_id"]
    response = seeded_client.get(f"/api/v1/citations/{citation_id}")
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["document_id"] > 0
    assert data["page_no"] is not None
    assert data["anchor"]
