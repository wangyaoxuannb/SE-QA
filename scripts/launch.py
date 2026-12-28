# -*- coding: utf-8 -*-
# ── 文件说明 ────────────────────────────────────────────────
# 所在层：运维脚本（一键启动引导）
# 干什么：新手双击即可完成「依赖检查 → 数据库初始化 → 启动服务 → 打开文档页」。
# 配套入口：项目根目录的「启动系统.bat」，不要直接命令行调用本脚本。
# ────────────────────────────────────────────────────────────
"""一键启动引导脚本（Windows 单机原型）。

执行步骤：
1. 检查关键 Python 依赖，缺失的按需补装（不锁定版本，避免 3.13 无旧轮子）；
2. 检查本机 MySQL 3306 是否可连通，不通则给出明确提示后退出；
3. 幂等初始化数据库（建库、建表、默认管理员）；
4. 幂等灌入演示数据（已有则跳过）；
5. 若 8000 端口已被占用，直接打开已有服务的文档页；否则启动服务并自动打开 /docs。

说明：本脚本只做环境与数据准备，不改动 app 四层架构里的业务代码。
"""

from __future__ import annotations

import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 关键依赖：(导入名, pip 包名, 是否必需)
# 必需项缺失会自动补装；可选项缺失只提示，不阻断启动（代码内有降级路径）。
REQUIRED_PACKAGES: list[tuple[str, str, bool]] = [
    ("fastapi", "fastapi", True),
    # 这里只要核心 uvicorn：uvicorn[standard] 的 httptools/watchfiles 在新版 Python
    # 上偶尔没有轮子，会让整批安装失败，所以自动补装时用最小依赖
    ("uvicorn", "uvicorn", True),
    ("pydantic", "pydantic", True),
    ("yaml", "PyYAML", True),
    ("sqlalchemy", "SQLAlchemy", True),
    ("pymysql", "PyMySQL", True),
    ("numpy", "numpy", True),
    ("jieba", "jieba", True),
    ("pypdf", "pypdf", True),
    ("multipart", "python-multipart", True),
    ("httpx", "httpx", True),
    ("faiss", "faiss-cpu", False),
    ("cryptography", "cryptography", False),
]

MYSQL_HOST = "127.0.0.1"
MYSQL_PORT = 3306
# 首次初始化与演示数据脚本（均为幂等）
INIT_SCRIPT = "scripts/init_db.py"
SEED_SCRIPT = "scripts/seed_demo.py"

# 依赖清单文件：补装时按这份文件装（带版本上下限，不会被 pip 顺手升到不兼容的新大版本）
REQUIREMENTS_FILE = "requirements.txt"

# 国内镜像源，按顺序尝试。
# 原因：国内很多校园网直连官方源 files.pythonhosted.org 会 ConnectTimeout，
# 表现为“安装依赖一直卡在 Retrying... 最后失败”，这是最常见的卡点。
MIRRORS: list[tuple[str, str]] = [
    ("华为云", "https://mirrors.huaweicloud.com/repository/pypi/simple"),
    ("清华", "https://pypi.tuna.tsinghua.edu.cn/simple"),
    ("阿里云", "https://mirrors.aliyun.com/pypi/simple"),
]

# 离线包目录候选：机器上预下载好的 .whl 都放这里，断网也能装。
# 优先离线，省流量也不怕校园网挡 pypi。
WHEELHOUSES: list[Path] = [
    ROOT / "wheels",
    Path("D:/SE-QA-Env/wheels"),
]


def _print(title: str) -> None:
    """打印分节标题，便于新手看清进度。"""
    print("\n" + "=" * 56)
    print(title)
    print("=" * 56)


def _port_open(host: str, port: int, timeout: float = 1.0) -> bool:
    """判断指定 TCP 端口是否已被占用（可连通）。"""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def ensure_env_file() -> None:
    """确保 .env 存在；缺失时从 .env.example 复制（本地演示可用）。"""
    env_file = ROOT / ".env"
    example_file = ROOT / ".env.example"
    if env_file.exists():
        return
    if example_file.exists():
        env_file.write_text(example_file.read_text(encoding="utf-8"), encoding="utf-8")
        print("已从 .env.example 生成本地 .env（本地演示密钥，可按需修改）。")
    else:
        print("提示：未找到 .env，若登录报 JWT_SECRET 错误，请按 README 配置环境变量。")


def check_python() -> None:
    """确认当前解释器可用，并打印版本。"""
    _print("1/5 检查 Python 环境")
    print(f"解释器：{sys.executable}")
    print(f"Python 版本：{sys.version.split()[0]}")


