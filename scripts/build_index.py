# ── 文件说明 ────────────────────────────────────────────────
# 所在层：运维脚本（建库、灌数据、建索引、评测）
# 干什么：全量重建向量索引。
# ────────────────────────────────────────────────────────────
"""全量重建向量索引。

用法：python scripts/build_index.py [--document-id 1] [--backend faiss|numpy]
行为：取全部（或指定文档）切片 → 向量化 → 重建索引 → 回写 chunks.vector_id / is_indexed。

为什么不直接调 KnowledgeBuildService.rebuild_index：
那个方法用的是「容器里按 config 选的」后端，而本脚本要支持 --backend 临时切换
（比如 faiss 装不上时用 numpy 先跑通全流程），所以自己按参数装一个容器。
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def parse_args() -> argparse.Namespace:
    """解析命令行参数。"""
    parser = argparse.ArgumentParser(description="重建 SE-QA 向量索引")
    parser.add_argument("--document-id", type=int, default=None, help="只重建指定文档（默认全量）")
    parser.add_argument("--backend", choices=["faiss", "numpy"], default=None, help="临时覆盖向量后端")
    parser.add_argument("--batch", type=int, default=64, help="向量化批大小")
    return parser.parse_args()


def main() -> int:
    """执行重建并打印耗时与向量数。"""
    args = parse_args()

    from app.core.config import get_config
    from app.core.container import AppContainer
    from app.core.logging import setup_logging
    from app.models.orm.chunk import Chunk

    config = get_config()
    setup_logging(config)
    if args.backend:
        # 覆盖配置不影响磁盘上的 config.yaml，只作用于本次进程
        config.vector.backend = args.backend

    container = AppContainer(config).build()
    session = container.session_factory()
    started = time.perf_counter()
    try:
        chunk_repo = container.chunk_repo(session)
        if args.document_id:
            chunks = chunk_repo.list_by_document(args.document_id)
        else:
            # 全量：走仓库分页接口，避免一次性把几十万行读进内存
            chunks = []
            page = 1
            while True:
                items, total = chunk_repo.list_page(page, 500)
                chunks.extend(items)
                if len(chunks) >= total or not items:
                    break
                page += 1

        if not chunks:
            print("没有可索引的切片；请先上传课件并完成解析。")
            return 0

        ids: list[int] = []
        vectors: list[list[float]] = []
        for start in range(0, len(chunks), max(1, args.batch)):
            batch = chunks[start : start + max(1, args.batch)]
            texts = [item.content for item in batch]
            encoded = container.embedding_provider.embed_texts(texts)
            vectors.extend(encoded)
            ids.extend(int(item.id) for item in batch)
            print(f"  已向量化 {min(start + len(batch), len(chunks))}/{len(chunks)}")

        vector_repo = container.vector_repo()
        vector_repo.rebuild(ids, vectors)
        vector_repo.persist()

        # 回写索引状态：一条 UPDATE 同时写 is_indexed 与 vector_id（切片 id 即向量 id）
        for start in range(0, len(ids), 500):
            chunk_repo.mark_indexed(ids[start : start + 500])
        session.commit()

        elapsed = time.perf_counter() - started
        print(
            f"索引重建完成：{len(ids)} 条向量，后端 {vector_repo.backend_name()}，"
            f"耗时 {elapsed:.2f}s，目录 {config.vector.index_dir}"
        )
        return 0
    except Exception as exc:
        session.rollback()
        print(f"索引重建失败：{exc}")
        return 1
    finally:
        session.close()
        container.close()


if __name__ == "__main__":
    raise SystemExit(main())
