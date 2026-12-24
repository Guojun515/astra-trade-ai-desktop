"""Agent 运行时重新加载辅助。"""

from __future__ import annotations

from contextlib import suppress

from astra_trade.backend.infra.context import GatewayContext


async def reload_agent(ctx: GatewayContext) -> None:
    """配置变更后尽力通知 Agent 运行时重新加载。"""
    with suppress(Exception):
        agent = ctx.agent_runtime
        if agent is not None and hasattr(agent, "reload"):
            await agent.reload()
