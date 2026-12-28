# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（文本转向量：哈希嵌入 / bge 嵌入）
# 干什么：bge-small-zh 语义向量（可选增强）。
# ────────────────────────────────────────────────────────────
"""【模型层-Embedding】bge-small-zh 语义向量（可选增强）。

启用条件：pip install sentence-transformers，config.embedding.provider = bge。
首次运行会下载约 400MB 模型，低配机器建议保持 hash。
"""

from __future__ import annotations

from app.models.embedding.base import EmbeddingProvider

# bge 官方推荐：查询侧加指令前缀、文档侧不加。两侧不一致会明显掉召回，
# 所以这里常量独立命名并在 embed_query 中统一使用，避免漏改。
_QUERY_INSTRUCTION = "为这个句子生成表示以用于检索相关文章："
_BGE_SMALL_DIM = 512


class BGEChineseEmbeddingProvider(EmbeddingProvider):
    """基于 sentence-transformers 的中文嵌入。"""

    def __init__(self, model_name: str = "BAAI/bge-small-zh-v1.5", device: str = "cpu") -> None:
        """延迟加载模型（首次调用 embed 时才载入，避免启动变慢）。"""
        self._model_name = model_name
        self._device = device
        self._model: object | None = None
        # 真实维度在模型加载后才知道，bge-small-zh 为 512；
        # 在加载前先按约定值返回，保证容器 build 阶段能拿到维度去建索引
        self._dim = _BGE_SMALL_DIM
        self._batch_size = 16

    @property
    def dim(self) -> int:
        """向量维度（bge-small-zh 为 512）。"""
        return self._dim

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """批量编码，内部按 batch_size 切块。"""
        if not texts:
            return []
        model = self._load()
        vectors: list[list[float]] = []
        # 分批前向：一次性喂太多文本在小内存机器上容易 OOM
        for start in range(0, len(texts), self._batch_size):
            batch = texts[start : start + self._batch_size]
            encoded = model.encode(
                batch,
                normalize_embeddings=True,  # 与 VectorStore 的内积口径对齐
                convert_to_numpy=True,
                show_progress_bar=False,
            )
            vectors.extend([list(map(float, row)) for row in encoded])
        return vectors

    def embed_query(self, text: str) -> list[float]:
        """查询编码，按 bge 约定加检索指令前缀。"""
        prepared = f"{_QUERY_INSTRUCTION}{text or ''}"
        return self.embed_texts([prepared])[0]

    def health_check(self) -> bool:
        """模型可加载即视为可用。"""
        try:
            model = self._load()
            # 真正编码一次，能发现显存/内存不足这类「能 import 不能跑」的问题
            return len(model.encode(["测试"], normalize_embeddings=True).tolist()[0]) == self._dim
        except Exception:
            return False

    def _load(self) -> object:
        """首次调用时加载 sentence-transformers 模型。"""
        if self._model is not None:
            return self._model
        from sentence_transformers import SentenceTransformer  # 可选依赖，延迟导入

        self._model = SentenceTransformer(self._model_name, device=self._device)
        # 以模型实际维度为准修正（机型不同可能带了投影层），并回写缓存
        actual = int(self._model.get_sentence_embedding_dimension())
        if actual != self._dim:
            self._dim = actual
        return self._model
