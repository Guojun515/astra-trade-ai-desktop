"""HTX 行情实现：公共行情数据源与提供者。

对外只暴露 :class:`HtxMarketData` 与 :class:`HtxMarketProvider`；
底层 REST/WebSocket 接入位于 :mod:`astra_trade.backend.modules.exchange.adapters.htx.client`。
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.exchange.adapters.htx.market.feed import (
        HtxMarketData as HtxMarketData,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.market.provider import (
        HtxMarketProvider as HtxMarketProvider,
    )

_EXPORT_MODULES: dict[str, str] = {
    "HtxMarketData": "astra_trade.backend.modules.exchange.adapters.htx.market.feed",
    "HtxMarketProvider": "astra_trade.backend.modules.exchange.adapters.htx.market.provider",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "HtxMarketData",
    "HtxMarketProvider",
]
