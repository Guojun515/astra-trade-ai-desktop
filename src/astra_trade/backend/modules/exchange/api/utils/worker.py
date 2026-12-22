"""交易运行时重新加载辅助。"""

from __future__ import annotations

from contextlib import suppress

from astra_trade.backend.infra.context import GatewayContext


async def reload_worker(ctx: GatewayContext) -> None:
    """配置变更后尽力通知交易运行时重新加载账户。"""
    with suppress(Exception):
        runtime = ctx.worker_runtime
        if runtime is not None and hasattr(runtime, "reload"):
            await runtime.reload()
