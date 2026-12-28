# ── 文件说明 ────────────────────────────────────────────────
# 所在层：测试代码（单元测试 + 集成测试）
# 干什么：仓库层单元测试（SQLite 内存库，不需要本机 MySQL）。
# ────────────────────────────────────────────────────────────
"""仓库层单元测试（SQLite 内存库，不需要本机 MySQL）。

覆盖策略：
- 只用 SQLAlchemy ORM / 标准 SQL 的仓库方法 → 在 SQLite 上真跑；
- 依赖 MySQL 专有语法的三处（FULLTEXT 的 `keyword_search`、
  `INSERT ... ON DUPLICATE KEY UPDATE` 的 `mastery.upsert`、
  `UPDATE ... 别名` 的 `kg.refresh_degree`）→ 标记 skip，
  它们在 tests/integration/test_repositories.py 里连真库覆盖。

运行： pytest tests/unit/test_repositories.py -v
"""

from __future__ import annotations

import pytest

from app.core.exceptions import AppError, ConflictError
from app.models.enums import (
    AssessmentStatus,
    DocType,
    DocumentStatus,
    KUState,
    MessageRole,
    MessageStatus,
    NodeType,
    QuestionType,
    RelationType,
    UserRole,
)
from app.models.orm.assessment import Assessment
from app.models.orm.chunk import Chunk
from app.models.orm.citation import Citation
from app.models.orm.document import Document
from app.models.orm.kg_edge import KgEdge
from app.models.orm.kg_node import KgNode
from app.models.orm.knowledge_unit import KnowledgeUnit
from app.models.orm.mastery import Mastery
from app.models.orm.message import Message
from app.models.orm.session import ChatSession
from app.models.orm.user import User
from app.repositories.assessment_repo import AssessmentRepository
from app.repositories.chunk_repo import ChunkRepository
from app.repositories.citation_repo import CitationRepository
from app.repositories.document_repo import DocumentRepository
from app.repositories.kg_repo import KnowledgeGraphRepository
from app.repositories.knowledge_unit_repo import KnowledgeUnitRepository
from app.repositories.mastery_repo import MasteryRepository
from app.repositories.message_repo import MessageRepository
from app.repositories.session_repo import SessionRepository
from app.repositories.user_repo import UserRepository


# ----------------------------------------------------------------------
# 造数据的小工具
# ----------------------------------------------------------------------
def _doc(checksum: str = "ck-1", **kwargs) -> Document:
    """造一份文档（checksum 唯一，重复会被唯一索引拦下）。"""
    data = dict(
        title="软件工程课件",
        doc_type=DocType.SLIDE,
        filename="se.pdf",
        file_path="/tmp/se.pdf",
        checksum=checksum,
        file_size=1024,
        page_count=10,
        status=DocumentStatus.PARSED,
        chunk_count=0,
    )
    data.update(kwargs)
    return Document(**data)


def _unit(document_id: int, name: str = "黑盒测试", **kwargs) -> KnowledgeUnit:
    """造一个知识单元（默认候选态）。"""
    data = dict(
        document_id=document_id,
        name=name,
        level=3,
        chapter="第4章 软件测试",
        page_no=1,
        anchor=f"p1-s1-{name[:2]}0000000"[:16],
        state=KUState.CANDIDATE,
        order_no=0,
    )
    data.update(kwargs)
    return KnowledgeUnit(**data)


def _chunk(document_id: int, seq: int, content: str, **kwargs) -> Chunk:
    """造一条切片。"""
    data = dict(
        document_id=document_id,
        seq=seq,
        content=content,
        char_count=len(content),
        page_no=1,
        anchor=f"p1-s{seq + 1}-anchor{seq}",
    )
    data.update(kwargs)
    return Chunk(**data)


# ----------------------------------------------------------------------
# 基类能力：增 / 查 / 分页 / 删除
# ----------------------------------------------------------------------
def test_base_add_get_delete(db_session) -> None:
    """add 拿到自增 id，get 能取回，delete 后取不到。"""
    repo = DocumentRepository(db_session)
    doc = repo.add(_doc())

    assert doc.id > 0
    assert repo.get(doc.id).title == "软件工程课件"
    assert repo.get(999999) is None

    assert repo.delete(doc.id) is True
    assert repo.delete(doc.id) is False, "再次删除应返回 False 而不是抛异常"
    assert repo.get(doc.id) is None


