# ── 文件说明 ────────────────────────────────────────────────
# 所在层：应用层（controller 路由）：只做参数校验、调 service、包装返回值
# 干什么：路由汇总：统一挂载到 /api/v1。
# ────────────────────────────────────────────────────────────
"""【应用层-v1】路由汇总：统一挂载到 /api/v1。

TODO(M0)：create_app 时把 api_router 以 prefix="/api/v1" 挂到 app 上。
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import assessment, auth, chat, citations, documents, health, kg, knowledge

api_router = APIRouter()

# TODO(M0)：逐个 include_router，实现阶段放开
# api_router.include_router(health.router)
# api_router.include_router(auth.router)
# api_router.include_router(documents.router)
# api_router.include_router(knowledge.router)
# api_router.include_router(chat.router)
# api_router.include_router(citations.router)
# api_router.include_router(kg.router)
# api_router.include_router(assessment.router)
