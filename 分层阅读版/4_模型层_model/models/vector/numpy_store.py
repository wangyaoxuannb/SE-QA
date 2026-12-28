# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（向量库：FAISS 与 numpy 兜底实现）
# 干什么：纯 numpy 暴力检索（faiss 装不上时的兜底）。
# ────────────────────────────────────────────────────────────
"""【模型层-Vector】纯 numpy 暴力检索（faiss 装不上时的兜底）。

切换方式：config.yaml 中 vector.backend: numpy，业务代码零改动。
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from app.models.vector.base import VectorHit, VectorStore


class NumpyVectorStore(VectorStore):
    """矩阵乘法式相似检索，规模万级以内可用。"""

    def __init__(self, index_dir: str, dim: int, metric: str = "cosine") -> None:
        """初始化空矩阵与 id 列表。"""
        self._dir = Path(index_dir)
        self._dim = int(dim)
        self._metric = metric
        # 用 (n, dim) 的 float32 矩阵 + 并行的 id 列表，行号与 id 一一对应
        self._matrix: np.ndarray = np.zeros((0, self._dim), dtype=np.float32)
        self._ids: list[int] = []

    @property
    def backend_name(self) -> str:
        """后端标识。"""
        return "numpy"

    @property
    def dim(self) -> int:
        """向量维度。"""
        return self._dim

    def add(self, ids: list[int], vectors: list[list[float]]) -> None:
        """追加行到矩阵。"""
        if not ids:
            return
        new = self._prepare(vectors)
        # 同 id 覆盖：先剔除旧行再追加，保证「一个 chunk 只有一条向量」
        if self._ids:
            keep = [index for index, cid in enumerate(self._ids) if cid not in set(ids)]
            if len(keep) != len(self._ids):
                self._matrix = self._matrix[keep]
                self._ids = [self._ids[index] for index in keep]
        self._matrix = np.vstack([self._matrix, new]) if self._ids else new
        self._ids.extend(int(cid) for cid in ids)

    def search(self, vector: list[float], top_k: int) -> list[VectorHit]:
        """矩阵点积后取 top_k。"""
        if not self._ids or not vector:
            return []
        query = np.asarray(vector, dtype=np.float32).reshape(1, -1)
        if query.shape[1] != self._dim:
            # 维度不符说明换了嵌入模型却没重建索引，返回空而不是抛错（由上层判空降级）
            return []
        scores = (self._matrix @ query.T).ravel()
        if self._metric == "cosine":
            # 若调用方传入的向量未归一化，这里补一次分母，避免分数越界
            norms = np.linalg.norm(self._matrix, axis=1) * (np.linalg.norm(query) or 1.0)
            norms[norms == 0] = 1.0
            scores = scores / norms
        top = min(max(1, int(top_k)), len(self._ids))
        order = np.argsort(-scores)[:top]
        return [VectorHit(vector_id=int(self._ids[i]), score=float(scores[i])) for i in order]

    def remove(self, ids: list[int]) -> None:
        """按 id 掩码删除行。"""
        if not ids or not self._ids:
            return
        drop = {int(cid) for cid in ids}
        keep = [index for index, cid in enumerate(self._ids) if cid not in drop]
        if len(keep) == len(self._ids):
            return
        self._matrix = self._matrix[keep] if keep else np.zeros((0, self._dim), dtype=np.float32)
        self._ids = [self._ids[index] for index in keep]

    def persist(self) -> None:
        """保存为 .npy + ids.json。"""
        self._dir.mkdir(parents=True, exist_ok=True)
        np.save(self._dir / "vectors.npy", self._matrix)
        (self._dir / "ids.json").write_text(
            json.dumps({"dim": self._dim, "ids": self._ids}, ensure_ascii=False), encoding="utf-8"
        )

    def load(self) -> None:
        """从磁盘恢复。"""
        matrix_path = self._dir / "vectors.npy"
        ids_path = self._dir / "ids.json"
        if not matrix_path.exists() or not ids_path.exists():
            # 首次部署没有索引文件是正常情况，保持空索引即可
            return
        matrix = np.load(matrix_path)
        meta = json.loads(ids_path.read_text(encoding="utf-8"))
        ids = [int(item) for item in meta.get("ids", [])]
        if matrix.ndim != 2 or matrix.shape[0] != len(ids):
            # 文件与 id 数量不一致说明落盘被中断过，宁可丢弃也不能错位
            self._matrix = np.zeros((0, self._dim), dtype=np.float32)
            self._ids = []
            return
        self._matrix = matrix.astype(np.float32)
        self._ids = ids
        if self._matrix.shape[1] != self._dim:
            # 维度变了：清空等待重建，避免后续检索永远返回空
            self._matrix = np.zeros((0, self._dim), dtype=np.float32)
            self._ids = []

    def rebuild(self, ids: list[int], vectors: list[list[float]]) -> None:
        """重建矩阵。"""
        if not ids:
            self._matrix = np.zeros((0, self._dim), dtype=np.float32)
            self._ids = []
            return
        self._matrix = self._prepare(vectors)
        self._ids = [int(cid) for cid in ids]

    def count(self) -> int:
        """向量总数。"""
        return len(self._ids)

    def _as_matrix(self) -> np.ndarray:
        """内部使用：返回 (n, dim) 的 float32 矩阵。"""
        return self._matrix

    def _prepare(self, vectors: list[list[float]]) -> np.ndarray:
        """把 list[list[float]] 转成校验过维度的 float32 矩阵。"""
        matrix = np.asarray(vectors, dtype=np.float32)
        if matrix.ndim == 1:
            matrix = matrix.reshape(1, -1)
        if matrix.shape[1] != self._dim:
            raise ValueError(f"向量维度不符：期望 {self._dim}，实际 {matrix.shape[1]}")
        return matrix
