# ── 文件说明 ────────────────────────────────────────────────
# 所在层：模型层（接口出入参的 pydantic 模型）
# 干什么：健康检查 DTO。
# ────────────────────────────────────────────────────────────
"""【模型层-Schemas】健康检查 DTO。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class DependencyStatus(BaseModel):
    """单个依赖的连通状态。"""

    name: str
    ok: bool
    detail: str = ""
    latency_ms: int | None = None


class HealthOut(BaseModel):
    """整体健康报告。"""

    status: str = Field(default="ok", description="ok / degraded / down")
    version: str = "0.1.0"
    env: str = "dev"
    dependencies: list[DependencyStatus] = Field(default_factory=list)
    cache_hit_rate: float | None = None
    vector_count: int | None = None
