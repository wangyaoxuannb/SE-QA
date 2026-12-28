# ── 文件说明 ────────────────────────────────────────────────
# 所在层：运维脚本（建库、灌数据、建索引、评测）
# 干什么：把一批已下载好的演示课件（PDF）批量导入知识库：
#         上传 → 解析（抽单元 + 切片）→ 向量化 → 提交审核 → 审核通过 → 统一发布切索引。
# 为什么需要它：答辩时前端「我的文档」「知识单元审核」「智能问答」都要有真实课件，
#         手工在页面上传 7 份文件既慢又容易漏步骤。
# 用法：python scripts/import_demo_docs.py [--src <课件目录>] [--dry-run]
# ────────────────────────────────────────────────────────────
"""批量导入演示课件到知识库（走服务层，不直接写 SQL）。

分层说明：本脚本属于运维脚本层，只调用容器装配出来的 Service 与 Repository，
不出现 select / session.execute —— 与 Web 请求路径共用同一套业务规则。

导入顺序固定为：
    1. upload_document      落盘 + 去重 + 建 documents 记录
    2. parse_document       抽页文本 → 抽候选知识单元 → 切片（候选状态）
    3. embed_and_index      写 FAISS 向量并回填 chunks.vector_id
    4. submit_for_review    候选 → 待审核（缺锚点的单元会被跳过）
    5. review_units         待审核 → 已发布（脚本扮演教师一键通过）
    6. publish              统一重建索引版本并切换别名（只在全部文档导入后做一次）

注意：config.pdf.sync_page_limit 默认为 50，页数超过 50 的课件只解析前 50 页，
      这是原型"同步解析"的容量上限，不是脚本 bug。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 课件清单元数据：文件名（与磁盘一致） → 标题 / 文档类型 / 课程编号
# 文档类型取值见 app/models/enums.py 的 DocType：教材 / 课件 / 实验指导 / 试题 / 模板
_DEMO_FILES: list[dict[str, str]] = [
    {
        "file": "Scrum指南2020简体中文.pdf",
        "title": "Scrum 指南 2020（简体中文版）",
        "doc_type": "教材",
        "course": "SE101",
    },
    {
        "file": "软件工程-原理与实践-前60页节选.pdf",
        "title": "软件工程：原理与实践（Ivan Marsic，前 60 页节选）",
        "doc_type": "教材",
        "course": "SE101",
    },
    {
        "file": "软件工程导论讲义-第1讲.pdf",
        "title": "软件工程导论 第 1 讲：课程介绍与软件工程概述",
        "doc_type": "课件",
        "course": "SE101",
    },
    {
        "file": "软件测试讲义-黑盒测试技术.pdf",
        "title": "软件测试 第 5 章：黑盒测试与灰盒测试",
        "doc_type": "课件",
        "course": "SE101",
    },
    {
        "file": "软件危机和软件过程.pdf",
        "title": "课件：软件危机与软件过程（PPT 导出）",
        "doc_type": "课件",
        "course": "SE101",
    },
    {
        "file": "从需求分析到软件设计.pdf",
        "title": "课件：从需求分析到软件设计（PPT 导出）",
        "doc_type": "课件",
        "course": "SE101",
    },
    {
        "file": "软件工程-码农的自我修养.pdf",
        "title": "课件：软件工程——码农的自我修养（PPT 导出）",
        "doc_type": "课件",
        "course": "SE101",
    },
]


def _teacher_id(container: object, session: object) -> int:
    """取教师账号 id（导入需要"上传人/审核人"，用教师而不是管理员，更符合业务语义）。"""
    from app.models.enums import UserRole

    repo = container.user_repo(session)  # type: ignore[attr-defined]
    for username in ("teacher", "admin"):
        user = repo.get_by_username(username)
        if user is not None:
            return int(user.id)
    # 两个账号都不存在时，退化为 1 号用户，避免脚本因缺账号直接中断
    users, _total = repo.list_page(1, 1)  # type: ignore[attr-defined]
    if users:
        return int(users[0].id)
    raise RuntimeError(f"数据库里没有任何可作为导入人的账号（需要教师或管理员），角色候选：{UserRole.TEACHER.value}")


def import_all(src_dir: Path, dry_run: bool = False) -> int:
    """按清单逐份导入，返回失败数量（0 表示全部成功）。"""
    from app.core.config import get_config
    from app.core.container import get_container_singleton
    from app.core.exceptions import ConflictError
    from app.core.logging import setup_logging
    from app.models.enums import DocType, KUState

    config = get_config()
    setup_logging(config)
    container = get_container_singleton()

    missing = [item["file"] for item in _DEMO_FILES if not (src_dir / item["file"]).exists()]
    if missing:
        print(f"[warn] 以下文件不在目录 {src_dir} 中，将被跳过：")
        for name in missing:
            print("        -", name)

    session = container.session_factory()
    failures = 0
    published_unit_ids: list[int] = []
    try:
        operator_id = _teacher_id(container, session)
        service = container.knowledge_build_service(session)
        unit_repo = container.knowledge_unit_repo(session)

        for item in _DEMO_FILES:
            path = src_dir / item["file"]
            if not path.exists():
                continue
            print(f"\n==> {item['title']}（{path.stat().st_size // 1024} KB）")
            if dry_run:
                print("    dry-run：只检查文件存在，不做导入")
                continue

            try:
                document = service.upload_document(
                    uploader_id=operator_id,
                    filename=item["file"],
                    content=path.read_bytes(),
                    title=item["title"],
                    doc_type=DocType(item["doc_type"]),
                    course_id=item["course"],
                )
                document_id = int(document.id)
                print(f"    上传完成 document_id={document_id}")

                # 原型不跑后台 worker：登记任务后同步解析（与接口层 upload_document 保持一致）
                service.enqueue_parse_task(document_id)
                task = service.parse_document(document_id)
                if task.progress < 100 or (task.error_msg or "").strip():
                    raise RuntimeError(f"解析未成功：stage={task.stage} error={task.error_msg}")

                indexed = service.embed_and_index(document_id)
                submitted = service.submit_for_review(document_id)
                units = unit_repo.list_by_document(document_id)
                # 脚本扮演教师：一键通过全部待审核单元（真实业务里这一步在审核页人工点）
                approvable = [int(unit.id) for unit in units if unit.state == KUState.PENDING_REVIEW.value]
                approved = service.review_units(operator_id, approvable, approve=True, reason=None) if approvable else 0
                published_unit_ids.extend(int(unit.id) for unit in units if unit.state == KUState.PUBLISHED.value)
                print(f"    解析完成：切片 {indexed} 条 / 提交 {submitted} 个 / 审核通过 {approved} 个")

                session.commit()
            except ConflictError as exc:
                # 同一份文件已经导入过：跳过而不是报错，便于重复执行本脚本
                session.rollback()
                print(f"    [skip] 已存在同名内容：{exc}")
            except Exception as exc:  # 单份失败不影响其余课件，最后统计失败数
                session.rollback()
                failures += 1
                print(f"    [fail] {item['file']}: {exc}")

        if dry_run or not published_unit_ids:
            return failures

        # 全部文档入库后统一发布一次：只重建一次索引版本，避免每份课件都切一次别名
        print(f"\n==> 统一发布 {len(published_unit_ids)} 个知识单元并切换索引别名")
        result = service.publish(operator_id, published_unit_ids, version_note="演示课件批量导入")
        session.commit()
        print(f"    发布结果：{result.message if hasattr(result, 'message') else result}")
    finally:
        session.close()

    return failures


def main() -> int:
    """解析命令行参数并执行导入。"""
    parser = argparse.ArgumentParser(description="批量导入 SE-QA 演示课件")
    parser.add_argument(
        "--src",
        default=str(ROOT / "data" / "demo_sources"),
        help="课件所在目录（默认 data/demo_sources）",
    )
    parser.add_argument("--dry-run", action="store_true", help="只检查文件，不写数据库")
    args = parser.parse_args()

    src_dir = Path(args.src)
    if not src_dir.exists():
        print(f"[error] 课件目录不存在：{src_dir}")
        return 2

    failures = import_all(src_dir, dry_run=args.dry_run)
    if failures:
        print(f"\n导入结束，{failures} 份失败。请查看上方 [fail] 行。")
        return 1
    print("\n导入结束，全部成功。请重启后端（或重新双击 启动系统.bat）让新索引生效。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
