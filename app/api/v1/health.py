# ── 文件说明 ────────────────────────────────────────────────
# 所在层：应用层（controller 路由）：只做参数校验、调 service、包装返回值
# 干什么：健康检查与依赖自检。
# ────────────────────────────────────────────────────────────
"""【应用层】健康检查与依赖自检。

/health 面向人（看细节），/ready 面向探针（只看能不能用），
/metrics 输出问答与检索的运行时指标（进程内计数，重启归零）。
"""

from __future__ import annotations

import time

from fastapi import APIRouter

from app.api.deps import get_container
from app.core.logging import get_logger
from app.models.schemas.health import DependencyStatus, HealthOut

router = APIRouter(prefix="/health", tags=["系统（System）"])
logger = get_logger("api.health")

# 进程启动时间：用于报告 uptime（重启即可判断是否刚部署过）
_STARTED_AT = time.time()


@router.get("", response_model=HealthOut, summary="健康检查（Health Check）")
def health() -> HealthOut:
    """返回服务版本、环境与各依赖连通状态。"""
    container = get_container()
    config = container.config
    report = container.health_report()

    return HealthOut(
        status=str(report.get("status", "ok")),
        version=str(getattr(config.app, "version", "0.1.0")),
        env=str(getattr(config.app, "env", "dev")),
        dependencies=[DependencyStatus(**item) for item in report.get("dependencies", [])],
        cache_hit_rate=report.get("cache_hit_rate"),
        vector_count=report.get("vector_count"),
    )


@router.get("/ready", response_model=HealthOut, summary="就绪探针（Readiness Probe）")
def ready() -> HealthOut:
    """就绪探针：MySQL / 向量索引 / 模型均可用才返回 ok。"""
    container = get_container()
    config = container.config
    report = container.health_report()

    # 与 /health 的区别：数据库不可用直接 down，向量为空只降级（冷启动是合法的）
    dependencies = report.get("dependencies", [])
    mysql_ok = any(item.get("name") == "mysql" and item.get("ok") for item in dependencies)
    if not mysql_ok:
        status = "down"
    elif report.get("status") != "ok":
        status = "degraded"
    else:
        status = "ok"

    return HealthOut(
        status=status,
        version=str(getattr(config.app, "version", "0.1.0")),
        env=str(getattr(config.app, "env", "dev")),
        dependencies=[DependencyStatus(**item) for item in dependencies],
        cache_hit_rate=report.get("cache_hit_rate"),
        vector_count=report.get("vector_count"),
    )


@router.get("/metrics", summary="关键指标（Key Metrics）")
def metrics() -> dict:
    """返回问答 P95、检索命中率、缓存命中率、向量数量。"""
    container = get_container()
    payload: dict = {"uptime_sec": int(time.time() - _STARTED_AT)}

    # 向量数量：索引异常也不该让 metrics 500
    try:
        payload["vector_count"] = int(container.vector_repo().count())
    except Exception as exc:
        payload["vector_count"] = None
        payload["vector_error"] = str(exc)[:200]

    # 缓存命中率（memory 后端有 stats，redis 交由运维侧看 INFO）
    cache = container.cache
    if hasattr(cache, "stats"):
        try:
            payload["cache"] = cache.stats()
        except Exception as exc:
            payload["cache"] = {"error": str(exc)[:200]}
    else:
        payload["cache"] = {"backend": getattr(cache, "backend_name", "unknown")}

    # 问答侧指标由 ChatService 的进程内计数器提供，但当前没有全局实例（服务按请求构造），
    # 因此这里只报「已知可得」的指标；P95 时延需要接 Prometheus/日志聚合，属生产项。
    payload["answer_p95_ms"] = None
    payload["retrieval_hit_rate"] = None
    return payload
