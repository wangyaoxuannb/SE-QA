# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（向量库：FAISS 与 numpy 兜底实现）
# 干什么：FAISS 后端（课程作业默认，IndexFlatIP + 内存 id 映射）。
# ────────────────────────────────────────────────────────────
"""【模型层-Vector】FAISS 后端（课程作业默认，IndexFlatIP + 内存 id 映射）。

为什么用 IndexFlatIP：
- 嵌入向量已 L2 归一化，内积等价余弦相似度，无需训练、无需调参；
- 万级切片下暴力检索仍是毫秒级，符合「学生笔记本低配」约束。

生产替换点：数据上到百万级时改 IndexIVFFlat / HNSW，只需重写本文件。
"""

from __future__ import annotations

import json
from pathlib import Path

from app.models.vector.base import VectorHit, VectorStore

try:  # pragma: no cover - faiss 未装时走 numpy 兜底
    import faiss
except ImportError:  # pragma: no cover
    faiss = None  # type: ignore[assignment]

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None  # type: ignore[assignment]


class FaissVectorStore(VectorStore):
    """FAISS 扁平内积索引。

    FAISS 的 id 只能是 int64，而删除/重建需要「业务 id ↔ 内部行号」两套映射，
    所以这里同时维护：
    - self._index：faiss.IndexFlatIP
    - self._ids：行号 → chunk_id
    """

    def __init__(self, index_dir: str, dim: int, metric: str = "cosine") -> None:
        """初始化索引；faiss 缺失时明确抛错，由容器回退 numpy。"""
        if faiss is None:
            raise RuntimeError("faiss 未安装")
        self._dir = Path(index_dir)
        self._dim = int(dim)
        self._metric = metric
        # cosine 用内积索引（向量已归一化）；显式 l2 时才用 L2 索引
        self._index = faiss.IndexFlatIP(self._dim) if metric == "cosine" else faiss.IndexFlatL2(self._dim)
        self._ids: list[int] = []

    @property
    def backend_name(self) -> str:
        """后端标识。"""
        return "faiss"

    @property
    def dim(self) -> int:
        """向量维度。"""
        return self._dim

    def add(self, ids: list[int], vectors: list[list[float]]) -> None:
        """向索引追加向量。"""
        if not ids:
            return
        matrix = self._prepare(vectors)
        # IndexFlat 不支持「原地覆盖」，先把重复 id 从索引里删掉再追加
        duplicated = [cid for cid in ids if cid in set(self._ids)]
        if duplicated:
            self.remove(duplicated)
        self._index.add(matrix)
        self._ids.extend(int(cid) for cid in ids)

    def search(self, vector: list[float], top_k: int) -> list[VectorHit]:
        """检索 top_k 近邻。"""
        if self._index.ntotal == 0 or not vector:
            return []
        query = self._prepare([vector])
        if query.shape[1] != self._dim:
            # 维度不符：嵌入模型换了但索引没重建，返回空交给上层降级
            return []
        top = min(max(1, int(top_k)), int(self._index.ntotal))
        # IndexFlatL2 返回的是距离（越小越好），转成相似度口径
        scores, indices = self._index.search(query, top)
        hits: list[VectorHit] = []
        for score, row in zip(scores[0].tolist(), indices[0].tolist()):
            if row < 0 or row >= len(self._ids):
                continue
            value = 1.0 / (1.0 + float(score)) if self._metric != "cosine" else float(score)
            hits.append(VectorHit(vector_id=int(self._ids[row]), score=value))
        return hits

    def remove(self, ids: list[int]) -> None:
        """按业务 id 删除向量。"""
        if not ids or not self._ids:
            return
        drop = {int(cid) for cid in ids}
        keep_rows = [row for row, cid in enumerate(self._ids) if cid not in drop]
        if len(keep_rows) == len(self._ids):
            return
        # IndexFlat 没有 remove_ids 的稳定语义（删完 id 会重排），
        # 因此走「重建」：把保留行重进新索引，保证 _ids 与行号严格对齐
        vectors = self._reconstruct_kept(keep_rows)
        self._index = faiss.IndexFlatIP(self._dim) if self._metric == "cosine" else faiss.IndexFlatL2(self._dim)
        self._ids = [self._ids[row] for row in keep_rows]
        if vectors is not None and len(self._ids) > 0:
            self._index.add(vectors)

    def persist(self) -> None:
        """写入 faiss.index + ids.json。"""
        self._dir.mkdir(parents=True, exist_ok=True)
        faiss.write_index(self._index, str(self._dir / "faiss.index"))
        (self._dir / "ids.json").write_text(
            json.dumps({"dim": self._dim, "metric": self._metric, "ids": self._ids}, ensure_ascii=False),
            encoding="utf-8",
        )

    def load(self) -> None:
        """从磁盘恢复索引与 id 映射。"""
        index_path = self._dir / "faiss.index"
        ids_path = self._dir / "ids.json"
        if not index_path.exists() or not ids_path.exists():
            # 冷启动无索引文件属正常
            return
        meta = json.loads(ids_path.read_text(encoding="utf-8"))
        ids = [int(item) for item in meta.get("ids", [])]
        index = faiss.read_index(str(index_path))
        # 三重校验：维度、条数、id 数。任一不符就丢弃，避免错位检索出「张冠李戴」的片段
        if index.d != self._dim or int(index.ntotal) != len(ids):
            return
        self._index = index
        self._ids = ids

    def rebuild(self, ids: list[int], vectors: list[list[float]]) -> None:
        """整库重建（发布 / 回滚后调用）。"""
        self._index = faiss.IndexFlatIP(self._dim) if self._metric == "cosine" else faiss.IndexFlatL2(self._dim)
        self._ids = []
        if ids:
            self._index.add(self._prepare(vectors))
            self._ids = [int(cid) for cid in ids]

    def count(self) -> int:
        """向量总数。"""
        return int(self._index.ntotal)

    def _as_matrix(self) -> object:
        """内部使用：把 faiss 索引里的全部向量取回成 numpy 矩阵。

        IndexFlat 支持 reconstruct，用于「删除即重建」与运维导出。
        """
        if self._index.ntotal == 0:
            return np.zeros((0, self._dim), dtype="float32")
        return np.vstack([self._index.reconstruct(row).reshape(1, -1) for row in range(self._index.ntotal)])

    def _prepare(self, vectors: list[list[float]]) -> object:
        """转 float32 C 连续矩阵（faiss 强制要求）。"""
        matrix = np.asarray(vectors, dtype="float32")
        if matrix.ndim == 1:
            matrix = matrix.reshape(1, -1)
        if matrix.shape[1] != self._dim:
            raise ValueError(f"向量维度不符：期望 {self._dim}，实际 {matrix.shape[1]}")
        return np.ascontiguousarray(matrix)

    def _reconstruct_kept(self, keep_rows: list[int]) -> object | None:
        """把保留下来的行拼成矩阵（删除时用）。"""
        if not keep_rows:
            return None
        return np.ascontiguousarray(
            np.vstack([self._index.reconstruct(row).reshape(1, -1) for row in keep_rows]).astype("float32")
        )
