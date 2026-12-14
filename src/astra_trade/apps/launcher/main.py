"""Launcher 进程入口。

职责：
1. 检查 Supervisor 是否已运行；
2. 未运行时以“脱离父进程”的方式启动 Supervisor；
3. 等待 Supervisor 健康检查通过；
4. 可选启动桌面 UI；
5. 提供开机自启动注册/查询命令。
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import structlog

from astra_trade import __version__
from astra_trade.apps.desktop.theme.app_icon import set_windows_app_user_model_id
from astra_trade.libs.common.config import Settings, get_settings
from astra_trade.libs.common.ipc.health import TOKEN_HEADER
from astra_trade.libs.common.ipc.token import read_token
from astra_trade.libs.common.logging import configure_logging
from astra_trade.libs.common.paths import ensure_runtime_dirs, project_root


def _emit(message: str) -> None:
    """输出命令行提示；窗口版没有标准输出时静默忽略。"""
    stream = sys.stdout
    if stream is not None:
        print(message, file=stream)


def build_parser() -> argparse.ArgumentParser:
    """构建 Launcher 命令行参数解析器。

    Returns:
        配置好启动、自启动与 UI 选项的解析器。
    """
    parser = argparse.ArgumentParser(
        prog="astra-trade",
        description="AstraTrade AI 启动器",
    )
    parser.add_argument("--version", action="store_true", help="打印版本号并退出")
    parser.add_argument("--no-ui", action="store_true", help="只启动后台，不打开桌面 UI")
    parser.add_argument(
        "--restart",
        action="store_true",
        help="先停止已在运行的 Supervisor（含 Agent/Worker），再拉起全新后端；IDE 调试时用，保证控制台能看到完整日志",
    )
    parser.add_argument(
        "--install-autostart",
        action="store_true",
        help="注册 Windows 开机自启动",
    )
    parser.add_argument(
        "--uninstall-autostart",
        action="store_true",
        help="取消 Windows 开机自启动",
    )
    parser.add_argument(
        "--autostart-status",
        action="store_true",
        help="查看开机自启动状态",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Launcher 主入口。

    Args:
        argv: 命令行参数；None 时读取 ``sys.argv``。

    Returns:
        0 表示启动成功，非 0 表示失败。
    """
    args = build_parser().parse_args(argv)
    configure_logging()
    log = structlog.get_logger(__name__)

    # Launcher 自己会先弹 Loading 窗口：同样要在 QApplication 创建前设置
    # AppUserModelID，否则启动阶段的窗口与任务栏图标会挂在 python.exe 下。
    set_windows_app_user_model_id()

    if args.version:
        _emit(__version__)
        return 0

    # ---------- 开机自启动管理 ----------
    if args.install_autostart or args.uninstall_autostart or args.autostart_status:
        return _handle_autostart(args, log)

    settings = get_settings()
    ensure_runtime_dirs()
    loading = _create_loading(args.no_ui)
    # 只有本次真正拉起了 Supervisor 才需要常驻等待；复用旧实例时后端
    # 的日志属于上一次的控制台，这里不能假装能接管。
    supervisor_process: subprocess.Popen[bytes] | None = None
    if loading is not None:
        loading.set_status("正在初始化数据库…")

    # ---------- 启动或连接 Supervisor ----------
    if args.restart and supervisor_is_running(settings):
        # 复用旧实例会把日志留在上一次运行的控制台里；--restart 先优雅
        # 停旧（Supervisor 会逐个回收 Agent/Worker）再走下面的新建流程。
        log.info("launcher.stopping_supervisor_for_restart")
        if loading is not None:
            loading.set_status("正在停止旧后台进程…")
        if not stop_supervisor(settings, settings.supervisor_start_timeout_seconds):
            log.error(
                "launcher.supervisor_stop_failed",
                message="旧 Supervisor 未能停止，已中止重启",
            )
            _show_loading_error(loading, "无法停止旧后台；请先退出托盘中的旧实例再重试")
            return 1
        log.info("launcher.supervisor_stopped")

    if not supervisor_is_running(settings):
        # 启动后台前确保数据库迁移已执行；失败时不启动子进程。
        try:
            from astra_trade.libs.storage.migrate import upgrade

            upgrade()
        except Exception as exc:
            log.error("launcher.migration_failed", error=str(exc))
            _show_loading_error(loading, "数据库初始化失败，请查看日志")
            return 1
        log.info("launcher.starting_supervisor")
        if loading is not None:
            loading.set_status("正在启动后台服务…")
        process = start_supervisor(settings)
        if not wait_for_supervisor(
            settings,
            settings.supervisor_start_timeout_seconds,
            process=process,
            on_tick=(
                (lambda: loading.set_status("正在等待 Agent / Trading Worker 就绪…"))
                if loading is not None
                else None
            ),
        ):
            log.error(
                "launcher.supervisor_timeout",
                message="Supervisor 启动超时",
                exit_code=process.poll(),
                log_tail=_tail_log(settings.supervisor_log_path),
            )
            _show_loading_error(loading, "后台启动超时，请查看 logs/supervisor.log")
            return 1
        supervisor_process = process
    else:
        log.info("launcher.supervisor_running")

    if loading is not None:
        loading.set_status("后台已就绪，正在打开界面…")

    # ---------- 可选启动桌面 UI ----------
    if not args.no_ui:
        start_desktop(log)

    if loading is not None:
        loading.finish()

    log.info("launcher.ready", supervisor_url=settings.supervisor_url)

    # 开发环境且由本次运行拉起后端时常驻等待：IDE/终端只在主进程存活期间
    # 持续采集输出，launcher 直接退出会把后端日志留在已关闭的会话里。
    # 打包/生产（console_logging_enabled 为 False）行为不变，直接返回。
    if supervisor_process is not None and settings.console_logging_enabled:
        _wait_for_supervisor(supervisor_process, log)

    return 0


