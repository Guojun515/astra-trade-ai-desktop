"""单一后台服务进程入口。

启动顺序：
1. 加载配置与日志；
2. 获取单实例 PID 锁；
3. 生成/读取内部访问令牌；
4. 创建单进程启动器与 FastAPI 应用；
5. 启动 Uvicorn，在同一进程/事件循环内启动各业务模块运行时。
"""

from __future__ import annotations

import argparse
import contextlib
import os
from pathlib import Path

import structlog
import uvicorn

from astra_trade import __version__
from astra_trade.backend.app import create_app
from astra_trade.backend.bootstrap import BackendBootstrap
from astra_trade.common.config import get_settings
from astra_trade.common.utils.logging import configure_logging
from astra_trade.common.utils.paths import ensure_runtime_dirs
from astra_trade.common.utils.token import delete_token, ensure_token


def is_pid_running(pid: int) -> bool:
    """判断指定 PID 的进程是否仍然存活。

    Args:
        pid: 操作系统进程 ID。

    Returns:
        进程存在且可访问时返回 True。
    """
    if pid <= 0:
        return False

    if os.name == "nt":
        return _is_pid_running_windows(pid)

    try:
        # 信号 0 不实际发送信号，仅做存在性检查。
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # 进程存在但当前用户无权限，仍视为存活。
        return True
    return True


def _is_pid_running_windows(pid: int) -> bool:
    """Windows 下通过 Win32 API 判断进程是否存活。"""
    import ctypes

    process_query_limited_information = 0x1000
    still_active = 259

    windll = getattr(ctypes, "windll", None)
    if windll is None:
        return False
    kernel32 = windll.kernel32
    handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
    if not handle:
        return False

    try:
        exit_code = ctypes.c_ulong()
        ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
        return bool(ok) and exit_code.value == still_active
    finally:
        kernel32.CloseHandle(handle)


class BackendInstance:
    """后台进程单实例锁（基于 PID 文件）。"""

    def __init__(self, pid_file: Path) -> None:
        """绑定 PID 文件路径。

        Args:
            pid_file: 单实例 PID 文件路径。
        """
        self._pid_file = pid_file
        self._pid: int | None = None

    @property
    def pid(self) -> int | None:
        """当前占用锁的进程 PID。"""
        return self._pid

    def acquire(self) -> bool:
        """尝试获取单实例锁；成功返回 True。

        Returns:
            成功创建 PID 文件并占用锁时返回 True；已有实例运行时返回 False。
        """
        self._pid_file.parent.mkdir(parents=True, exist_ok=True)

        # 最多重试一次：第一次发现陈旧 PID 文件时清理后重试。
        for _ in range(2):
            try:
                fd = os.open(
                    self._pid_file,
                    os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                )
            except FileExistsError:
                existing_pid = self._read_pid()
                if existing_pid is not None and is_pid_running(existing_pid):
                    self._pid = existing_pid
                    return False

                # 进程已不存在，清理陈旧 PID 文件后重试。
                with contextlib.suppress(FileNotFoundError):
                    self._pid_file.unlink()
                continue

            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(str(os.getpid()))
            self._pid = os.getpid()
            return True

        return False

    def release(self) -> None:
        """释放单实例锁；仅当 PID 文件属于当前进程时删除。"""
        if self._pid != os.getpid():
            return
        with contextlib.suppress(FileNotFoundError):
            self._pid_file.unlink()
        self._pid = None

    def _read_pid(self) -> int | None:
        """读取 PID 文件内容，格式非法时返回 None。"""
        try:
            raw = self._pid_file.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            return None
        try:
            return int(raw)
        except ValueError:
            return None


def build_parser() -> argparse.ArgumentParser:
    """构建后台服务命令行参数解析器。

    Returns:
        配置好命令行参数的解析器。
    """
    parser = argparse.ArgumentParser(
        prog="astra-backend",
        description="AstraTrade AI 后台服务",
    )
    parser.add_argument("--host", default=None, help="监听地址，默认取配置")
    parser.add_argument("--port", type=int, default=None, help="监听端口，默认取配置")
    parser.add_argument(
        "--no-runtime",
        action="store_true",
        help="只启动 API，不启动后台模块运行时（调试用）",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """后台服务主入口，返回进程退出码。

    Args:
        argv: 命令行参数；None 时读取 ``sys.argv``。

    Returns:
        0 表示正常退出，非 0 表示启动失败。
    """
    args = build_parser().parse_args(argv)
    configure_logging()
    ensure_runtime_dirs()
    log = structlog.get_logger(__name__)

    # 命令行参数覆盖配置，但不修改全局缓存实例。
    base_settings = get_settings()
    settings = base_settings.model_copy(
        update={
            "api_host": args.host or base_settings.api_host,
            "api_port": args.port or base_settings.api_port,
        }
    )

    # ---------- 单实例保护 ----------
    instance = BackendInstance(settings.pid_path)
    if not instance.acquire():
        log.error(
            "backend.already_running",
            pid=instance.pid,
            message="已有后台服务实例在运行",
        )
        return 1

    # 直接启动后台服务时也确保迁移完成；Launcher 启动时已提前执行。
    try:
        from astra_trade.backend.infra.db import upgrade

        upgrade()
    except Exception as exc:
        instance.release()
        log.error("backend.migration_failed", error=str(exc))
        return 1

    # ---------- 令牌与单进程运行时 ----------
    token = ensure_token(settings.token_path)
    manager = BackendBootstrap(settings, token)
    app = create_app(
        manager,
        token,
        start_runtime=not args.no_runtime,
        bootstrap=manager,
    )

    try:
        log.info(
            "backend.start",
            app=settings.app_name,
            environment=settings.environment,
            version=__version__,
            host=settings.api_host,
            port=settings.api_port,
            pid=instance.pid,
        )
        # Uvicorn 负责 HTTP/WebSocket 服务；lifespan 负责模块运行时启停。
        # ``log_config=None`` 让它沿用到 configure_logging 的 root handlers，
        # 这样开发环境能看到实时输出，文件日志也保留 uvicorn 的启动/访问记录。
        uvicorn.run(
            app,
            host=settings.api_host,
            port=settings.api_port,
            log_level="info",
            log_config=None,
            # 窗口版没有 stdout，避免 uvicorn 默认格式器探测控制台。
            use_colors=False,
        )
    finally:
        # 无论正常退出还是异常，都释放 PID 锁与令牌文件。
        instance.release()
        delete_token(settings.token_path)
        log.info("backend.stop", pid=instance.pid)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
