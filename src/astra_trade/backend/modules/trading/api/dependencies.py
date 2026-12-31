"""交易模块 API 依赖注入。"""

from __future__ import annotations

from astra_trade.backend.infra.http import (
    get_manager,
    get_optional_agent_runtime,
    get_trading_runtime,
)
from astra_trade.backend.modules.exchange import service as _exchange_service


async def resolve_account_key(account_id: int | None = None) -> str | None:
    """把账户主键解析为运行时键。"""
    return await _exchange_service.account_key(account_id)


__all__ = [
    "get_manager",
    "get_optional_agent_runtime",
    "get_trading_runtime",
    "resolve_account_key",
]
