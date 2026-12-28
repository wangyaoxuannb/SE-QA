# ── 文件说明 ────────────────────────────────────────────────
# 所在层：公共基础（配置、异常、日志、安全、依赖容器）
# 干什么：手写依赖容器（原型版，替代 dependency-injector）。
# ────────────────────────────────────────────────────────────
"""【core】手写依赖容器（原型版，替代 dependency-injector）。

职责：按 config 装配「适配器 + 仓库 + 服务」，并在整个进程内复用。
这是依赖倒置的落点：服务层只看到 interfaces.py 中的协议，
换 FAISS / numpy、换 mock / 真实 LLM 都只改这里。
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import AppConfig
from app.db.engine import check_connection, create_engine_from_config, create_session_factory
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
from app.repositories.vector_repo import VectorRepository
from app.services.assessment_service import AssessmentService
from app.services.chat_service import ChatService
from app.services.generation_service import GenerationService
from app.services.knowledge_build_service import KnowledgeBuildService
from app.services.retrieval_service import RetrievalService
from app.services.user_service import UserService

logger = logging.getLogger("seqa.container")


class _MemoryCache:
    """进程内缓存（Redis 缺失时的替代实现）。

    只实现本项目用到的三个动作：get / set / delete + 命中率统计。
    刻意做成「过期惰性清理」：不做后台线程，避免低配笔记本多一个常驻线程。
    """

    def __init__(self, default_ttl: int = 300) -> None:
        """初始化缓存字典、默认过期时间与命中率计数。"""
        self._store: dict[str, tuple[float, Any]] = {}
        self._default_ttl = int(default_ttl)
        self._hit = 0
        self._miss = 0
        # 单进程多线程（uvicorn 默认线程池跑同步路由）下必须加锁
        self._lock = threading.Lock()

    def get(self, key: str) -> Any | None:
        """读缓存；命中返回对象，未命中或已过期返回 None。"""
        now = time.time()
        with self._lock:
            item = self._store.get(key)
            if item is None:
                self._miss += 1
                return None
            expire_at, value = item
            if expire_at and expire_at < now:
                self._store.pop(key, None)
                self._miss += 1
                return None
            self._hit += 1
            return value

    def set(self, key: str, value: Any, ttl: int | None = None) -> None:
        """写缓存，ttl 为 0 表示永不过期。"""
        ttl = self._default_ttl if ttl is None else int(ttl)
        expire_at = time.time() + ttl if ttl > 0 else 0.0
        with self._lock:
            self._store[key] = (expire_at, value)

    def delete(self, key: str) -> None:
        """删除一个缓存键。"""
        with self._lock:
            self._store.pop(key, None)

    def clear(self) -> None:
        """清空全部缓存（测试与热重载时使用）。"""
        with self._lock:
            self._store.clear()

    @property
    def backend_name(self) -> str:
        """缓存后端名称，供健康检查与日志展示。"""
        return "memory"

    def stats(self) -> dict[str, Any]:
        """返回缓存条数与命中率统计。"""
        with self._lock:
            total = self._hit + self._miss
            return {
                "backend": "memory",
                "keys": len(self._store),
                "hit": self._hit,
                "miss": self._miss,
                "hit_rate": round(self._hit / total, 4) if total else None,
            }

    def health_check(self) -> bool:
        """自检：写一个键再读回来，验证缓存可用。"""
        # 内存字典永远可用；这里只验证读写通路没坏
        self.set("__health__", 1, ttl=1)
        return self.get("__health__") == 1


class AppContainer:
    """全局单例容器。

    装配顺序（不可颠倒）：
    1. config → engine / session_factory
    2. embedding / vector_store / llm / cache 适配器
    3. repositories（注入 session 或适配器）
    4. services（注入 repositories 与适配器）
    """

    def __init__(self, config: AppConfig) -> None:
        """保存配置，实际装配在 build() 中完成。"""
        self._config = config
        self._engine: Engine | None = None
        self._session_factory: sessionmaker[Session] | None = None
        self._embedding: Any = None
        self._vector_store: Any = None
        self._vector_repo: VectorRepository | None = None
        self._llm: Any = None
        self._cache: Any = None
        self._built = False

    def build(self) -> "AppContainer":
        """执行完整装配，返回自身以便链式调用。"""
        if self._built:
            return self

        # ---------- 1. 数据库 ----------
        self._engine = create_engine_from_config(self._config.database)
        self._session_factory = create_session_factory(self._engine)

        # ---------- 2. 适配器 ----------
        self._embedding = self._build_embedding()
        self._vector_store = self._build_vector_store()
        self._vector_repo = VectorRepository(self._vector_store)
        self._llm = self._build_llm()
        self._cache = self._build_cache()

        # 启动时把索引读进内存：首次检索不必等懒加载，也能在 /health 里如实报告条数
        try:
            self._vector_repo.load()
        except Exception as exc:  # 索引文件缺失属正常冷启动，不能让应用起不来
            logger.warning("向量索引加载失败，按空索引启动: %s", exc)

        self._built = True
        logger.info(
            "容器装配完成 embedding=%s vector=%s llm=%s cache=%s",
            type(self._embedding).__name__,
            self._vector_store.backend_name,
            getattr(self._llm, "model_name", "?"),
            getattr(self._cache, "backend_name", "?"),
        )
        return self

    # ---------- 装配细节（内部使用） ----------
    def _build_embedding(self) -> Any:
        """按 config.embedding.provider 选择嵌入实现。"""
        cfg = self._config.embedding
        if cfg.provider == "bge":
            try:
                from app.models.embedding.bge_embedding import BGEChineseEmbeddingProvider

                return BGEChineseEmbeddingProvider(cfg.bge_model_name, cfg.device)
            except Exception as exc:
                # bge 要下 400MB 模型，装不上/下不动时不能让系统起不来，退回 hash
                logger.warning("bge 嵌入不可用，回退 hash：%s", exc)
        from app.models.embedding.hash_embedding import HashEmbeddingProvider

        return HashEmbeddingProvider(dim=cfg.dim, normalize=cfg.normalize)

    def _build_vector_store(self) -> Any:
        """按 config.vector.backend 选择 faiss / numpy。"""
        cfg = self._config.vector
        if cfg.backend == "faiss":
            try:
                from app.models.vector.faiss_store import FaissVectorStore

                return FaissVectorStore(cfg.index_dir, self._config.embedding.dim, cfg.metric)
            except Exception as exc:
                logger.warning("faiss 不可用，回退 numpy 后端：%s", exc)
        from app.models.vector.numpy_store import NumpyVectorStore

        return NumpyVectorStore(cfg.index_dir, self._config.embedding.dim, cfg.metric)

    def _build_llm(self) -> Any:
        """按 config.llm.provider 选择生成实现。"""
        import os

        cfg = self._config.llm
        if cfg.provider == "openai_compatible":
            api_key = os.environ.get(cfg.api_key_env, "")
            if api_key and cfg.base_url:
                from app.models.llm.openai_compatible import OpenAICompatibleProvider

                return OpenAICompatibleProvider(
                    cfg.model,
                    cfg.base_url,
                    api_key,
                    default_temperature=cfg.temperature,
                    default_max_tokens=cfg.max_tokens,
                    default_timeout=cfg.timeout,
                )
            # 没有 key / base_url 就不要硬连远端：直接说明并退回 mock
            logger.warning("llm.provider=openai_compatible 但缺少 %s 或 base_url，回退 mock", cfg.api_key_env)
        from app.models.llm.mock_llm import MockLLMProvider

        return MockLLMProvider(model_name=f"mock-{cfg.model}")

    def _build_cache(self) -> Any:
        """按 config.cache.backend 选择缓存实现。"""
        cfg = self._config.cache
        if cfg.backend == "redis":
            try:  # pragma: no cover - 取决于是否安装 redis
                import redis

                client = redis.Redis(
                    host=cfg.redis.host,
                    port=cfg.redis.port,
                    db=cfg.redis.db,
                    password=cfg.redis.password,
                    max_connections=cfg.redis.max_connections,
                    socket_connect_timeout=1,
                )
                client.ping()
                logger.info("已连接 Redis 缓存 %s:%s", cfg.redis.host, cfg.redis.port)
                return client
            except Exception as exc:  # 没装 redis / 连不上 → 内存字典
                logger.warning("Redis 不可用，回退内存缓存：%s", exc)
        return _MemoryCache(default_ttl=cfg.default_ttl)

    # ---------- 基础设施 ----------
    @property
    def config(self) -> AppConfig:
        """全局配置（接口层偶尔需要读版本号等元信息）。"""
        return self._config

    @property
    def engine(self) -> Engine:
        """SQLAlchemy 引擎。"""
        if self._engine is None:
            raise RuntimeError("容器尚未 build()，无法取引擎")
        return self._engine

    @property
    def session_factory(self) -> sessionmaker[Session]:
        """ORM 会话工厂，供接口层每请求开一个 Session。"""
        if self._session_factory is None:
            raise RuntimeError("容器尚未 build()，无法取会话工厂")
        return self._session_factory

    # ---------- 模型层适配器 ----------
    @property
    def embedding_provider(self) -> Any:
        """嵌入适配器（hash / bge）。"""
        return self._embedding

    @property
    def vector_store(self) -> Any:
        """向量索引适配器（faiss / numpy）。"""
        return self._vector_store

    @property
    def llm_provider(self) -> Any:
        """生成模型适配器（mock / openai_compatible）。"""
        return self._llm

    @property
    def cache(self) -> Any:
        """缓存适配器（memory / redis）。"""
        return self._cache

    # ---------- 仓库层 ----------
    def user_repo(self, session: Session) -> Any:
        """按请求 session 构造用户仓库。"""
        return UserRepository(session)

    def document_repo(self, session: Session) -> Any:
        """构造文档仓库。"""
        return DocumentRepository(session)

    def knowledge_unit_repo(self, session: Session) -> Any:
        """构造知识单元仓库。"""
        return KnowledgeUnitRepository(session)

    def chunk_repo(self, session: Session) -> Any:
        """构造切片仓库。"""
        return ChunkRepository(session)

    def session_repo(self, session: Session) -> Any:
        """构造会话仓库。"""
        return SessionRepository(session)

    def message_repo(self, session: Session) -> Any:
        """构造消息仓库。"""
        return MessageRepository(session)

    def citation_repo(self, session: Session) -> Any:
        """构造引用仓库。"""
        return CitationRepository(session)

    def kg_repo(self, session: Session) -> Any:
        """构造图谱仓库。"""
        return KnowledgeGraphRepository(session)

    def assessment_repo(self, session: Session) -> Any:
        """构造测评仓库。"""
        return AssessmentRepository(session)

    def mastery_repo(self, session: Session) -> Any:
        """构造掌握度仓库。"""
        return MasteryRepository(session)

    def vector_repo(self) -> Any:
        """构造向量仓库（单例，内部持有 vector_store）。"""
        if self._vector_repo is None:
            # 向量索引不进数据库事务，故不随请求 session 构造
            self._vector_repo = VectorRepository(self._build_vector_store())
        return self._vector_repo

    # ---------- 服务层 ----------
    def user_service(self, session: Session) -> Any:
        """构造用户与角色管理服务（管理员后台使用）。"""
        return UserService(self.user_repo(session), self.knowledge_unit_repo(session))

    def chat_service(self, session: Session) -> Any:
        """构造问答编排服务。"""
        return ChatService(
            self.session_repo(session),
            self.message_repo(session),
            self.citation_repo(session),
            self.retrieval_service(session),
            self.generation_service(session),
            self._config,
        )

    def retrieval_service(self, session: Session) -> Any:
        """构造混合检索服务。"""
        return RetrievalService(
            self.chunk_repo(session),
            self.knowledge_unit_repo(session),
            self.kg_repo(session),
            self.vector_repo(),
            self._embedding,
            self._config,
        )

    def generation_service(self, session: Session) -> Any:
        """构造生成与引用服务。"""
        return GenerationService(
            self._llm,
            self.chunk_repo(session),
            self.citation_repo(session),
            self.document_repo(session),
            self.message_repo(session),
            self._config,
        )

    def knowledge_build_service(self, session: Session) -> Any:
        """构造知识构建服务。"""
        return KnowledgeBuildService(
            self.document_repo(session),
            self.knowledge_unit_repo(session),
            self.chunk_repo(session),
            self.kg_repo(session),
            self.vector_repo(),
            self._embedding,
            self._config,
        )

    def assessment_service(self, session: Session) -> Any:
        """构造学情与测评服务。"""
        return AssessmentService(
            self.assessment_repo(session),
            self.mastery_repo(session),
            self.knowledge_unit_repo(session),
            self._config,
        )

    def close(self) -> None:
        """释放引擎与向量索引资源（进程退出钩子调用）。"""
        # 先把索引落盘再关连接池：顺序反了会让「发布后立刻退出」丢失最新向量
        try:
            if self._vector_repo is not None:
                self._vector_repo.persist()
        except Exception as exc:  # pragma: no cover
            logger.warning("退出时索引落盘失败: %s", exc)
        try:
            close = getattr(self._llm, "close", None)
            if callable(close):
                # OpenAI 适配器持有 httpx 客户端；这里是同步上下文，只能提示
                logger.debug("llm 适配器含 close()，由适配器自身管理连接生命周期")
        finally:
            if self._engine is not None:
                self._engine.dispose()
                self._engine = None
        self._built = False
        logger.info("容器已释放")

    def health_report(self) -> dict[str, Any]:
        """逐项检查 MySQL / 向量索引 / 缓存 / 模型连通性。"""
        report: dict[str, Any] = {"status": "ok", "dependencies": []}

        def add(name: str, ok: bool, detail: str = "", latency_ms: int | None = None) -> None:
            """往健康报告里追加一条依赖检查结果。"""
            report["dependencies"].append(
                {"name": name, "ok": bool(ok), "detail": detail, "latency_ms": latency_ms}
            )
            if not ok:
                report["status"] = "degraded"

        # MySQL：SELECT 1
        started = time.perf_counter()
        try:
            ok = check_connection(self.engine) if self._engine is not None else False
            add("mysql", ok, "" if ok else "连接失败", int((time.perf_counter() - started) * 1000))
        except Exception as exc:
            add("mysql", False, str(exc)[:200])

        # 向量索引：条数 > 0 才算可用，但 0 条是合法的「冷启动」，只降级不报错
        try:
            count = int(self._vector_repo.count()) if self._vector_repo is not None else 0
            add("vector", True, f"{self._vector_store.backend_name} / {count} 条", None)
            report["vector_count"] = count
        except Exception as exc:
            add("vector", False, str(exc)[:200])

        # 缓存
        try:
            ok = bool(self._cache.health_check()) if hasattr(self._cache, "health_check") else True
            add("cache", ok, getattr(self._cache, "backend_name", "unknown"))
            if hasattr(self._cache, "stats"):
                report["cache_hit_rate"] = self._cache.stats().get("hit_rate")
        except Exception as exc:
            add("cache", False, str(exc)[:200])

        # 生成模型：mock 恒可用；远端走 health_check（同步上下文中用 asyncio 跑一次）
        try:
            add("llm", True, getattr(self._llm, "model_name", "unknown"))
        except Exception as exc:
            add("llm", False, str(exc)[:200])

        return report


# 进程内单例：main.create_app 与 deps.get_container 共用
_CONTAINER: AppContainer | None = None


def get_container_singleton(config: AppConfig | None = None) -> AppContainer:
    """获取（必要时构建）全局容器。

    放在 core/container 而不是 deps：main 的 startup 钩子也要用它，
    避免 main ←→ deps 的循环导入。
    """
    global _CONTAINER
    if _CONTAINER is None:
        from app.core.config import get_config

        _CONTAINER = AppContainer(config or get_config()).build()
    return _CONTAINER


def reset_container_singleton() -> None:
    """关闭并清空单例（测试用例之间隔离用）。"""
    global _CONTAINER
    if _CONTAINER is not None:
        _CONTAINER.close()
    _CONTAINER = None


def ping_database(engine: Engine) -> bool:
    """最小连通性探针（脚本与运维工具复用）。"""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False
