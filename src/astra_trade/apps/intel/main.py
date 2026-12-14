"""Intel Worker 进程入口。"""

from __future__ import annotations

import argparse
import os

import structlog

from astra_trade import __version__
from astra_trade.libs.common.config import get_settings
from astra_trade.libs.common.logging import configure_logging


def build_parser() -> argparse.ArgumentParser:
    """构建 Intel Worker 命令行参数解析器。"""
    parser = argparse.ArgumentParser(
        prog="astra-intel",
        description="AstraTrade AI Intel Worker",
    )
    parser.add_argument("--port", type=int, default=None, help="健康检查与 HTTP API 端口")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Intel Worker 主入口，返回进程退出码。"""
    args = build_parser().parse_args(argv)
    settings = get_settings()
    configure_logging()
    log = structlog.get_logger(__name__)

    log.info(
        "intel.start",
        app=settings.app_name,
        environment=settings.environment,
        version=__version__,
        pid=os.getpid(),
    )

    if args.port:
        token = os.environ.get("ASTRA_INTERNAL_TOKEN", "")
        if not token:
            log.error("intel.token_missing", message="缺少 ASTRA_INTERNAL_TOKEN")
            return 1

        from astra_trade.apps.intel.api.app import run_intel_server
        from astra_trade.apps.intel.runtime import IntelRuntime

        runtime = IntelRuntime(settings)
        run_intel_server(runtime, token, args.port)
    else:
        log.info("intel.skeleton", message="Intel Worker 骨架已就绪")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
