# ── 文件说明 ────────────────────────────────────────────────
# 所在层：公共基础（配置、异常、日志、安全、依赖容器）
# 干什么：日志与埋点。
# ────────────────────────────────────────────────────────────
"""【core】日志与埋点。

要求（对应设计说明书 DD-09 / DC-09）：
- 结构化输出，字段含 trace_id、module、latency_ms；
- 学号、手机号等写入前脱敏；
- 问答、检索、生成、索引四类关键事件单独打点，供学情与性能统计。
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import re
import time
import uuid
from pathlib import Path
from typing import Any

from app.core.config import AppConfig

# 事件埋点专用 logger：与业务日志分开，便于采集端按 name 过滤
_EVENT_LOGGER = "seqa.event"
_SLOW_LOGGER = "seqa.slow"
_ROOT_NAME = "seqa"

# 脱敏规则：手机号（11 位）、学号（连续 8~12 位数字）
_PHONE = re.compile(r"(?<!\d)(1[3-9]\d)(\d{4})(\d{4})(?!\d)")
_STUDENT_NO = re.compile(r"(?<!\d)(\d{4})(\d{4,8})(?!\d)")

# 当前生效的慢操作阈值与脱敏开关：setup_logging 写入，其余函数读取
_SLOW_MS: int = 1000
_MASK: bool = True


class _JsonFormatter(logging.Formatter):
    """把日志记录序列化成单行 JSON（便于 filebeat / Loki 采集）。"""

    def format(self, record: logging.LogRecord) -> str:
        """把一条日志记录转成单行 JSON 字符串。"""
        payload: dict[str, Any] = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "module": record.name,
            "message": record.getMessage(),
        }
        # trace_id 由中间件通过 extra 注入；缺失时留空而不是报错
        trace_id = getattr(record, "trace_id", None)
        if trace_id:
            payload["trace_id"] = trace_id
        for key in ("latency_ms", "event", "payload"):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def setup_logging(config: AppConfig) -> None:
    """初始化日志：控制台 + 文件双通道，按配置决定是否 JSON 行格式。"""
    global _SLOW_MS, _MASK
    _SLOW_MS = int(config.logging.slow_query_ms)
    _MASK = bool(config.logging.mask_sensitive)

    root = logging.getLogger(_ROOT_NAME)
    root.setLevel(getattr(logging, str(config.logging.level).upper(), logging.INFO))
    # 重复调用（测试 / reload）时不叠加 handler，否则同一条日志会写多份
    for handler in list(root.handlers):
        root.removeHandler(handler)
    root.propagate = False

    fmt: logging.Formatter
    if config.logging.json_format:
        fmt = _JsonFormatter()
    else:
        fmt = logging.Formatter(
            "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s", datefmt="%H:%M:%S"
        )

    console = logging.StreamHandler()
    console.setFormatter(fmt)
    root.addHandler(console)

    # 文件通道：按天切分、保留 7 天。目录不可写时只 warn，不影响启动
    try:
        log_dir = Path(config.logging.dir)
        log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.TimedRotatingFileHandler(
            log_dir / "seqa.log", when="midnight", backupCount=7, encoding="utf-8"
        )
        file_handler.setFormatter(fmt)
        root.addHandler(file_handler)
    except OSError as exc:  # pragma: no cover
        root.warning("日志目录不可写，仅输出到控制台: %s", exc)

    # 第三方库降噪：SQLAlchemy 的 echo 由 config.database.echo 单独控制
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    root.info(
        "日志初始化完成 env=%s level=%s json=%s",
        config.app.env,
        config.logging.level,
        config.logging.json_format,
    )


def get_logger(name: str) -> logging.Logger:
    """获取带模块名的 logger。"""
    # 统一挂在 seqa 命名空间下，保证 handler / level 继承正确
    return logging.getLogger(f"{_ROOT_NAME}.{name}" if not name.startswith(_ROOT_NAME) else name)


def new_trace_id() -> str:
    """生成一次请求的 trace_id（贯穿接口→服务→仓库）。"""
    # 取 uuid4 前 16 位：足够区分单机并发，又不会把日志撑长
    return uuid.uuid4().hex[:16]


def mask_sensitive(text: str) -> str:
    """脱敏：学号保留前 4 位、姓名保留姓、手机号中间四位打码。"""
    if not text:
        return text
    # 先处理手机号（更长、更特异），再处理学号，避免学号规则把手机号切坏
    masked = _PHONE.sub(lambda m: f"{m.group(1)}****{m.group(3)}", text)
    masked = _STUDENT_NO.sub(lambda m: f"{m.group(1)}****{m.group(2)[-2:]}", masked)
    return masked


def log_slow_query(module: str, action: str, latency_ms: int, extra: dict[str, Any] | None = None) -> None:
    """记录慢操作，超过 logging.slow_query_ms 才落盘。"""
    if latency_ms < _SLOW_MS:
        return
    payload = {"module": module, "action": action, "latency_ms": int(latency_ms)}
    if extra:
        payload.update(extra)
    logging.getLogger(_SLOW_LOGGER).warning(
        "慢操作 %s.%s 耗时 %dms (阈值 %dms) %s",
        module,
        action,
        latency_ms,
        _SLOW_MS,
        json.dumps(payload, ensure_ascii=False),
    )


def log_event(event: str, payload: dict[str, Any]) -> None:
    """记录业务埋点事件，如 retrieval.miss / generation.timeout。"""
    data = dict(payload)
    if _MASK:
        # 只脱敏字符串值，数值指标保持原样，方便直接做聚合查询
        data = {
            key: (mask_sensitive(value) if isinstance(value, str) else value)
            for key, value in data.items()
        }
    logging.getLogger(_EVENT_LOGGER).info(
        "event=%s %s",
        event,
        json.dumps(data, ensure_ascii=False, default=str),
        extra={"event": event, "payload": data},
    )


class Timer:
    """极简计时器：`with Timer() as t: ...`，结束后读 t.ms。

    放在 core 而不是 utils：埋点、慢查询、服务层耗时统计都要用，
    而 utils 只放文本与文件处理，避免 core 反向依赖 utils。
    """

    __slots__ = ("_start", "ms")

    def __init__(self) -> None:
        """初始化计时器（开始时间在 __enter__ 里取）。"""
        self._start = 0.0
        self.ms = 0

    def __enter__(self) -> "Timer":
        """进入 with 块时开始计时。"""
        self._start = time.perf_counter()
        return self

    def __exit__(self, *exc: object) -> None:
        """离开 with 块时结算耗时（毫秒）。"""
        # 无论是否抛异常都记录耗时：异常场景的耗时同样有价值
        self.ms = int((time.perf_counter() - self._start) * 1000)
