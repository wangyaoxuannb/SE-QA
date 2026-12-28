# ── 文件说明 ────────────────────────────────────────────────
# 所在层：测试代码（单元测试 + 集成测试）
# 干什么：仓库层集成测试：每个仓库至少覆盖增/查/删。
# ────────────────────────────────────────────────────────────
"""仓库层集成测试：每个仓库至少覆盖增/查/删。

为什么要连真 MySQL：
仓库里用了 MySQL 专有语法（FULLTEXT ngram、INSERT ... ON DUPLICATE KEY UPDATE、
SAVEPOINT），SQLite 跑不了，用 SQLite 测等于测了个假的分支。
因此本文件在未提供 SEQA_TEST_DATABASE_URL 时整体 skip，
本地执行方式：

    set SEQA_TEST_DATABASE_URL=mysql+pymysql://root:123456@127.0.0.1:3306/se_qa_test
    pytest tests/integration/test_repositories.py -v
"""

from __future__ import annotations

import os

import pytest

_DATABASE_URL = os.environ.get("SEQA_TEST_DATABASE_URL", "")

pytestmark = pytest.mark.skipif(
    not _DATABASE_URL,
    reason="未设置 SEQA_TEST_DATABASE_URL（需要可写的 MySQL 8.0 测试库）",
)


@pytest.fixture()
def mysql_session():
    """建表 → 给出会话 → 用例结束清表。"""
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker

    # 触发全部实体注册
    import app.models.orm.assessment  # noqa: F401
    import app.models.orm.chunk  # noqa: F401
    import app.models.orm.citation  # noqa: F401
    import app.models.orm.document  # noqa: F401
    import app.models.orm.kg_edge  # noqa: F401
    import app.models.orm.kg_node  # noqa: F401
    import app.models.orm.knowledge_unit  # noqa: F401
    import app.models.orm.mastery  # noqa: F401
    import app.models.orm.message  # noqa: F401
    import app.models.orm.session  # noqa: F401
    import app.models.orm.user  # noqa: F401
    from app.models.orm.base import Base

    engine = create_engine(_DATABASE_URL, future=True)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    session = factory()
    try:
        yield session
    finally:
        # 用例之间互不影响：清空所有表（顺序由外键决定，CASCADE 已兜底）
        session.rollback()
        session.close()
        with engine.begin() as conn:
            conn.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
            for table in reversed(Base.metadata.sorted_tables):
                conn.execute(text(f"TRUNCATE TABLE `{table.name}`"))
            conn.execute(text("SET FOREIGN_KEY_CHECKS = 1"))
        engine.dispose()


def test_document_repo_crud(mysql_session) -> None:
    """文档增删查与 checksum 去重。"""
    from app.models.enums import DocType, DocumentStatus
    from app.models.orm.document import Document
    from app.repositories.document_repo import DocumentRepository

    repo = DocumentRepository(mysql_session)
    document = repo.add(
        Document(
            title="软件工程课件",
            doc_type=DocType.SLIDE.value,
            filename="se.pdf",
            file_path="/tmp/se.pdf",
            checksum="checksum-0001",
            file_size=1024,
            page_count=10,
            status=DocumentStatus.UPLOADED.value,
        )
    )
    assert document.id > 0

    assert repo.get(document.id) is not None
    assert repo.get_by_checksum("checksum-0001") is not None
    assert repo.get_by_checksum("not-exists") is None

    repo.update_status(document.id, DocumentStatus.PARSED.value)
    assert repo.get(document.id).status == DocumentStatus.PARSED.value

    # 同 checksum 再插入必须触发唯一键冲突 → ConflictError(409)
    from app.core.exceptions import ConflictError

    with pytest.raises(ConflictError):
        repo.add(
            Document(
                title="重复文件",
                doc_type=DocType.SLIDE.value,
                filename="se2.pdf",
                file_path="/tmp/se2.pdf",
                checksum="checksum-0001",
                file_size=1024,
                page_count=10,
                status=DocumentStatus.UPLOADED.value,
            )
        )


