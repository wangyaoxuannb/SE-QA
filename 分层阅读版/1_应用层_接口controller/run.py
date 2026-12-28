# ── 文件说明 ────────────────────────────────────────────────
# 所在层：启动脚本（读 config.yaml 起 uvicorn）
# 干什么：本地启动入口：python run.py
# ────────────────────────────────────────────────────────────
"""本地启动入口：python run.py

读取 config.yaml（或环境变量 SEQA_CONFIG 指定的文件）后启动 uvicorn。
默认只监听 127.0.0.1：课程作业是本机原型，不对外暴露端口。
"""

from __future__ import annotations

import os
import sys


def main() -> None:
    """读取配置并启动 uvicorn。"""
    try:
        import uvicorn
    except ImportError:
        print("缺少依赖 uvicorn，请先执行：pip install -r requirements.txt")
        raise SystemExit(1)

    from app.core.config import get_config

    try:
        config = get_config()
    except Exception as exc:
        # 配置读失败是最常见的启动障碍，直接给人话提示，不打整段堆栈
        print(f"配置加载失败：{exc}")
        raise SystemExit(1)

    host = str(os.environ.get("SEQA_HOST", getattr(config.server, "host", "127.0.0.1")))
    # 环境变量优先，便于答辩时临时换端口（8000 常被占用）
    port = int(os.environ.get("SEQA_PORT", getattr(config.server, "port", 8000)))
    reload_enabled = str(
        os.environ.get("SEQA_RELOAD", "1" if getattr(config.server, "reload", True) else "0")
    ).lower() in {"1", "true", "yes"}

    print(f"SE-QA 启动中 → http://{host}:{port}/docs （env={config.app.env}）")
    uvicorn.run("app.main:app", host=host, port=port, reload=reload_enabled, log_level="info")


if __name__ == "__main__":
    main()
