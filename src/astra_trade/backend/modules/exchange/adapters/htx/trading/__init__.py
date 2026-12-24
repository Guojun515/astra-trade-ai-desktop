"""HTX 实盘交易实现：永续合约适配器与实盘交易会话。

对外暴露 :class:`HtxPerpAdapter`、:class:`HtxLiveTradingSession` 与
:class:`HtxLiveTradingProvider`；行情不在这里，见
:mod:`astra_trade.backend.modules.exchange.adapters.htx.market`。
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.exchange.adapters.htx.trading.perp import (
        HtxPerpAdapter as HtxPerpAdapter,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.trading.provider import (
        HtxLiveTradingProvider as HtxLiveTradingProvider,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.trading.provider import (
        HtxLiveTradingSession as HtxLiveTradingSession,
    )

_EXPORT_MODULES: dict[str, str] = {
    "HtxLiveTradingProvider": "astra_trade.backend.modules.exchange.adapters.htx.trading.provider",
    "HtxLiveTradingSession": "astra_trade.backend.modules.exchange.adapters.htx.trading.provider",
    "HtxPerpAdapter": "astra_trade.backend.modules.exchange.adapters.htx.trading.perp",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "HtxLiveTradingProvider",
    "HtxLiveTradingSession",
    "HtxPerpAdapter",
]
