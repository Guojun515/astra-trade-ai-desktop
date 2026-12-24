"""HTX 底层 REST 与 WebSocket 客户端。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.exchange.adapters.htx.client.rest import (
        HtxRestClient as HtxRestClient,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.client.rest import (
        normalize_kline_period as normalize_kline_period,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.client.ws import (
        HtxWebSocketClient as HtxWebSocketClient,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.client.ws import (
        HtxWsMessage as HtxWsMessage,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.client.ws import (
        depth_topic as depth_topic,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.client.ws import (
        kline_topic as kline_topic,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.client.ws import (
        ticker_topic as ticker_topic,
    )
    from astra_trade.backend.modules.exchange.adapters.htx.client.ws import (
        trade_topic as trade_topic,
    )

_EXPORT_MODULES: dict[str, str] = {
    "HtxRestClient": "astra_trade.backend.modules.exchange.adapters.htx.client.rest",
    "HtxWebSocketClient": "astra_trade.backend.modules.exchange.adapters.htx.client.ws",
    "HtxWsMessage": "astra_trade.backend.modules.exchange.adapters.htx.client.ws",
    "depth_topic": "astra_trade.backend.modules.exchange.adapters.htx.client.ws",
    "kline_topic": "astra_trade.backend.modules.exchange.adapters.htx.client.ws",
    "normalize_kline_period": "astra_trade.backend.modules.exchange.adapters.htx.client.rest",
    "ticker_topic": "astra_trade.backend.modules.exchange.adapters.htx.client.ws",
    "trade_topic": "astra_trade.backend.modules.exchange.adapters.htx.client.ws",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "HtxRestClient",
    "HtxWebSocketClient",
    "HtxWsMessage",
    "depth_topic",
    "kline_topic",
    "normalize_kline_period",
    "ticker_topic",
    "trade_topic",
]
