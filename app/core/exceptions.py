# ── 文件说明 ────────────────────────────────────────────────
# 所在层：公共基础（配置、异常、日志、安全、依赖容器）
# 干什么：异常定义与全局异常处理器。
# ────────────────────────────────────────────────────────────
"""【core】异常定义与全局异常处理器。

约定：
- 业务异常统一继承 AppError，携带 code / http_status / detail；
- 接口层不写 try/except，全部由全局处理器兜底；
- 降级不是异常（降级由服务层返回带 degraded 标记的结果）。
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)


class AppError(Exception):
    """所有业务异常的基类。"""

    code: str = "APP_ERROR"
    http_status: int = 500
    message: str = "服务内部错误（Internal server error）"

    def __init__(self, message: str | None = None, *, detail: dict[str, Any] | None = None) -> None:
        """构造异常，允许覆盖默认文案并附带结构化细节。"""
        # 文案优先用调用方传入的，其次用类上的默认值；
        # 同时写进 Exception.args，方便 repr / 日志里看到原因
        self.message = message or self.__class__.message
        self.detail = detail or {}
        super().__init__(self.message)

    def to_dict(self) -> dict[str, Any]:
        """转换为统一错误响应体。"""
        # trace_id 由中间件塞进 detail，这里不再单独生成：
        # 处理器拿不到请求对象，只能依赖中间件预先写入
        return {
            "code": self.code,
            "http_status": self.http_status,
            "message": self.message,
            "detail": dict(self.detail),
            "trace_id": self.detail.get("trace_id"),
        }


class ConfigError(AppError):
    """配置缺失或非法。"""

    code = "CONFIG_ERROR"
    http_status = 500
    message = "配置缺失或非法（Missing or invalid configuration）"


class NotFoundError(AppError):
    """资源不存在。"""

    code = "NOT_FOUND"
    http_status = 404
    message = "资源不存在（Resource not found）"


class ConflictError(AppError):
    """唯一键冲突，如重复上传同一份课件。"""

    code = "CONFLICT"
    http_status = 409
    message = "资源冲突（可能已存在）（Conflict: resource may already exist）"


class PermissionDeniedError(AppError):
    """角色权限不足。"""

    code = "FORBIDDEN"
    http_status = 403
    message = "权限不足（Permission denied）"


class UnauthorizedError(AppError):
    """未登录或 token 失效。"""

    code = "UNAUTHORIZED"
    http_status = 401
    message = "未登录或登录已过期（Not logged in or token expired）"


class StateTransitionError(AppError):
    """知识单元状态迁移非法（如 候选 → 已发布 跳步）。"""

    code = "STATE_TRANSITION"
    http_status = 409
    message = "状态迁移不合法（Invalid state transition）"


class InvalidFileError(AppError):
    """上传文件不合规（类型/大小/无文本层）。"""

    code = "INVALID_FILE"
    http_status = 400
    message = "上传文件不合规（Invalid uploaded file）"


class UpstreamError(AppError):
    """上游模型服务不可用。"""

    code = "UPSTREAM_ERROR"
    http_status = 502
    message = "上游服务不可用（Upstream service unavailable）"


class GenerationTimeoutError(AppError):
    """生成超时，应转检索摘要降级。"""

    code = "GENERATION_TIMEOUT"
    http_status = 504
    message = "生成超时（Generation timeout）"


class QuotaExceededError(AppError):
    """限流或配额超限。"""

    code = "QUOTA_EXCEEDED"
    http_status = 429
    message = "请求过于频繁或已达配额上限（Too many requests or quota exceeded）"


class RetrievalUnavailableError(AppError):
    """三路召回全部不可用。"""

    code = "RETRIEVAL_UNAVAILABLE"
    http_status = 503
    message = "检索服务暂不可用（Retrieval service unavailable）"


def build_error_response(exc: AppError) -> JSONResponse:
    """把 AppError 渲染成统一 JSON 响应。"""
    body = exc.to_dict()
    # 对外不暴露 http_status 这个内部字段，只留 code/message/detail/trace_id，
    # 与 schemas.common.ApiResponse 的形状保持一致，前端只需一套解析逻辑
    payload = {
        "code": -abs(int(exc.http_status)) if exc.http_status >= 400 else 0,
        "message": exc.message,
        "data": {"error_code": exc.code, "detail": body["detail"]},
        "trace_id": body["trace_id"],
    }
    headers = {"X-Error-Code": exc.code}
    return JSONResponse(status_code=exc.http_status, content=payload, headers=headers)


def register_exception_handlers(app: FastAPI) -> None:
    """注册全局异常处理器（AppError / RequestValidationError / 兜底 Exception）。"""
    app.add_exception_handler(AppError, app_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.add_exception_handler(Exception, unhandled_error_handler)
    logger.info("全局异常处理器注册完成")


async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    """AppError 处理器。"""
    # 4xx 记 warning（客户端问题），5xx 记 error（服务端问题），便于运维按级别过滤
    log = logger.warning if exc.http_status < 500 else logger.error
    log(
        "业务异常 %s %s -> %s/%s: %s",
        request.method,
        request.url.path,
        exc.http_status,
        exc.code,
        exc.message,
    )
    return build_error_response(exc)


async def validation_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """请求参数校验失败处理器，把 pydantic 报错压平成可读字段列表。"""
    errors: list[dict[str, Any]] = []
    raw = getattr(exc, "errors", lambda: [])()
    for item in raw:
        # loc 形如 ("body", "question")，去掉首段的来源标记，只留字段路径
        loc = [str(part) for part in item.get("loc", []) if part not in ("body", "query", "path")]
        errors.append(
            {
                "field": ".".join(loc) or None,
                "message": item.get("msg", "参数不合法（Invalid parameter）"),
                "type": item.get("type", "value_error"),
            }
        )
    logger.warning("参数校验失败 %s %s: %s", request.method, request.url.path, errors[:5])
    payload = {
        "code": -422,
        "message": "请求参数校验失败（Request parameter validation failed）",
        "data": {"error_code": "VALIDATION_ERROR", "errors": errors},
        "trace_id": getattr(request.state, "trace_id", None),
    }
    return JSONResponse(status_code=422, content=payload)


async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """兜底处理器：记录堆栈，对外只返回 trace_id。"""
    trace_id = getattr(request.state, "trace_id", None)
    # exc_info=True 让日志里带完整堆栈，但绝不把堆栈返回给客户端（可能含路径/SQL）
    logger.error(
        "未捕获异常 trace=%s %s %s: %s",
        trace_id,
        request.method,
        request.url.path,
        exc,
        exc_info=True,
    )
    payload = {
        "code": -500,
        "message": "服务内部错误，请联系管理员并提供 trace_id（Internal server error, contact admin with trace_id）",
        "data": {"error_code": "INTERNAL_ERROR"},
        "trace_id": trace_id,
    }
    return JSONResponse(status_code=500, content=payload)
