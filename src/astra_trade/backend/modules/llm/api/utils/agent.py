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


async def reload_llm_runtimes(ctx: GatewayContext) -> None:
    """模型或任务绑定变更后，刷新缓存了模型客户端的 Agent 与舆情运行时。"""
    await reload_agent(ctx)
    with suppress(Exception):
        intel = ctx.intel_runtime
        if intel is not None and hasattr(intel, "reload_llm"):
            await intel.reload_llm()