def test_get_many_keeps_input_order(db_session) -> None:
    """get_many 必须按入参顺序返回：检索结果顺序依赖它。"""
    repo = ChunkRepository(db_session)
    chunks = repo.bulk_add([_chunk(1, i, f"第{i}条切片") for i in range(3)])
    ids = [chunks[2].id, chunks[0].id, chunks[1].id]

    rows = repo.get_many(ids)

    assert [row.id for row in rows] == ids
    assert repo.get_many([]) == []


def test_list_page_returns_total(db_session) -> None:
    """分页返回 (当前页列表, 总数)，总数不受 limit 影响。"""
    repo = DocumentRepository(db_session)
    for index in range(5):
        repo.add(_doc(checksum=f"ck-{index}"))

    page1, total = repo.list_page(1, 2)
    page3, _ = repo.list_page(3, 2)

    assert total == 5
    assert len(page1) == 2
    assert len(page3) == 1

    # 按字段过滤：值相等的才计入
    filtered, filtered_total = repo.list_page(1, 10, doc_type=DocType.SLIDE)
    assert filtered_total == 5


def test_list_page_rejects_unknown_filter(db_session) -> None:
    """传了不存在的字段名要报错，不能静默忽略。"""
    repo = DocumentRepository(db_session)
    with pytest.raises(AppError):
        repo.list_page(1, 10, not_a_column=1)


# ----------------------------------------------------------------------
# 文档仓库：checksum 去重 + 状态机字段
# ----------------------------------------------------------------------
def test_document_checksum_is_unique(db_session) -> None:
    """同 checksum 二次写入抛 ConflictError（上层据此返回「秒传」）。"""
    repo = DocumentRepository(db_session)
    repo.add(_doc(checksum="same"))

    with pytest.raises(ConflictError):
        repo.add(_doc(checksum="same"))


def test_document_update_status_and_chunk_count(db_session) -> None:
    """状态与切片数可独立更新；error_msg 传 None 时不被覆盖语义坑到。"""
    repo = DocumentRepository(db_session)
    doc = repo.add(_doc(status=DocumentStatus.UPLOADED))

    repo.update_status(doc.id, DocumentStatus.PARSING)
    assert repo.get(doc.id).status == DocumentStatus.PARSING

    repo.update_status(doc.id, DocumentStatus.FAILED, error_msg="PDF 无文本层")
    assert repo.get(doc.id).error_msg == "PDF 无文本层"

    repo.update_chunk_count(doc.id, 12)
    refreshed = repo.get(doc.id)
    assert refreshed.chunk_count == 12
    assert refreshed.is_indexable() is False, "解析失败时不允许建索引"

    repo.update_status(doc.id, DocumentStatus.PARSED)
    assert repo.get(doc.id).is_indexable() is True, "已解析 + 有切片才允许建索引"


def test_document_list_by_status(db_session) -> None:
    """按状态筛选文档（重建索引时用来找「解析成功」的那批）。"""
    repo = DocumentRepository(db_session)
    repo.add(_doc(checksum="a", status=DocumentStatus.PARSED))
    repo.add(_doc(checksum="b", status=DocumentStatus.FAILED))

    parsed = repo.list_by_status(DocumentStatus.PARSED.value)

    assert len(parsed) == 1
    assert parsed[0].checksum == "a"


# ----------------------------------------------------------------------
# 知识单元仓库：状态迁移 + 字段白名单
# ----------------------------------------------------------------------
def test_knowledge_unit_bulk_add_and_state_update(db_session) -> None:
    """批量写入后，状态批量迁移只影响给定 id。"""
    repo = KnowledgeUnitRepository(db_session)
    units = repo.bulk_add([_unit(1, f"单元{i}") for i in range(3)])

    affected = repo.bulk_update_state([units[0].id, units[1].id], KUState.PUBLISHED.value)

    assert affected == 2
    states = {unit.id: unit.state for unit in repo.list_by_document(1)}
    assert states[units[0].id] == KUState.PUBLISHED
    assert states[units[2].id] == KUState.CANDIDATE
    assert repo.count_by_state(KUState.PUBLISHED.value) == 2


