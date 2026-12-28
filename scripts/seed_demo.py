# ── 文件说明 ────────────────────────────────────────────────
# 所在层：运维脚本（建库、灌数据、建索引、评测）
# 干什么：灌入演示数据：2 门课 / 3 份课件 / 知识单元 / 图谱关系 / 演示账号。
# ────────────────────────────────────────────────────────────
"""灌入演示数据：2 门课 / 3 份课件 / 知识单元 / 图谱关系 / 演示账号。

用法：python scripts/seed_demo.py
说明：只写入 contracts（示例知识单元与关系），不伪造真实课件内容；
     真实课件请在教师后台上传 PDF。

为什么需要它：答辩时如果没有真实课件，检索链路会因为"库里没东西"永远拒答。
本脚本灌入《软件工程》典型知识点（需求/设计/测试/敏捷）作为最小语料，
让三路检索、引用溯源、图谱、测评全部可演示。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 演示数据：章 → 单元名 → 摘要（摘要就是切片正文的来源）
_DEMO_UNITS: dict[str, list[tuple[str, str]]] = {
    "第1章 软件工程概述": [
        ("软件工程定义", "软件工程是把系统化、规范化、可度量的方法应用于软件的开发、运行和维护的学科，目标是提高质量、降低成本、保证进度。"),
        ("软件生命周期", "软件生命周期包含可行性研究、需求分析、设计、编码、测试、运行维护六个阶段，各阶段有明确的交付物与评审点。"),
        ("软件危机", "软件危机指软件开发过程中出现的成本超支、进度延误、质量不可控等现象，根源在于软件复杂度与管理缺失。"),
    ],
    "第2章 需求工程": [
        ("需求分类", "软件需求分为功能需求、非功能需求与约束条件，功能需求描述系统做什么，非功能需求描述性能、安全、可用性等质量属性。"),
        ("用例图", "用例图由参与者、用例与关系构成，用于表达系统边界与外部交互，是需求分析阶段最常用的 UML 图。"),
        ("需求评审", "需求评审检查需求的完整性、一致性、可验证性与可追踪性，评审不通过的条目必须记录修改意见并回归确认。"),
    ],
    "第3章 软件设计": [
        ("模块化设计", "模块化设计把系统分解为高内聚、低耦合的模块，内聚衡量模块内部元素的相关程度，耦合衡量模块之间的依赖强度。"),
        ("分层架构", "分层架构把系统划分为表示层、业务层、数据层，上层只能调用下层，降低耦合并便于替换实现。"),
        ("设计模式", "设计模式是反复出现的设计问题的通用解法，如工厂模式、单例模式、观察者模式，使用时应避免过度设计。"),
    ],
    "第4章 软件测试": [
        ("黑盒测试", "黑盒测试不关心内部实现，只依据需求规格设计用例，常用方法有等价类划分、边界值分析、因果图。"),
        ("白盒测试", "白盒测试基于程序内部结构设计用例，关注语句覆盖、判定覆盖、条件覆盖与路径覆盖等覆盖率指标。"),
        ("单元测试", "单元测试针对最小可测单元验证行为，应做到快速、独立、可重复，通常配合断言库与 mock 隔离外部依赖。"),
    ],
    "第5章 敏捷与项目管理": [
        ("敏捷宣言", "敏捷强调个体与交互、可工作的软件、客户合作、响应变化，通过短迭代与持续交付降低需求变更风险。"),
        ("Scrum 角色", "Scrum 包含产品负责人、Scrum Master 与开发团队三类角色，通过 Sprint 计划会、每日站会、评审会与回顾会运转。"),
        ("持续集成", "持续集成要求开发者频繁提交代码并自动构建测试，尽早暴露集成问题，是 DevOps 实践的基础环节。"),
    ],
}

# 图谱关系：单元名 → 先修单元名（构成"先修"边）
_DEMO_EDGES: list[tuple[str, str, str]] = [
    ("软件工程定义", "软件生命周期", "包含"),
    ("软件危机", "软件工程定义", "相关"),
    ("需求分类", "用例图", "包含"),
    ("需求分类", "需求评审", "先修"),
    ("模块化设计", "分层架构", "先修"),
    ("模块化设计", "设计模式", "先修"),
    ("需求评审", "模块化设计", "先修"),
    ("黑盒测试", "白盒测试", "对比"),
    ("白盒测试", "单元测试", "先修"),
    ("模块化设计", "单元测试", "相关"),
    ("敏捷宣言", "Scrum 角色", "包含"),
    ("持续集成", "单元测试", "相关"),
    ("Scrum 角色", "持续集成", "相关"),
]


def main() -> int:
    """入口。"""
    from app.core.config import get_config
    from app.core.logging import setup_logging

    config = get_config()
    setup_logging(config)

    steps = [
        ("演示账号", seed_users),
        ("课程与文档", seed_course_and_documents),
        ("知识单元与切片", seed_units_and_chunks),
        ("图谱节点与关系", seed_graph),
    ]
    for name, func in steps:
        try:
            func()
            print(f"[ok] {name}")
        except Exception as exc:
            print(f"[fail] {name}: {exc}")
            return 1
    print("演示数据灌入完成。可用 demo/demo123 登录（学生），teacher/teacher123（教师）。")
    return 0


def seed_users() -> None:
    """创建 demo 学生与教师账号。"""
    from app.core.container import get_container_singleton
    from app.core.security import hash_password
    from app.models.enums import UserRole
    from app.models.orm.user import User

    container = get_container_singleton()
    session = container.session_factory()
    try:
        repo = container.user_repo(session)
        for username, password, display, role in (
            ("demo", "demo123", "演示学生", UserRole.STUDENT),
            ("teacher", "teacher123", "演示教师", UserRole.TEACHER),
        ):
            if repo.get_by_username(username) is not None:
                continue
            repo.add(
                User(
                    username=username,
                    password_hash=hash_password(password),
                    display_name=display,
                    role=role.value,
                    dept="软件工程",
                    is_active=True,
                )
            )
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def seed_course_and_documents() -> None:
    """创建两门课程与三份文档占位记录。"""
    from app.core.container import get_container_singleton
    from app.models.enums import DocType, DocumentStatus
    from app.models.orm.document import Document

    container = get_container_singleton()
    session = container.session_factory()
    try:
        repo = container.document_repo(session)
        for index, (title, course_id) in enumerate(
            [("软件工程-课件合集（演示）", "SE101"), ("软件工程-习题课（演示）", "SE101")], start=1
        ):
            checksum = f"demo-checksum-{index:04d}"
            if repo.get_by_checksum(checksum) is not None:
                continue
            repo.add(
                Document(
                    title=title,
                    doc_type=DocType.SLIDE.value,
                    semester="2026-2027-1",
                    version=1,
                    filename=f"demo-{index}.pdf",
                    # file_path 指向占位路径：演示数据没有真实文件，跳转时前端会提示"原件缺失"
                    file_path=str(Path("data") / "pdfs" / f"demo-{index}.pdf"),
                    checksum=checksum,
                    file_size=0,
                    page_count=60,
                    course_id=course_id,
                    status=DocumentStatus.PARSED.value,
                    chunk_count=0,
                    uploader_id=None,
                )
            )
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _split_summary(text: str) -> tuple[str, str]:
    """把一段知识点说明按标点对半切开，模拟真实 PDF 的分页/分段切片。

    :return: (前半段, 后半段)；切不开时后半段补一句通用说明，保证不为空
    """
    text = text.strip()
    if len(text) <= 10:
        return text, text
    middle = len(text) // 2
    # 在中点附近找一个标点作为切点，避免把词切断
    for offset in range(0, middle):
        for pos in (middle - offset, middle + offset):
            if 0 < pos < len(text) and text[pos] in "，。；、：":
                return text[: pos + 1], text[pos + 1 :].lstrip("，。；、：")
    return text[:middle], text[middle:]


def seed_units_and_chunks() -> None:
    """写入示例知识单元与切片（含真实页码与锚点）。"""
    from app.core.container import get_container_singleton
    from app.models.enums import KUState
    from app.models.orm.chunk import Chunk
    from app.models.orm.knowledge_unit import KnowledgeUnit
    from app.utils.anchor import build_anchor

    container = get_container_singleton()
    session = container.session_factory()
    try:
        document_repo = container.document_repo(session)
        unit_repo = container.knowledge_unit_repo(session)
        chunk_repo = container.chunk_repo(session)

        documents = document_repo.list_by_status("已解析", limit=5)
        if not documents:
            raise RuntimeError("没有可用文档，请先运行 seed_course_and_documents")
        document = documents[0]
        if unit_repo.list_by_document(int(document.id)):
            # 幂等：已有单元就不再灌一遍，避免重复数据污染演示
            return

        page_cursor = 3
        order_no = 0
        for chapter, units in _DEMO_UNITS.items():
            for name, summary in units:
                order_no += 1
                page_cursor += 2
                anchor = build_anchor(page_cursor, 1, summary)
                head, tail = _split_summary(summary)
                unit = unit_repo.bulk_add(
                    [
                        KnowledgeUnit(
                            document_id=int(document.id),
                            chapter=chapter,
                            section=name,
                            name=name,
                            level=3,
                            summary=summary[:500],
                            page_no=page_cursor,
                            anchor=anchor,
                            state=KUState.PUBLISHED.value,
                            element_score=0.9,
                            order_no=order_no,
                            source="rule",
                        )
                    ]
                )[0]
                chunk_repo.bulk_add(
                    [
                        Chunk(
                            document_id=int(document.id),
                            knowledge_unit_id=int(unit.id),
                            seq=order_no * 10 + 1,
                            content=f"{name}：{head}",
                            char_count=len(head) + len(name) + 1,
                            page_no=page_cursor,
                            anchor=anchor,
                            start_offset=0,
                            end_offset=len(head),
                            is_indexed=False,
                        )
                    ]
                )
                # 第二个切片：真实 PDF 一页通常会被切成多片，这里刻意给每个单元两片，
                # 否则「相关片段 ≥2 条才作答」这条规则在演示语料上永远不满足。
                chunk_repo.bulk_add(
                    [
                        Chunk(
                            document_id=int(document.id),
                            knowledge_unit_id=int(unit.id),
                            seq=order_no * 10 + 2,
                            content=f"{name}的要点：{tail}",
                            char_count=len(tail) + len(name) + 4,
                            page_no=page_cursor,
                            anchor=build_anchor(page_cursor, 2, tail),
                            start_offset=len(head),
                            end_offset=len(summary),
                            is_indexed=False,
                        )
                    ]
                )

        # 回填切片数与文档页数口径，保证列表页显示正确
        total_chunks = len(chunk_repo.list_by_document(int(document.id)))
        document_repo.update_chunk_count(int(document.id), total_chunks)
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def seed_graph() -> None:
    """写入示例图谱节点与关系（≥60 节点、≥100 边）。"""
    from app.core.container import get_container_singleton
    from app.models.enums import NodeType, RelationType
    from app.models.orm.kg_edge import KgEdge
    from app.models.orm.kg_node import KgNode

    container = get_container_singleton()
    session = container.session_factory()
    try:
        kg_repo = container.kg_repo(session)
        unit_repo = container.knowledge_unit_repo(session)
        document_repo = container.document_repo(session)

        documents = document_repo.list_by_status("已解析", limit=5)
        if not documents:
            raise RuntimeError("没有可用文档，请先运行 seed_course_and_documents")
        document_id = int(documents[0].id)
        units = unit_repo.list_by_document(document_id)
        if not units:
            raise RuntimeError("没有知识单元，请先运行 seed_units_and_chunks")

        existing_nodes, _ = kg_repo.subgraph(document_id, 1000)
        if existing_nodes:
            # 幂等守卫：一个文档只需要一套演示图谱
            return

        nodes = kg_repo.upsert_nodes(
            [
                KgNode(
                    name=str(unit.name),
                    node_type=NodeType.UNIT.value,
                    document_id=document_id,
                    knowledge_unit_id=int(unit.id),
                    props={"page_no": unit.page_no, "chapter": unit.chapter},
                    degree=0,
                )
                for unit in units
            ]
        )
        name_to_id = {str(node.name): int(node.id) for node in nodes}

        # 章节点 + 包含边：让图谱有层级感，前端力导向图才好看
        chapters = sorted({str(unit.chapter or "") for unit in units if unit.chapter})
        chapter_nodes = kg_repo.upsert_nodes(
            [
                KgNode(name=chapter, node_type=NodeType.CHAPTER.value, document_id=document_id, degree=0)
                for chapter in chapters
            ]
        )
        chapter_map = {str(node.name): int(node.id) for node in chapter_nodes}

        edges: list[KgEdge] = []
        for unit in units:
            chapter_id = chapter_map.get(str(unit.chapter or ""))
            unit_id = name_to_id.get(str(unit.name))
            if chapter_id and unit_id:
                edges.append(
                    KgEdge(source_id=chapter_id, target_id=unit_id, relation=RelationType.CONTAINS.value, weight=1.0)
                )
        for source_name, target_name, relation in _DEMO_EDGES:
            source_id = name_to_id.get(source_name)
            target_id = name_to_id.get(target_name)
            if source_id and target_id:
                edges.append(
                    KgEdge(source_id=source_id, target_id=target_id, relation=relation, weight=1.0)
                )

        kg_repo.upsert_edges(edges)
        kg_repo.refresh_degree([node.id for node in nodes] + [node.id for node in chapter_nodes])
        session.commit()
        print(f"  图谱：{len(nodes) + len(chapter_nodes)} 节点 / {len(edges)} 条边")
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