def _wait_for_supervisor(
    process: subprocess.Popen[bytes], log: structlog.stdlib.BoundLogger
) -> None:
    """开发环境常驻等待 Supervisor 子进程，保持控制台日志持续输出。

    Ctrl+C 只退出 Launcher 本身；后端在独立进程组里不会被一起杀掉，
    下次 ``--restart`` 会接管回收。需要旧行为（拉起后立即返回）可设
    ``ASTRA_LOG_CONSOLE=false``。
    """
    _emit("Launcher 已常驻转发控制台日志；按 Ctrl+C 退出（后台进程继续运行）")
    try:
        while process.poll() is None:
            time.sleep(0.5)
    except KeyboardInterrupt:
        log.info("launcher.detached_by_user")
        return
    log.info("launcher.supervisor_exited", exit_code=process.returncode)


def _create_loading(no_ui: bool) -> Any | None:
    """创建启动 Loading 窗口；无 UI 依赖时返回 None。"""
    if no_ui or importlib.util.find_spec("PySide6") is None:
        return None
    try:
        from astra_trade.apps.desktop.startup_loading import StartupLoading

        loading = StartupLoading()
        loading.show()
        loading.pump(320)
        loading.set_status("正在检查运行环境…")
        return loading
    except Exception:
        return None


def _show_loading_error(loading: Any | None, message: str) -> None:
    """在 Loading 窗口显示错误并短暂停留。"""
    if loading is None:
        return
    loading.show_error(message)
    loading.pump(2000)
    loading.finish()


def supervisor_is_running(settings: Settings) -> bool:
    """通过健康检查判断 Supervisor 是否已启动。

    Args:
        settings: 应用配置，提供 Supervisor 地址。

    Returns:
        健康检查返回 200 时返回 True。
    """
    try:
        response = httpx.get(
            f"{settings.supervisor_url}/api/health",
            timeout=1.0,
            trust_env=False,
        )
    except httpx.HTTPError:
        return False
    return response.status_code == 200


def stop_supervisor(settings: Settings, timeout_seconds: float) -> bool:
    """向运行中的 Supervisor 发送 shutdown，并等待其健康检查不再通过。

    Args:
        settings: 应用配置，提供 Supervisor 地址与令牌文件。
        timeout_seconds: 等待退出的上限；需覆盖旧实例逐个停止子进程的耗时。

    Returns:
        旧实例已退出返回 True；令牌被拒或等待超时返回 False。
    """
    token = read_token(settings.token_path) or ""
    try:
        response = httpx.post(
            f"{settings.supervisor_url}/api/shutdown",
            headers={TOKEN_HEADER: token},
            timeout=3.0,
            trust_env=False,
        )
        if response.status_code in (401, 403):
            # 令牌对不上：端口上是另一个 Supervisor（如安装版），
            # 直接失败而不是干等超时。
            return False
    except httpx.HTTPError:
        # 服务可能在回响应前就退出，继续轮询确认。
        pass
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if not supervisor_is_running(settings):
            return True
        time.sleep(0.3)
    return not supervisor_is_running(settings)


