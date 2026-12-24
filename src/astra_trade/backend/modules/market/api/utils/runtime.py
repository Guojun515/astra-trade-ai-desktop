"""行情路由交易运行时获取辅助。"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from astra_trade.backend.infra.context import GatewayContext


def require_runtime(ctx: GatewayContext) -> Any:
    """读取交易运行时（提供行情源与缓存）；未注入时抛出 503。"""
    if ctx.worker_runtime is None:
        raise HTTPException(status_code=503, detail="后台服务暂不可用: 未注入交易运行时")
    return ctx.worker_runtime