def test_knowledge_unit_update_basic_whitelist(db_session) -> None:
    """update_basic 只放行基础字段，state 必须走状态机。"""
    repo = KnowledgeUnitRepository(db_session)
    unit = repo.bulk_add([_unit(1)])[0]

    repo.update_basic(unit.id, name="黑盒测试（修订）", summary="只依据需求设计用例")
    assert repo.get(unit.id).name == "黑盒测试（修订）"

    with pytest.raises(AppError):
        repo.update_basic(unit.id, state=KUState.PUBLISHED.value)
    # 非法字段被拒后，状态没被改动
    assert repo.get(unit.id).state == KUState.CANDIDATE


def test_knowledge_unit_orm_transition_rules() -> None:
    """五态迁移规则（纯内存校验，不碰库）。"""
    unit = _unit(1, state=KUState.PENDING_REVIEW)

    assert unit.can_transition_to(KUState.PUBLISHED) is True
    assert unit.can_transition_to(KUState.ARCHIVED) is True
    assert unit.can_transition_to(KUState.DEPRECATED) is False, "待审核不能直接下线"

    # 退回候选必须给理由，否则拒绝
    with pytest.raises(AppError):
        unit.transition_to(KUState.CANDIDATE)
    unit.transition_to(KUState.CANDIDATE, reason="缺少「易错点」要素")
    assert unit.state == KUState.CANDIDATE
    assert unit.reject_reason == "缺少「易错点」要素"


# ----------------------------------------------------------------------
# 切片仓库
# ----------------------------------------------------------------------
def test_chunk_bulk_add_and_list_by_unit(db_session) -> None:
    """按单元取切片时按 seq 升序。"""
    repo = ChunkRepository(db_session)
    repo.bulk_add(
        [
            _chunk(1, 2, "第三条（seq=2）", knowledge_unit_id=7),
            _chunk(1, 0, "第一条（seq=0）", knowledge_unit_id=7),
            _chunk(1, 1, "第二条（seq=1）", knowledge_unit_id=8),
        ]
    )

    rows = repo.list_by_unit(7)

    assert [row.seq for row in rows] == [0, 2]
    assert len(repo.list_by_document(1)) == 3


def test_chunk_mark_indexed_fills_vector_id(db_session) -> None:
    """标记已索引时同时回填 vector_id = chunk.id（切片 id 即向量 id）。"""
    repo = ChunkRepository(db_session)
    chunks = repo.bulk_add([_chunk(1, 0, "内容"), _chunk(1, 1, "内容2")])

    repo.mark_indexed([chunks[0].id])

    # UPDATE 走列到列赋值，ORM 无法把结果同步回内存对象，
    # 因此这里先 expire 再读，确认落库值正确（已知行为，见 README「已知简化点」）
    db_session.expire_all()
    indexed = repo.get(chunks[0].id)
    assert indexed.is_indexed is True
    assert indexed.vector_id == indexed.id
    assert [row.id for row in repo.list_unindexed()] == [chunks[1].id]


def test_chunk_delete_by_document(db_session) -> None:
    """按文档清空切片返回删除条数，其它文档不受影响。"""
    repo = ChunkRepository(db_session)
    repo.bulk_add([_chunk(1, 0, "A"), _chunk(1, 1, "B"), _chunk(2, 0, "C")])

    removed = repo.delete_by_document(1)

    assert removed == 2
    assert repo.list_by_document(1) == []
    assert len(repo.list_by_document(2)) == 1


