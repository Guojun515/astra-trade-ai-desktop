"""Agent Runtime 进程入口。

职责（Phase 8 完善）：
1. 运行 LLM + LangGraph 分析工作流；
2. 通过 MCP 工具读取行情、账户、持仓并生成策略；
3. 所有交易动作提交给 Trading Worker，绝不直连交易所。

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
    """构建 Agent Runtime 命令行参数解析器。

    Returns:
        配置好健康检查端口参数的解析器。
    """
    parser = argparse.ArgumentParser(
        prog="astra-agent",
        description="AstraTrade AI Agent Runtime",
    )
    parser.add_argument("--port", type=int, default=None, help="健康检查端口")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Agent Runtime 主入口，返回进程退出码。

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
        "agent.start",
        app=settings.app_name,
        environment=settings.environment,
        version=__version__,
        pid=os.getpid(),
    )

    if args.port:
        token = os.environ.get("ASTRA_INTERNAL_TOKEN", "")
        if not token:
            log.error("agent.token_missing", message="缺少 ASTRA_INTERNAL_TOKEN")
            return 1

        from astra_trade.apps.agent.runtime.app import AgentRuntime, run_agent_server

        runtime = AgentRuntime(settings)
        log.info(
            "agent.api_server",
            port=args.port,
            enabled=runtime.enabled,
            langgraph=runtime.uses_langgraph,
        )
        run_agent_server(runtime, token, args.port)
    else:
        # 单独运行且未指定端口时，保持骨架启动行为。
        log.info("agent.skeleton", message="Agent Runtime 骨架已就绪")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
