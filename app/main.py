# ── 文件说明 ────────────────────────────────────────────────
# 所在层：应用入口（创建 FastAPI 应用、挂路由、CORS、全局异常）
# 干什么：FastAPI 应用装配。
# ────────────────────────────────────────────────────────────
"""【入口】FastAPI 应用装配。

启动顺序：
1. 读取配置、初始化日志；
2. 创建 FastAPI 实例，挂载 /docs、/redoc、/openapi.json；
3. 配置 CORS（来源取自 config.app.cors_origins）；
4. 注册全局异常处理器；
5. 挂载 /api/v1 路由；
6. 注册启动/关闭钩子：预热容器、加载向量索引、关闭连接池。
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse

from app.api.deps import get_current_user
from app.core.config import get_config
from app.core.container import get_container_singleton, reset_container_singleton
from app.core.exceptions import register_exception_handlers
from app.core.logging import get_logger, setup_logging

logger = get_logger("main")


def create_app() -> FastAPI:
    """创建并返回配置完成的 FastAPI 应用实例。"""
    config = get_config()
    setup_logging(config)

    app = FastAPI(
        title="SE-QA 软件工程课程知识库问答系统（SE-QA Course Knowledge Base QA System）",
        description=(
            "本科《软件工程》课程作业：RAG 问答 + 引用溯源 + 知识图谱 + 学情测评"
            "（Course Project: RAG QA + Citation Traceability + Knowledge Graph + Assessment）。\n\n"
            "- 架构：应用层 / 服务层 / 模型层 / 数据层（Repository 模式）"
            "（Architecture: API / Service / Model / Repository layers）\n"
            "- 单机原型：FAISS-cpu + MySQL 8.0 + 本地 PDF，无 Docker、无 MinIO"
            "（Standalone prototype: FAISS-cpu + MySQL 8.0 + local PDF, no Docker / MinIO）"
        ),
        version=str(getattr(config.app, "version", "0.1.0")),
        # 文档入口显式声明，答辩时可直接打开
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
    )

    register_middlewares(app)
    register_exception_handlers(app)
    register_routers(app)
    register_lifecycle(app)
    return app


def register_middlewares(app: FastAPI) -> None:
    """注册 CORS、请求 trace_id、耗时统计等中间件。"""
    config = get_config()

    # CORS：allow_origins 从配置读；凭证模式与 "*" 不能共存，这里按需自动降级
    origins = [str(item) for item in getattr(config.app, "cors_origins", []) or []]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins or ["*"],
        allow_credentials="*" not in origins,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Trace-Id", "X-Process-Time"],
    )

    @app.middleware("http")
    async def _trace_middleware(
        request: Request, call_next: Callable[[Request], Awaitable]
    ) -> JSONResponse:
        """给每个请求打 trace_id 并记录耗时（慢请求单独 warn）。"""
        trace_id = request.headers.get("X-Trace-Id") or uuid.uuid4().hex[:16]
        request.state.trace_id = trace_id
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            # 异常交给全局 handler；这里只保证耗时与 trace 头也带上
            elapsed = int((time.perf_counter() - started) * 1000)
            logger.exception("请求异常 %s %s (%dms, trace=%s)", request.method, request.url.path, elapsed, trace_id)
            raise
        elapsed = int((time.perf_counter() - started) * 1000)
        response.headers["X-Trace-Id"] = trace_id
        response.headers["X-Process-Time"] = str(elapsed)
        if elapsed > 1000 and request.url.path.startswith("/api"):
            logger.warning("慢请求 %s %s %dms trace=%s", request.method, request.url.path, elapsed, trace_id)
        # 前端静态页面禁用浏览器缓存：改完 html/css/js 后刷新就能看到新界面，
        # 否则 Chrome 的启发式缓存会继续用旧文件（表现为“点了启动脚本还是老界面”）。
        if request.url.path.startswith("/ui"):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
            response.headers["Pragma"] = "no-cache"
            response.headers["Expires"] = "0"
        return response


def register_routers(app: FastAPI) -> None:
    """挂载 /api/v1 主路由、健康检查路由、前端静态页面。"""
    from pathlib import Path

    from fastapi import Depends
    from fastapi.responses import RedirectResponse
    from fastapi.staticfiles import StaticFiles

    from app.api.v1 import assessment, auth, chat, citations, documents, health, kg, knowledge, users

    api_v1 = "/api/v1"

    # 鉴权依赖挂在 router 级：路由函数签名里没有 user 参数，
    # get_current_user 会把结果写进 ContextVar，路由体内用 deps.current_user() 取
    auth_dep = [Depends(get_current_user)]

    app.include_router(health.router, prefix=api_v1)
    app.include_router(auth.router, prefix=api_v1)  # 注册/登录本身不能要求已登录
    app.include_router(chat.router, prefix=api_v1, dependencies=auth_dep)
    app.include_router(documents.router, prefix=api_v1, dependencies=auth_dep)
    app.include_router(knowledge.router, prefix=api_v1, dependencies=auth_dep)
    app.include_router(citations.router, prefix=api_v1, dependencies=auth_dep)
    app.include_router(kg.router, prefix=api_v1, dependencies=auth_dep)
    app.include_router(assessment.router, prefix=api_v1, dependencies=auth_dep)
    app.include_router(users.router, prefix=api_v1, dependencies=auth_dep)

    # 前端页面：app/static 下的纯静态文件（HTML + CSS + 原生 JS，无构建步骤）
    static_dir = Path(__file__).resolve().parent / "static"
    if static_dir.is_dir():
        app.mount("/ui", StaticFiles(directory=str(static_dir), html=True), name="ui")

    @app.get("/", include_in_schema=False)
    def _root() -> RedirectResponse:
        """根路径直接进前端登录页，避免访问 / 看到 JSON 以为没起来。"""
        return RedirectResponse(url="/ui/index.html")


def register_lifecycle(app: FastAPI) -> None:
    """注册 startup / shutdown 钩子。"""
    from contextlib import asynccontextmanager

    # 说明：FastAPI 新版本推荐 lifespan，但 on_event 仍然可用；
    # 这里两者不混用——只用 lifespan 之外的 on_event 会让 create_app 之后无法注册 lifespan，
    # 因此统一用 add_event_handler，兼容性好且不影响已有 create_app 调用方式。
    @app.on_event("startup")
    def _on_startup() -> None:
        """预热容器：装配仓库/服务、加载向量索引。"""
        container = get_container_singleton()
        logger.info(
            "应用启动 env=%s vector=%s llm=%s",
            get_config().app.env,
            getattr(container.vector_store, "backend_name", "?"),
            getattr(container.llm_provider, "model_name", "?"),
        )
        # 启动自检：数据库不可用只 warn，让人能打开 /docs 看错误而不是进程直接退出
        report = container.health_report()
        for item in report.get("dependencies", []):
            if not item.get("ok"):
                logger.warning("依赖不可用 %s: %s", item.get("name"), item.get("detail"))
        if report.get("status") != "ok":
            logger.warning("启动自检未全绿，可通过 /api/v1/health 查看细节")

    @app.on_event("shutdown")
    def _on_shutdown() -> None:
        """关闭容器：索引落盘 + 释放连接池。"""
        reset_container_singleton()
        logger.info("应用已关闭")


app = create_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=True)