def test_knowledge_unit_state_bulk_update(mysql_session) -> None:
    """批量状态迁移只影响目标单元。"""
    from app.models.enums import KUState
    from app.models.orm.knowledge_unit import KnowledgeUnit
    from app.repositories.knowledge_unit_repo import KnowledgeUnitRepository

    repo = KnowledgeUnitRepository(mysql_session)
    units = repo.bulk_add(
        [
            KnowledgeUnit(
                document_id=1,
                name=f"单元{i}",
                level=3,
                page_no=i + 1,
                anchor=f"p{i + 1}-s1-abcdef12",
                state=KUState.PENDING_REVIEW.value,
                order_no=i,
            )
            for i in range(3)
        ]
    )
    target = [units[0].id, units[1].id]

    affected = repo.bulk_update_state(target, KUState.PUBLISHED.value)
    assert affected == 2

    states = {unit.id: unit.state for unit in repo.list_by_document(1)}
    assert states[units[0].id] == KUState.PUBLISHED.value
    assert states[units[1].id] == KUState.PUBLISHED.value
    assert states[units[2].id] == KUState.PENDING_REVIEW.value, "未指定的单元不应被改动"


def test_chunk_keyword_search(mysql_session) -> None:
    """关键词召回返回按相关性排序的切片。"""
    from app.models.orm.chunk import Chunk
    from app.repositories.chunk_repo import ChunkRepository

    repo = ChunkRepository(mysql_session)
    repo.bulk_add(
        [
            Chunk(
                document_id=1,
                seq=0,
                content="黑盒测试依据需求规格设计用例，常用等价类划分。",
                char_count=25,
                page_no=1,
                anchor="p1-s1-aaaaaaaa",
            ),
            Chunk(
                document_id=1,
                seq=1,
                content="Scrum 每日站会同步进度。",
                char_count=15,
                page_no=2,
                anchor="p2-s1-bbbbbbbb",
            ),
        ]
    )
    mysql_session.commit()

    rows = repo.keyword_search("黑盒测试", top_k=5)
    assert rows, "全文索引应至少命中一条（注意：需 MySQL 8.0 + ngram 解析器）"
    assert "黑盒" in rows[0][0].content
    scores = [score for _, score in rows]
    assert scores == sorted(scores, reverse=True), "结果须按相关度降序"


def test_kg_repo_neighbors(mysql_session) -> None:
    """邻域查询返回一跳邻居。"""
    from app.models.enums import NodeType, RelationType
    from app.models.orm.kg_edge import KgEdge
    from app.models.orm.kg_node import KgNode
    from app.repositories.kg_repo import KnowledgeGraphRepository

    repo = KnowledgeGraphRepository(mysql_session)
    nodes = repo.upsert_nodes(
        [
            KgNode(name="黑盒测试", node_type=NodeType.UNIT.value, degree=0),
            KgNode(name="白盒测试", node_type=NodeType.UNIT.value, degree=0),
            KgNode(name="Scrum", node_type=NodeType.UNIT.value, degree=0),
        ]
    )
    repo.upsert_edges(
        [KgEdge(source_id=nodes[0].id, target_id=nodes[1].id, relation=RelationType.CONTRAST.value, weight=1.0)]
    )
    repo.refresh_degree([node.id for node in nodes])

    neighbors = repo.neighbors(nodes[0].id, hops=1)
    neighbor_ids = {item.id for item in neighbors}
    assert nodes[1].id in neighbor_ids, "一跳邻居应包含对端节点"
    assert nodes[2].id not in neighbor_ids, "无关节点不应出现"


def test_mastery_upsert(mysql_session) -> None:
    """同一 (user, unit) 重复写入只保留一行。"""
    from app.repositories.mastery_repo import MasteryRepository

    repo = MasteryRepository(mysql_session)
    repo.upsert(1, 10, 0.3, 1, 0)
    repo.upsert(1, 10, 0.6, 2, 1)

    record = repo.get(1, 10)
    assert record is not None
    assert float(record.value) == pytest.approx(0.6, abs=1e-6)
    assert int(record.attempts) == 2
    assert int(record.correct) == 1