def _pip_install(args: list[str], mirror: tuple[str, str] | None = None) -> bool:
    """调用当前解释器的 pip（可带镜像源），返回是否成功。

    :param args: 接在 ``pip install`` 后面的参数，例如 ``["-r", "requirements.txt"]``
    :param mirror: (镜像名, 镜像地址)；None 表示用 pip 默认源
    """
    cmd = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "--timeout",
        "60",
        "--retries",
        "2",
    ]
    if mirror is not None:
        cmd += ["-i", mirror[1]]
    cmd += args

    label = f"[{mirror[0]}]" if mirror else "[默认源]"
    print(f"  > {label} pip install {' '.join(args)}")
    try:
        return subprocess.run(cmd, cwd=ROOT).returncode == 0
    except OSError as exc:
        print(f"  调用 pip 失败：{exc}")
        return False


def _install_from_wheelhouse() -> bool:
    """优先用本地离线 wheel 包装依赖（断网也能装）。"""
    for house in WHEELHOUSES:
        if not house.is_dir():
            continue
        if not any(house.glob("*.whl")):
            continue
        print(f"\n发现离线安装包目录：{house}，优先离线安装……")
        cmd = [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--no-index",
            "--find-links",
            str(house),
            "-r",
            REQUIREMENTS_FILE,
        ]
        print("  > pip install --no-index --find-links " + str(house) + " -r " + REQUIREMENTS_FILE)
        try:
            if subprocess.run(cmd, cwd=ROOT).returncode == 0:
                print("离线安装完成。")
                return True
        except OSError as exc:
            print(f"  离线安装失败：{exc}")
        print("  离线安装不可用，改为联网安装……")
    return False


def _install_requirements() -> bool:
    """补装依赖：先试本地 wheel 包，再依次尝试国内镜像，最后官方源。"""
    if _install_from_wheelhouse():
        return True

    print("\n正在补装必需依赖（按 requirements.txt，依次尝试国内镜像）……")
    for mirror in MIRRORS:
        if _pip_install(["-r", REQUIREMENTS_FILE], mirror):
            print(f"依赖补装完成（来源：{mirror[0]} 镜像）。")
            return True
        print(f"  {mirror[0]} 镜像失败，换下一个源……")

    # 全部镜像都失败时，最后再试一次默认源（有的校园网反而只通官方源）
    if _pip_install(["-r", REQUIREMENTS_FILE]):
        print("依赖补装完成（来源：官方源）。")
        return True
    return False


def _module_ok(module: str) -> bool:
    """用子进程检测模块是否能 import。

    必须开子进程：本进程里 import 缓存已存在，刚装好的包在本进程不一定能导入。
    """
    code = f"import importlib; importlib.import_module('{module}')"
    try:
        return subprocess.run(
            [sys.executable, "-c", code],
            cwd=ROOT,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ).returncode == 0
    except OSError:
        return False


def check_dependencies() -> None:
    """检测关键依赖；缺失的必需项用 pip 补装，可选项缺失仅提示。"""
    _print("2/5 检查 Python 依赖")
    print(f"当前解释器：{sys.executable}")
    missing_required: list[str] = []
    missing_optional: list[str] = []

    for module, package, required in REQUIRED_PACKAGES:
        try:
            __import__(module)
            print(f"  [已就绪] {module}")
        except ImportError:
            if required:
                missing_required.append(package)
                print(f"  [缺失-必需] {module} -> {package}")
            else:
                missing_optional.append(package)
                print(f"  [缺失-可选] {module} -> {package}（不影响启动，可稍后再装）")

    if missing_required:
        installed = _install_requirements()
        if not installed:
            print("\n所有镜像都装不上，请检查网络（校园网/代理）后重试，或手动执行：")
            print("  python -m pip install -r requirements.txt "
                  "-i https://mirrors.huaweicloud.com/repository/pypi/simple")
            print("本次仍继续启动，缺什么会在启动日志里提示。")
            return

        # 装完后用子进程复核一遍，确认真的能 import（不是“装到别的 Python 去了”）
        still_missing = [
            package
            for module, package, required in REQUIRED_PACKAGES
            if required and not _module_ok(module)
        ]
        if still_missing:
            print("以下依赖装完仍无法导入：" + " ".join(still_missing))
            print("多半是装到了另一个 Python 解释器，请确认上面打印的“当前解释器”路径。")
            return
        print("依赖检查完成。")

    if missing_optional:
        print("可选项未安装，代码将走内置降级路径，可稍后按需补装：")
        print("  " + " ".join(missing_optional))