def test_chunk_excerpt_truncates_on_sentence(db_session) -> None:
    """超长切片优先在句末截断；断句点太靠前则硬截并加省略号。"""
    # 句号落在窗口后 40% 内（20 字窗口里第 19 个字是句号附近）→ 按句截断
    late_period = "黑盒测试只依据需求规格说明书设计用例，不关心内部实现。第二部分内容。"
    chunk = _chunk(1, 0, late_period)
    text = chunk.excerpt(30)
    assert text.endswith("。")
    assert len(text) <= 30

    # 句号出现在窗口前半段时不适合断句（半句引用更难看），改为硬截 + 省略号
    early_period = "短句。后面还有很长很长的一段说明文字，需要被截断掉。"
    assert _chunk(1, 1, early_period).excerpt(10).endswith("…")

    short = _chunk(1, 2, "短内容。")
    assert short.excerpt(100) == "短内容。"


@pytest.mark.skip(reason="keyword_search 依赖 MySQL FULLTEXT ngram，SQLite 不支持；见 tests/integration")
def test_chunk_keyword_search_mysql_only(db_session) -> None:
    """关键词召回需真 MySQL。"""
    ChunkRepository(db_session).keyword_search("黑盒测试", top_k=5)


# ----------------------------------------------------------------------
# 会话 / 消息 / 引用
# ----------------------------------------------------------------------
def test_session_create_touch_and_soft_delete(db_session) -> None:
    """建会话 → 累加轮次 → 软删除后不再出现在列表。"""
    repo = SessionRepository(db_session)
    chat = repo.create(user_id=1, title="第4章 软件测试", course_id="SE101")

    assert chat.id > 0
    assert chat.turn_count == 0
    assert repo.count_by_user(1) == 1

    repo.touch(chat.id)
    repo.touch(chat.id, incr_turn=False)
    refreshed = repo.get(chat.id)
    assert refreshed.turn_count == 1, "incr_turn=False 时只刷新活跃时间"
    assert refreshed.reach_turn_limit(1) is True

    repo.soft_delete(chat.id)
    rows, total = repo.list_by_user(1, 1, 10)
    assert rows == [] and total == 0
    assert repo.get(chat.id).is_deleted is True, "软删除保留记录供审计"


def test_session_touch_missing_raises(db_session) -> None:
    """操作不存在的会话要报错，不能静默成功。"""
    with pytest.raises(AppError):
        SessionRepository(db_session).touch(123456)


def test_message_list_recent_and_update_status(db_session) -> None:
    """list_recent 取最近 N 轮并按时间升序返回。"""
    repo = MessageRepository(db_session)
    for index in range(6):
        role = MessageRole.USER if index % 2 == 0 else MessageRole.ASSISTANT
        repo.add(Message(session_id=1, role=role, content=f"第{index}条", status=MessageStatus.COMPLETED))

    rows = repo.list_recent(1, turns=1)  # 1 轮 → 最多 3 条（2 条 + 1 条防半轮）

    assert len(rows) == 3
    assert [row.content for row in rows] == ["第3条", "第4条", "第5条"], "必须是最近的且升序"
    assert repo.list_recent(999, turns=3) == []


def test_message_update_status_and_feedback(db_session) -> None:
    """状态更新走字段白名单；反馈只允许打在助手消息上。"""
    repo = MessageRepository(db_session)
    answer = repo.add(
        Message(session_id=1, role=MessageRole.ASSISTANT, content="", status=MessageStatus.GENERATING)
    )

    repo.update_status(answer.id, MessageStatus.COMPLETED.value, content="答案正文", latency_ms=1200)
    refreshed = repo.get(answer.id)
    assert refreshed.content == "答案正文"
    assert refreshed.latency_ms == 1200

    with pytest.raises(AppError):
        repo.update_status(answer.id, MessageStatus.COMPLETED.value, role=MessageRole.USER)

    repo.set_feedback(answer.id, 1)
    assert repo.get(answer.id).feedback == 1

    question = repo.add(Message(session_id=1, role=MessageRole.USER, content="问题"))
    with pytest.raises(AppError):
        repo.set_feedback(question.id, 1)


