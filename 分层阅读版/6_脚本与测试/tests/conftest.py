# ── 文件说明 ────────────────────────────────────────────────
# 所在层：测试代码（单元测试 + 集成测试）
# 干什么：pytest 公共夹具。
# ────────────────────────────────────────────────────────────
"""pytest 公共夹具。

约定：
- 单元测试用 SQLite 内存库，不依赖本机 MySQL；
- 嵌入用 HashEmbeddingProvider，生成用 MockLLMProvider，全离线可跑。

注意：SQLite 只是"让仓库层的增删改查能跑起来"，它不支持 MySQL 的
FULLTEXT ... WITH PARSER ngram，因此 keyword_search 相关的用例要跳过
（见 tests/integration/test_repositories.py 里的 skipif）。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 让 security 模块能在测试里签发令牌（生产必须配真实密钥）
os.environ.setdefault("SEQA_ALLOW_INSECURE_KEY", "1")


@pytest.fixture()
def config():
    """返回一份测试用 AppConfig（内存库 + hash 向量 + mock 模型）。

    直接从项目的 config.yaml 派生：只替换数据库 URL 与几个会影响速度的项，
    这样测试不会因为配置类字段改名而"悄悄和线上不一致"。
    """
    import yaml

    from app.core.config import AppConfig

    yaml_path = ROOT / "config.yaml"
    data = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}

    data.setdefault("database", {})["url"] = "sqlite+pysqlite:///:memory:"
    data["database"]["echo"] = False
    data.setdefault("vector", {}).update({"backend": "numpy", "index_dir": "./.pytest_index"})
    data.setdefault("embedding", {}).update({"provider": "hash", "dim": 64})
    data.setdefault("llm", {}).update({"provider": "mock", "timeout": 6})
    data.setdefault("chunking", {}).update({"chunk_size": 200, "overlap": 40, "min_chunk_len": 20})
    data.setdefault("auth", {}).update({"enabled": False})
    data.setdefault("logging", {})["level"] = "WARNING"
    return AppConfig.model_validate(data)


@pytest.fixture()
def db_session(config):
    """返回 SQLite 内存会话，测试结束回滚。"""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.models.orm.base import Base

    # 导入所有实体，确保 create_all 能建出全部表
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

    engine = create_engine(config.database.url, future=True)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    session = factory()
    try:
        yield session
    finally:
        session.rollback()
        session.close()
        engine.dispose()


@pytest.fixture()
def fake_embedding():
    """返回 HashEmbeddingProvider(dim=64) 以便单测快速运行。"""
    from app.models.embedding.hash_embedding import HashEmbeddingProvider

    return HashEmbeddingProvider(dim=64)


@pytest.fixture()
def fake_llm():
    """返回 MockLLMProvider。"""
    from app.models.llm.mock_llm import MockLLMProvider

    return MockLLMProvider()


@pytest.fixture()
def client(config):
    """返回 TestClient（create_app 实现后启用）。

    这里按"每用例独立配置"重建应用：直接改全局单例配置会影响其它用例。
    """
    from fastapi.testclient import TestClient

    from app.core import config as config_module
    from app.core.container import reset_container_singleton
    from app.main import create_app

    original = config_module._CONFIG
    config_module._CONFIG = config
    reset_container_singleton()
    app = create_app()
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        config_module._CONFIG = original
        reset_container_singleton()


@pytest.fixture()
def sample_chunks():
    """返回 3 条示例切片（含页码与锚点）。"""
    from app.models.orm.chunk import Chunk
    from app.utils.anchor import build_anchor

    texts = [
        "黑盒测试不关心内部实现，只依据需求规格设计用例。",
        "等价类划分把输入域分成有效等价类与无效等价类。",
        "边界值分析关注取值范围的两端，是等价类划分的补充。",
    ]
    return [
        Chunk(
            document_id=1,
            knowledge_unit_id=index + 1,
            seq=index,
            content=text,
            char_count=len(text),
            page_no=index + 1,
            anchor=build_anchor(index + 1, 1, text),
            start_offset=0,
            end_offset=len(text),
            is_indexed=False,
        )
        for index, text in enumerate(texts)
    ]
