"""Supervisor 进程入口。

启动顺序：
1. 加载配置与日志；
2. 获取单实例 PID 锁；
3. 生成/读取内部访问令牌；
4. 创建进程管理器与 FastAPI 应用；
5. 启动 Uvicorn，并自动拉起 Agent Runtime / Trading Worker。
"""

from __future__ import annotations

import argparse

import structlog
import uvicorn

from astra_trade import __version__
from astra_trade.apps.supervisor.api import create_app
from astra_trade.apps.supervisor.instance import SupervisorInstance
from astra_trade.apps.supervisor.manager import ProcessManager
from astra_trade.libs.common.config import get_settings
from astra_trade.libs.common.ipc.token import delete_token, ensure_token
from astra_trade.libs.common.logging import configure_logging
from astra_trade.libs.common.paths import ensure_runtime_dirs


def build_parser() -> argparse.ArgumentParser:
    """构建 Supervisor 命令行参数解析器。

    Returns:
        配置好命令行参数的解析器。
    """
    parser = argparse.ArgumentParser(
        prog="astra-supervisor",
        description="AstraTrade AI 后台进程管理器",
    )
    parser.add_argument("--host", default=None, help="监听地址，默认取配置")
    parser.add_argument("--port", type=int, default=None, help="监听端口，默认取配置")
    parser.add_argument(
        "--no-processes",
        action="store_true",
        help="只启动 API，不拉起 Agent/Worker（调试用）",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Supervisor 主入口，返回进程退出码。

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
    instance = SupervisorInstance(settings.pid_path)
    if not instance.acquire():
        log.error(
            "supervisor.already_running",
            pid=instance.pid,
            message="已有 Supervisor 实例在运行",
        )
        return 1

    # 直接启动 Supervisor 时也确保迁移完成；Launcher 启动时已提前执行。
    try:
        from astra_trade.libs.storage.migrate import upgrade

        upgrade()
    except Exception as exc:
        instance.release()
        log.error("supervisor.migration_failed", error=str(exc))
        return 1

    # ---------- 令牌与进程管理 ----------
    token = ensure_token(settings.token_path)
    manager = ProcessManager(settings, token)
    app = create_app(manager, token, start_processes=not args.no_processes)

    try:
        log.info(
            "supervisor.start",
            app=settings.app_name,
            environment=settings.environment,
            version=__version__,
            host=settings.api_host,
            port=settings.api_port,
            pid=instance.pid,
        )
        # Uvicorn 负责 HTTP/WebSocket 服务；lifespan 负责子进程启停。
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
        log.info("supervisor.stop", pid=instance.pid)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