def test_citation_bulk_add_and_lookup(db_session) -> None:
    """引用批量写入后可按消息取回，按消息删除返回条数。"""
    repo = CitationRepository(db_session)
    created = repo.bulk_add(
        [
            Citation(
                message_id=9,
                chunk_id=100 + index,
                document_id=1,
                rank_no=index + 1,
                score=0.8,
                quote="原文片段",
                page_no=index + 1,
                anchor=f"p{index + 1}-s1-aaaaaaaa",
            )
            for index in range(2)
        ]
    )

    assert len(created) == 2
    rows = repo.list_by_message(9)
    assert [row.rank_no for row in rows] == [1, 2]
    assert rows[0].locate()["page_no"] == 1

    assert repo.delete_by_message(9) == 2
    assert repo.list_by_message(9) == []


# ----------------------------------------------------------------------
# 图谱仓库（MySQL 两表模拟图数据库）
# ----------------------------------------------------------------------
def test_kg_upsert_nodes_is_idempotent(db_session) -> None:
    """同名同类型节点重复写入只保留一行，并复用已有 id。"""
    repo = KnowledgeGraphRepository(db_session)
    first = repo.upsert_nodes([KgNode(name="黑盒测试", node_type=NodeType.UNIT, knowledge_unit_id=1)])
    second = repo.upsert_nodes([KgNode(name="黑盒测试", node_type=NodeType.UNIT, props={"alias": "功能测试"})])

    assert first[0].id == second[0].id
    assert repo.count() == 1
    assert repo.get_node_by_unit(1).name == "黑盒测试"


def test_kg_upsert_edges_and_neighbors(db_session) -> None:
    """建边后邻域查询返回一跳邻居，重复边不重复计数。"""
    repo = KnowledgeGraphRepository(db_session)
    nodes = repo.upsert_nodes(
        [
            KgNode(name="黑盒测试", node_type=NodeType.UNIT, knowledge_unit_id=1),
            KgNode(name="白盒测试", node_type=NodeType.UNIT, knowledge_unit_id=2),
            KgNode(name="Scrum", node_type=NodeType.UNIT, knowledge_unit_id=3),
        ]
    )
    edges = [
        KgEdge(source_id=nodes[0].id, target_id=nodes[1].id, relation=RelationType.CONTRAST, weight=1.0)
    ]
    assert repo.upsert_edges(edges) == 1
    assert repo.upsert_edges(edges) == 0, "同三元组不重复计数"

    neighbor_ids = {node.id for node in repo.neighbors(nodes[0].id, hops=1)}
    assert nodes[1].id in neighbor_ids
    assert nodes[2].id not in neighbor_ids
    assert len(repo.list_edges_by_source(nodes[0].id)) == 1


def test_kg_search_by_name_and_subgraph(db_session) -> None:
    """名称模糊匹配 + 文档子图只含闭合边。"""
    repo = KnowledgeGraphRepository(db_session)
    nodes = repo.upsert_nodes(
        [
            KgNode(name="用例图", node_type=NodeType.UNIT, document_id=1, knowledge_unit_id=1, degree=2),
            KgNode(name="流程图", node_type=NodeType.UNIT, document_id=1, knowledge_unit_id=2, degree=1),
        ]
    )
    repo.upsert_edges(
        [
            KgEdge(source_id=nodes[0].id, target_id=nodes[1].id, relation=RelationType.CONFUSABLE, weight=0.9)
        ]
    )

    assert [node.name for node in repo.search_by_name("用例")] == ["用例图"]
    assert repo.search_by_name("  ") == []

    sub_nodes, sub_edges = repo.subgraph(1, limit=10)
    assert len(sub_nodes) == 2
    assert len(sub_edges) == 1
    assert {sub_edges[0].source_id, sub_edges[0].target_id} <= {node.id for node in sub_nodes}
    assert repo.subgraph(999, limit=10) == ([], [])


@pytest.mark.skip(reason="refresh_degree 用了 MySQL 的 UPDATE ... 表别名语法，SQLite 不支持；见 integration")
def test_kg_refresh_degree_mysql_only(db_session) -> None:
    """度数重算需真 MySQL。"""
    KnowledgeGraphRepository(db_session).refresh_degree([1])