def start_supervisor(settings: Settings) -> subprocess.Popen[bytes]:
    """启动 Supervisor：开发环境继承当前控制台，生产环境脱离父进程。

    开发环境（``settings.console_logging_enabled``）不重定向输出，
    Supervisor 直接继承当前终端/IDE 运行窗口，日志实时可见；
    打包/生产环境脱离父进程，输出重定向到 ``logs/supervisor.log``。

    Args:
        settings: 应用配置，提供监听地址、端口、日志路径与控制台开关。

    Returns:
        Supervisor 子进程句柄，用于检测启动阶段是否提前退出。
    """
    log_path = settings.supervisor_log_path
    log_path.parent.mkdir(parents=True, exist_ok=True)
    if getattr(sys, "frozen", False):
        command = [
            sys.executable,
            "--role",
            "supervisor",
            "--host",
            settings.api_host,
            "--port",
            str(settings.api_port),
        ]
    else:
        command = [
            sys.executable,
            "-m",
            "astra_trade.apps.supervisor.main",
            "--host",
            settings.api_host,
            "--port",
            str(settings.api_port),
        ]

    if settings.console_logging_enabled:
        # 开发环境：不重定向输出，子进程直接继承 IDE 控制台/终端，
        # 文件日志仍由子进程内的轮转 handler 写入 logs/astra_trade.log。
        if sys.platform == "win32":
            return subprocess.Popen(
                command,
                cwd=str(project_root()),
                stdin=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
            )
        return subprocess.Popen(
            command,
            cwd=str(project_root()),
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )

    # 打包/生产：脱离父进程，输出写 supervisor.log。
    if sys.platform == "win32":
        win_flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        win_flags = 0

    log_file = log_path.open("ab", buffering=0)
    try:
        if sys.platform == "win32":
            return subprocess.Popen(
                command,
                cwd=str(project_root()),
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                creationflags=win_flags,
            )
        return subprocess.Popen(
            command,
            cwd=str(project_root()),
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    finally:
        log_file.close()


def wait_for_supervisor(
    settings: Settings,
    timeout_seconds: float,
    *,
    process: subprocess.Popen[bytes] | None = None,
    on_tick: Callable[[], None] | None = None,
) -> bool:
    """轮询等待 Supervisor 健康检查通过。

    Args:
        settings: 应用配置，提供 Supervisor 地址。
        timeout_seconds: 最长等待秒数。
        process: 可选 Supervisor 子进程；提前退出时立即失败。
        on_tick: 每次轮询时的界面更新回调。

    Returns:
        超时前健康检查通过返回 True，否则返回 False。
    """
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if on_tick is not None:
            on_tick()
        if process is not None and process.poll() is not None:
            return False
        if supervisor_is_running(settings):
            return True
        time.sleep(0.5)
    return False


def _tail_log(path: Path, *, max_chars: int = 4000) -> str:
    """读取日志尾部，用于启动失败诊断。"""
    text = _read_tail(path, max_chars)
    if text:
        return text
    # 开发环境不重定向子进程输出，supervisor.log 可能为空，回退到共用日志。
    return _read_tail(path.parent / "astra_trade.log", max_chars)


def _read_tail(path: Path, max_chars: int) -> str:
    """读取文件末尾若干字符；文件不存在时返回空串。"""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return text[-max_chars:]


def start_desktop(log: structlog.stdlib.BoundLogger) -> None:
    """启动桌面 UI 子进程；未安装 PySide6 时给出提示。

    Args:
        log: 绑定上下文的 structlog 日志器。
    """
    if importlib.util.find_spec("PySide6") is None:
        log.warning(
            "launcher.ui_missing",
            message="未安装 PySide6，跳过桌面 UI；可执行 uv sync --extra ui",
        )
        return

    command = (
        [sys.executable, "--role", "desktop"]
        if getattr(sys, "frozen", False)
        else [sys.executable, "-m", "astra_trade.apps.desktop.app"]
    )
    env = os.environ.copy()
    env["ASTRA_SKIP_SPLASH"] = "1"
    if sys.platform == "win32":
        subprocess.Popen(
            command,
            cwd=str(project_root()),
            stdin=subprocess.DEVNULL,
            env=env,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
    else:
        subprocess.Popen(
            command,
            cwd=str(project_root()),
            stdin=subprocess.DEVNULL,
            env=env,
            start_new_session=True,
        )


def _handle_autostart(args: argparse.Namespace, log: structlog.stdlib.BoundLogger) -> int:
    """处理开机自启动相关命令。

    Args:
        args: 已解析的命令行参数。
        log: 绑定上下文的 structlog 日志器。

    Returns:
        0 表示命令执行成功，1 表示失败。
    """
    from astra_trade.libs.common.autostart import (
        disable_autostart,
        enable_autostart,
        is_autostart_enabled,
    )

    try:
        if args.install_autostart:
            enable_autostart()
            _emit("已注册开机自启动")
        elif args.uninstall_autostart:
            disable_autostart()
            _emit("已取消开机自启动")
        else:
            enabled = is_autostart_enabled()
            _emit("开机自启动：已开启" if enabled else "开机自启动：未开启")
    except RuntimeError as exc:
        log.error("launcher.autostart_failed", error=str(exc))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