def check_mysql() -> None:
    """检查 MySQL 服务是否在 3306 监听；不通则提示并退出。"""
    _print("3/5 检查 MySQL 数据库")
    if not _port_open(MYSQL_HOST, MYSQL_PORT):
        print(
            f"未检测到 MySQL（{MYSQL_HOST}:{MYSQL_PORT}）。\n"
            "请先在本机启动 MySQL 8.0 服务，确认账号 root 密码为 123456、端口 3306，\n"
            "再重新双击「启动系统.bat」。\n"
            "（连接串可在 .env 的 SEQA__DATABASE__URL 中修改）"
        )
        raise SystemExit(1)
    print(f"MySQL 端口 {MYSQL_PORT} 可连通。")


def init_database() -> None:
    """幂等建库建表并创建默认管理员；灌入演示数据。"""
    _print("4/5 初始化数据库与演示数据")

    print("\n[1/2] 建库建表（已存在则跳过）……")
    init = subprocess.run([sys.executable, INIT_SCRIPT], cwd=ROOT)
    if init.returncode != 0:
        print("数据库初始化失败，请检查上方 MySQL 报错后重试。")
        raise SystemExit(1)

    print("\n[2/2] 灌入演示数据（已有则跳过）……")
    seed = subprocess.run([sys.executable, SEED_SCRIPT], cwd=ROOT)
    if seed.returncode != 0:
        # 演示数据缺失不阻断服务启动，仅告警
        print("提示：演示数据灌入失败，服务仍可启动，但问答可能缺少示例语料。")


def _read_server_address() -> tuple[str, int]:
    """从配置读取监听地址与端口；环境变量优先（与 run.py 对齐），读失败回退默认值。"""
    import os

    host = os.environ.get("SEQA_HOST")
    port = os.environ.get("SEQA_PORT")
    try:
        from app.core.config import get_config

        config = get_config()
        host = host or str(getattr(config.server, "host", "127.0.0.1"))
        port = int(port or getattr(config.server, "port", 8000))
        return host, port
    except Exception:
        return host or "127.0.0.1", int(port) if port else 8000


def _wait_then_open(host: str, port: int, url: str) -> None:
    """后台轮询服务端口，就绪后自动打开浏览器文档页。"""
    for _ in range(40):
        if _port_open(host, port, timeout=0.5):
            webbrowser.open(url)
            return
        time.sleep(0.5)
    # 超时未就绪也不阻断，用户可手动打开 url


def _health_url(host: str, port: int) -> str:
    """健康检查地址：用来判断占用端口的服务是不是本项目。"""
    return f"http://{host}:{port}/api/v1/health"


def _is_seqa_running(host: str, port: int) -> bool:
    """占用端口的是不是 SE-QA 本体（能返回 health 就认为是）。"""
    import urllib.error
    import urllib.request

    try:
        with urllib.request.urlopen(_health_url(host, port), timeout=1.5) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError):
        return False


def start_service() -> None:
    """启动服务；端口已占用时先判断是不是本项目，再决定打开页面还是提示换端口。

    注意：浏览器要打开的是**网页界面**（/ 会重定向到 /ui/index.html），
    不是 Swagger 文档页（/docs 只作为调试入口写在提示里）。
    """
    _print("5/5 启动服务")
    host, port = _read_server_address()
    ui_url = f"http://{host}:{port}/"
    docs_url = f"http://{host}:{port}/docs"

    if _port_open(host, port):
        if _is_seqa_running(host, port):
            print(f"检测到端口 {port} 上已有一个 SE-QA 在运行，直接打开网页界面：{ui_url}")
            print(f"（接口调试文档在 {docs_url}；如需重启，请先关闭之前的命令行窗口）")
            webbrowser.open(ui_url)
            return
        print(
            f"端口 {port} 被别的程序占用了（不是 SE-QA）。\n"
            "处理办法：① 关掉占用该端口的程序；或 ② 换端口启动后重新双击本文件：\n"
            "  CMD:  set SEQA_PORT=8010 && 启动系统.bat\n"
        )
        raise SystemExit(1)

    print(f"服务启动中，完成后将自动打开网页界面：{ui_url}")
    print(f"接口文档（调试用）：{docs_url}")
    print("（关闭本窗口即停止服务）\n")

    threading.Thread(target=_wait_then_open, args=(host, port, ui_url), daemon=True).start()
    result = subprocess.run([sys.executable, "run.py"], cwd=ROOT)
    raise SystemExit(result.returncode)


def main() -> None:
    """引导流程入口。"""
    print("SE-QA 软件工程课程知识库问答系统 —— 一键启动")
    check_python()
    ensure_env_file()
    check_dependencies()
    check_mysql()
    init_database()
    start_service()


if __name__ == "__main__":
    main()
