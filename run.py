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
from pathlib import Path

# 工程根目录（本文件所在目录）
PROJECT_ROOT = Path(__file__).resolve().parent


def _prepare_environment() -> None:
    """启动前把运行环境摆正，避免"换个目录就起不来"。"""
    # 1) config.yaml 里的 ./data/index、./data/pdfs 是相对路径，必须以工程根为工作目录
    os.chdir(PROJECT_ROOT)
    # 2) 保证任何目录下执行本脚本都能 import app
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    # 3) Windows 控制台默认 GBK，中文日志会变乱码，统一改成 UTF-8
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001 - 老版本/被重定向时忽略即可
            pass


def _port_in_use(host: str, port: int) -> bool:
    """检测端口是否已被占用（能连通就说明有服务在监听）。"""
    import socket

    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def main() -> None:
    """读取配置并启动 uvicorn。"""
    _prepare_environment()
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

    print(f"SE-QA 启动中 → 网页界面 http://{host}:{port}/  |  接口文档 http://{host}:{port}/docs （env={config.app.env}）")
    # 端口被占用时 uvicorn 只会抛一句英文错误，这里先说人话
    if _port_in_use(host, port):
        print(
            f"端口 {port} 已被占用（通常是上一次没关掉的窗口）。\n"
            f"处理办法：① 关掉旧的命令行窗口；或 ② 换端口启动：\n"
            f'  PowerShell:  $env:SEQA_PORT="8010"; python run.py\n'
            f"  CMD:         set SEQA_PORT=8010 && python run.py"
        )
        raise SystemExit(1)
    uvicorn.run("app.main:app", host=host, port=port, reload=reload_enabled, log_level="info")


if __name__ == "__main__":
    main()