# ----------------------------------------------------------------------
# 掌握度 / 测评仓库
# ----------------------------------------------------------------------
def test_mastery_list_by_user_and_weak_flag(db_session) -> None:
    """掌握度按用户取回，低于 0.5 判为薄弱。"""
    repo = MasteryRepository(db_session)
    repo.add(Mastery(user_id=1, knowledge_unit_id=10, value=0.9, attempts=2, correct=2))
    repo.add(Mastery(user_id=1, knowledge_unit_id=11, value=0.2, attempts=3, correct=1))
    repo.add(Mastery(user_id=2, knowledge_unit_id=10, value=0.1, attempts=1, correct=0))

    rows = repo.list_by_user(1)

    assert len(rows) == 2, "只返回该用户的记录"
    weak = [row for row in rows if row.is_weak()]
    assert [row.knowledge_unit_id for row in weak] == [11]
    # value 是 Numeric 列，取回是 Decimal，比较前显式转 float
    assert float(repo.get(1, 10).value) == pytest.approx(0.9, abs=1e-6)


@pytest.mark.skip(reason="upsert 使用 MySQL 的 INSERT ... ON DUPLICATE KEY UPDATE；见 integration")
def test_mastery_upsert_mysql_only(db_session) -> None:
    """幂等写入需真 MySQL。"""
    MasteryRepository(db_session).upsert(1, 10, 0.5, 1, 1)


def test_assessment_add_list_and_grade(db_session) -> None:
    """作答记录可查、可判错、可批改。"""
    repo = AssessmentRepository(db_session)
    repo.add(
        Assessment(
            user_id=1,
            knowledge_unit_id=10,
            question_type=QuestionType.SHORT_ANSWER,
            question="什么是黑盒测试？",
            answer="只依据需求设计用例",
            score=9,
            max_score=10,
            status=AssessmentStatus.GRADED,
        )
    )
    wrong = repo.add(
        Assessment(
            user_id=1,
            knowledge_unit_id=11,
            question_type=QuestionType.CHOICE,
            question="等价类划分属于？",
            answer="白盒方法",
            score=0,
            max_score=10,
            status=AssessmentStatus.GRADED,
        )
    )

    rows, total = repo.list_by_user(1, 1, 10)
    assert total == 2 and len(rows) == 2

    wrong_rows = repo.list_wrong(1, limit=10)
    assert [row.id for row in wrong_rows] == [wrong.id]
    assert wrong_rows[0].is_correct() is False

    repo.update_grade(wrong.id, score=6, comment="概念混淆，等价类属于黑盒")
    assert repo.get(wrong.id).score == pytest.approx(6, abs=1e-6)
    assert repo.get(wrong.id).is_correct() is True, "60% 即判对"


def test_assessment_pending_queue(db_session) -> None:
    """主观题先进待批改队列。"""
    repo = AssessmentRepository(db_session)
    pending = repo.add(
        Assessment(
            user_id=2,
            knowledge_unit_id=10,
            question_type=QuestionType.CASE,
            question="为选课系统设计测试用例",
            answer="……",
            score=0,
            max_score=10,
            status=AssessmentStatus.PENDING,
        )
    )

    rows = repo.list_pending(limit=10)

    assert [row.id for row in rows] == [pending.id]


# ----------------------------------------------------------------------
# 用户仓库
# ----------------------------------------------------------------------
def test_user_add_and_lookup_by_username(db_session) -> None:
    """按登录名查用户；对外输出不含密码哈希。"""
    repo = UserRepository(db_session)
    repo.add(
        User(
            username="2021210001",
            password_hash="hashed",
            display_name="王同学",
            role=UserRole.STUDENT.value,
        )
    )

    user = repo.get_by_username("2021210001")
    assert user is not None and user.display_name == "王同学"
    assert repo.get_by_username("nobody") is None
    assert "password_hash" not in user.to_public_dict()


def test_user_username_unique(db_session) -> None:
    """用户名唯一，重复注册抛 ConflictError。"""
    repo = UserRepository(db_session)
    repo.add(User(username="dup", password_hash="x"))
    with pytest.raises(ConflictError):
        repo.add(User(username="dup", password_hash="y"))
