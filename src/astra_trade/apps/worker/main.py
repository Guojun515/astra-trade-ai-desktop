"""Trading Worker 进程入口。

职责（Phase 4–7 完善）：
1. 统一交易执行，所有下单/撤单/平仓的唯一入口；
2. 订单、持仓、账户状态管理与启动对账；
3. 独立风控与强制止损；
4. 运行 DIRECT / GRID 策略，Agent 离线时仍持续保护仓位。

Phase 2 起支持 ``--port``：启动本地健康检查服务，供 Supervisor 探测。
"""

from __future__ import annotations

import argparse
import os

import structlog

from astra_trade import __version__
from astra_trade.libs.common.config import get_settings
from astra_trade.libs.common.logging import configure_logging


def build_parser() -> argparse.ArgumentParser:
    """构建 Trading Worker 命令行参数解析器。

    Returns:
        配置好健康检查端口参数的解析器。
    """
    parser = argparse.ArgumentParser(
        prog="astra-worker",
        description="AstraTrade AI Trading Worker",
    )
    parser.add_argument("--port", type=int, default=None, help="健康检查端口")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Trading Worker 主入口，返回进程退出码。

    Args:
        argv: 命令行参数；None 时读取 ``sys.argv``。

    Returns:
        0 表示正常退出，非 0 表示缺少令牌等启动失败。
    """
    args = build_parser().parse_args(argv)
    settings = get_settings()
    configure_logging()
    log = structlog.get_logger(__name__)

    log.info(
        "worker.start",
        app=settings.app_name,
        environment=settings.environment,
        version=__version__,
        pid=os.getpid(),
    )

    if args.port:
        token = os.environ.get("ASTRA_INTERNAL_TOKEN", "")
        if not token:
            log.error("worker.token_missing", message="缺少 ASTRA_INTERNAL_TOKEN")
            return 1

        # 延迟导入，未启用 API 时不加载 Web/交易依赖。
        from astra_trade.apps.worker.api import run_worker_server
        from astra_trade.apps.worker.runtime import build_default_runtime

        runtime = build_default_runtime(settings)
        log.info("worker.api_server", port=args.port)
        run_worker_server(runtime, token, args.port)
    else:
        # 单独运行且未指定端口时，保持骨架启动行为。
        log.info("worker.skeleton", message="Trading Worker 骨架已就绪")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
