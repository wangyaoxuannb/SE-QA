# ── 文件说明 ────────────────────────────────────────────────
# 所在层：公共基础（配置、异常、日志、安全、依赖容器）
# 干什么：配置读取模块。
# ────────────────────────────────────────────────────────────
"""【core】配置读取模块。

职责：
1. 读取 config.yaml（唯一配置源）；
2. 支持 ${ENV_VAR} 占位替换与环境变量覆盖（SEQA__PATH__TO__KEY）；
3. 用 pydantic 做类型校验，缺项即启动失败，避免运行期才发现配置错。

本模块不依赖任何业务代码，被 container 与 main 调用。
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, ValidationError

from app.core.exceptions import ConfigError

# 环境变量覆盖前缀：SEQA__RETRIEVAL__TAU=0.7 → retrieval.tau
_ENV_PREFIX = "SEQA__"
# ${VAR} 与 ${VAR:-default} 两种占位写法都支持
_PLACEHOLDER = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")

# 全局单例：容器与依赖注入都读它，避免每个请求都解析 YAML
_CONFIG: AppConfig | None = None


class AppSection(BaseModel):
    """应用元信息。"""

    name: str = "SE-QA"
    env: Literal["dev", "demo", "prod"] = "dev"
    debug: bool = True
    version: str = "0.1.0"
    cors_origins: list[str] = Field(default_factory=list)


class ServerSection(BaseModel):
    """HTTP 服务参数。"""

    host: str = "127.0.0.1"
    port: int = 8000
    reload: bool = True
    request_timeout: int = 60


class DatabaseSection(BaseModel):
    """MySQL 连接参数（原型只连单实例）。"""

    url: str
    echo: bool = False
    pool_size: int = 5
    max_overflow: int = 5
    pool_recycle: int = 3600
    pool_pre_ping: bool = True


class PDFSection(BaseModel):
    """PDF 存储与上传限制（原型：本地磁盘，替代 MinIO）。"""

    storage_dir: str = "./data/pdfs"
    max_size_mb: int = 50
    allow_ext: list[str] = Field(default_factory=lambda: [".pdf"])
    sync_page_limit: int = 50


class ChunkingSection(BaseModel):
    """切片策略参数。"""

    chunk_size: int = 500
    overlap: int = 80
    min_chunk_len: int = 60
    split_separators: list[str] = Field(default_factory=list)


class EmbeddingSection(BaseModel):
    """嵌入模型参数。"""

    provider: Literal["hash", "bge"] = "hash"
    dim: int = 512
    batch_size: int = 32
    normalize: bool = True
    bge_model_name: str = "BAAI/bge-small-zh-v1.5"
    device: str = "cpu"


class VectorSection(BaseModel):
    """向量索引参数（faiss / numpy 双后端）。"""

    backend: Literal["faiss", "numpy"] = "faiss"
    index_dir: str = "./data/index"
    index_type: str = "flat_ip"
    metric: str = "cosine"
    top_k: int = 8
    min_score: float = 0.15


class RetrievalSection(BaseModel):
    """检索与融合参数（对齐设计说明书 3.3/3.4 节）。"""

    mode: Literal["vector", "keyword", "hybrid"] = "hybrid"
    keyword_top_k: int = 20
    vector_top_k: int = 20
    graph_top_k: int = 20
    fusion: Literal["rrf", "weighted"] = "rrf"
    rrf_k: int = 60
    weight_vector: float = 0.6
    weight_keyword: float = 0.4
    rerank_top_n: int = 5
    candidate_limit: int = 50
    tau: float = 0.62
    min_relevant_count: int = 2
    max_context_chars: int = 3000
    dedup_iou_threshold: float = 0.8


class LLMSection(BaseModel):
    """生成模型参数。"""

    provider: Literal["mock", "openai_compatible"] = "mock"
    model: str = "doubao-seed-1.6"
    base_url: str = ""
    api_key_env: str = "LLM_API_KEY"
    temperature: float = 0.2
    max_tokens: int = 1024
    max_answer_chars: int = 500
    timeout: int = 6


class SessionSection(BaseModel):
    """会话与上下文窗口参数。"""

    max_history_turns: int = 3
    max_context_chars: int = 2000
    max_turns_per_session: int = 20
    max_sessions_per_user: int = 100


class RedisSection(BaseModel):
    """可选的 Redis 连接参数。"""

    host: str = "127.0.0.1"
    port: int = 6379
    db: int = 0
    password: str | None = None
    max_connections: int = 10


class CacheSection(BaseModel):
    """缓存参数：默认内存字典，有 Redis 时切换。"""

    backend: Literal["memory", "redis"] = "memory"
    default_ttl: int = 300
    redis: RedisSection = Field(default_factory=RedisSection)


class KGSection(BaseModel):
    """知识图谱参数（MySQL 两表模拟）。"""

    enabled: bool = True
    build_mode: Literal["rule", "llm"] = "rule"
    max_hops: int = 2
    max_nodes_per_query: int = 50


class AuthSection(BaseModel):
    """鉴权参数。"""

    enabled: bool = True
    secret_key_env: str = "JWT_SECRET"
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 480
    allow_register: bool = True


class LoggingSection(BaseModel):
    """日志参数。"""

    level: str = "INFO"
    dir: str = "./data/logs"
    json_format: bool = False
    slow_query_ms: int = 1000
    mask_sensitive: bool = True


class AppConfig(BaseModel):
    """全量配置聚合对象，装配期一次性校验。"""

    app: AppSection = Field(default_factory=AppSection)
    server: ServerSection = Field(default_factory=ServerSection)
    database: DatabaseSection
    pdf: PDFSection = Field(default_factory=PDFSection)
    chunking: ChunkingSection = Field(default_factory=ChunkingSection)
    embedding: EmbeddingSection = Field(default_factory=EmbeddingSection)
    vector: VectorSection = Field(default_factory=VectorSection)
    retrieval: RetrievalSection = Field(default_factory=RetrievalSection)
    llm: LLMSection = Field(default_factory=LLMSection)
    session: SessionSection = Field(default_factory=SessionSection)
    cache: CacheSection = Field(default_factory=CacheSection)
    kg: KGSection = Field(default_factory=KGSection)
    auth: AuthSection = Field(default_factory=AuthSection)
    logging: LoggingSection = Field(default_factory=LoggingSection)


def _project_root() -> Path:
    """项目根目录（app/core/config.py 往上两级）。"""
    return Path(__file__).resolve().parents[2]


_DOTENV_LOADED = False


def _load_dotenv() -> None:
    """把项目根目录 .env 里的键值写进环境变量（已有变量不覆盖，只读一次）。

    为什么需要：课程作业没有配置中心，学生最容易漏设 JWT_SECRET、LLM_API_KEY，
    结果一登录就 401。这里读一个 .env 文件即可，不必额外安装 python-dotenv。
    """
    global _DOTENV_LOADED
    if _DOTENV_LOADED:
        return
    _DOTENV_LOADED = True

    env_file = _project_root() / ".env"
    if not env_file.exists():
        return
    try:
        lines = env_file.read_text(encoding="utf-8").splitlines()
    except OSError:
        return

    for line in lines:
        line = line.strip()
        # 跳过空行、注释行和不含等号的脏行
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def load_config(path: str | Path | None = None) -> AppConfig:
    """加载并校验配置。

    :param path: yaml 路径，默认取项目根目录 config.yaml
    :return: 校验通过的 AppConfig
    :raises ConfigError: 文件缺失或字段非法
    """
    _load_dotenv()  # 先补 .env，后面占位替换和环境覆盖才能读到值
    config_path = Path(path) if path else _project_root() / "config.yaml"
    if not config_path.exists():
        raise ConfigError(f"配置文件不存在: {config_path}")

    try:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"配置文件读取失败: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError("config.yaml 顶层必须是映射（key: value）")

    # 先做占位替换，再做环境变量覆盖：顺序不能反，
    # 否则 SEQA__DATABASE__URL 会被 yaml 里的 ${MYSQL_URL} 覆盖回去
    raw = _resolve_env_placeholders(raw)
    raw = _apply_env_overrides(raw)

    try:
        return AppConfig.model_validate(raw)
    except ValidationError as exc:
        # 只取前 5 条，避免启动日志被几十行校验错误刷满
        problems = "; ".join(
            f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in exc.errors()[:5]
        )
        raise ConfigError(f"配置校验失败 -> {problems}") from exc


def get_config() -> AppConfig:
    """获取全局单例配置（首次调用触发 load_config）。"""
    global _CONFIG
    if _CONFIG is None:
        _CONFIG = load_config()
    return _CONFIG


def reload_config() -> AppConfig:
    """热重载配置，仅在 dev 环境使用。"""
    global _CONFIG
    if _CONFIG is not None and _CONFIG.app.env == "prod":
        # 生产环境热重载会让「配置即事实」失效，必须走发布流程
        raise ConfigError("生产环境不允许热重载配置")
    _CONFIG = load_config()
    return _CONFIG


def _resolve_env_placeholders(raw: dict) -> dict:
    """把 yaml 中的 ${VAR} 占位替换为环境变量值。"""
    env = os.environ

    def walk(node: Any) -> Any:
        """递归遍历配置树，逐层替换 ${VAR} 占位。"""
        if isinstance(node, dict):
            return {key: walk(value) for key, value in node.items()}
        if isinstance(node, list):
            return [walk(item) for item in node]
        if isinstance(node, str):
            # ${VAR:-default} 支持默认值；未设置且无默认值时保留原样，
            # 让 pydantic 校验阶段报出「字段非法」而不是静默变成空串
            def repl(match: re.Match[str]) -> str:
                """单个占位符的替换逻辑：有环境变量就用，否则用默认值。"""
                name, default = match.group(1), match.group(2)
                value = env.get(name)
                if value is not None:
                    return value
                return default if default is not None else match.group(0)

            return _PLACEHOLDER.sub(repl, node)
        return node

    return walk(raw)


def _apply_env_overrides(raw: dict) -> dict:
    """应用 SEQA__A__B=v 形式的环境变量覆盖。"""
    result = dict(raw)
    for key, value in os.environ.items():
        if not key.startswith(_ENV_PREFIX):
            continue
        path = [part.lower() for part in key[len(_ENV_PREFIX) :].split("__") if part]
        if not path:
            continue
        cursor: dict = result
        for part in path[:-1]:
            # 中间层不存在则创建，避免覆盖时必须先在 yaml 里写全层级
            nxt = cursor.get(part)
            if not isinstance(nxt, dict):
                nxt = {}
                cursor[part] = nxt
            cursor = nxt
        cursor[path[-1]] = _coerce(value)
    return result


def _coerce(value: str) -> Any:
    """把环境变量字符串转成 yaml 风格的类型（bool/int/float/list）。"""
    lowered = value.strip().lower()
    if lowered in ("true", "yes", "on"):
        return True
    if lowered in ("false", "no", "off"):
        return False
    if lowered in ("null", "none", "~", ""):
        return None
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        pass
    if value.startswith("[") or value.startswith("{"):
        try:
            return yaml.safe_load(value)
        except yaml.YAMLError:
            return value
    return value
