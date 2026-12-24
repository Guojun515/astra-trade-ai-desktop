"""交易所适配层。

顶层模块与交易所无关：

* :mod:`.base`：交易会话 / 行情与交易 Provider 协议、统一异常与提供者上下文 DTO（并重导出 ``infra.ports`` 的统一端口）；
* :mod:`.registry`：Provider 注册表与工厂（模式常量、按交易所/模式选择实现）；
* :mod:`.market`：交易所公共行情会话（实盘与模拟账户共用）；
* :mod:`.hub`：按交易所共享行情实例并管理生命周期。

跨交易所的领域数据传输对象位于 :mod:`astra_trade.backend.modules.exchange.models.dto`。
具体交易所实现位于子包：:mod:`.htx`（``provider`` / ``client`` / ``common`` / ``market`` / ``trading``）
与 :mod:`.simulated`（``trading`` 本地撮合 / ``provider``）。
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.exchange.adapters.base import (
        ProviderContext as ProviderContext,
    )
    from astra_trade.backend.modules.exchange.adapters.base import TradingAdapter as TradingAdapter
    from astra_trade.backend.modules.exchange.adapters.base import (
        TradingSession as TradingSession,
    )
    from astra_trade.backend.modules.exchange.adapters.base import (
        UnsupportedExchangeError as UnsupportedExchangeError,
    )
    from astra_trade.backend.modules.exchange.adapters.htx import (
        HtxWebSocketClient as HtxWebSocketClient,
    )
    from astra_trade.backend.modules.exchange.adapters.htx import (
        HtxWsMessage as HtxWsMessage,
    )
    from astra_trade.backend.modules.exchange.adapters.htx import (
        normalize_kline_period as normalize_kline_period,
    )
    from astra_trade.backend.modules.exchange.adapters.hub import (
        ExchangeMarketHub as ExchangeMarketHub,
    )
    from astra_trade.backend.modules.exchange.adapters.market import (
        ExchangeMarket as ExchangeMarket,
    )
    from astra_trade.backend.modules.exchange.adapters.registry import (
        ExchangeProviderRegistry as ExchangeProviderRegistry,
    )
    from astra_trade.backend.modules.exchange.adapters.registry import (
        default_provider_registry as default_provider_registry,
    )
    from astra_trade.backend.modules.exchange.models.dto import Kline as Kline
    from astra_trade.backend.modules.exchange.models.dto import SymbolInfo as SymbolInfo
    from astra_trade.backend.modules.exchange.models.dto import Ticker as Ticker

_EXPORT_MODULES: dict[str, str] = {
    "ExchangeMarket": "astra_trade.backend.modules.exchange.adapters.market",
    "ExchangeMarketHub": "astra_trade.backend.modules.exchange.adapters.hub",
    "ExchangeProviderRegistry": "astra_trade.backend.modules.exchange.adapters.registry",
    "HtxWebSocketClient": "astra_trade.backend.modules.exchange.adapters.htx",
    "HtxWsMessage": "astra_trade.backend.modules.exchange.adapters.htx",
    "Kline": "astra_trade.backend.modules.exchange.models.dto",
    "ProviderContext": "astra_trade.backend.modules.exchange.adapters.base",
    "SymbolInfo": "astra_trade.backend.modules.exchange.models.dto",
    "Ticker": "astra_trade.backend.modules.exchange.models.dto",
    "TradingAdapter": "astra_trade.backend.modules.exchange.adapters.base",
    "TradingSession": "astra_trade.backend.modules.exchange.adapters.base",
    "UnsupportedExchangeError": "astra_trade.backend.modules.exchange.adapters.base",
    "default_provider_registry": "astra_trade.backend.modules.exchange.adapters.registry",
    "normalize_kline_period": "astra_trade.backend.modules.exchange.adapters.htx",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "ExchangeMarket",
    "ExchangeMarketHub",
    "ExchangeProviderRegistry",
    "HtxWebSocketClient",
    "HtxWsMessage",
    "Kline",
    "ProviderContext",
    "SymbolInfo",
    "Ticker",
    "TradingAdapter",
    "TradingSession",
    "UnsupportedExchangeError",
    "default_provider_registry",
    "normalize_kline_period",
]
