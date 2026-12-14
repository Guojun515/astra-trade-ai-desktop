"""交易所 Provider 协议。"""

from __future__ import annotations

from typing import Protocol

from astra_trade.libs.domain.trading import ExchangeOrder
from astra_trade.libs.exchange.market import ExchangeMarket
from astra_trade.libs.exchange.provider_context import ProviderContext
from astra_trade.libs.market.ports import MarketDataPort
from astra_trade.libs.trading.adapters.base import TradingAdapter


class TradingSession(Protocol):
    """单个账户的交易实现。"""

    @property
    def adapter(self) -> TradingAdapter: ...

    async def sync_position_mode(self) -> None: ...

    async def poll_fills(self) -> list[ExchangeOrder]: ...

    async def aclose(self) -> None: ...


class MarketProvider(Protocol):
    """实盘与模拟账户共享的交易所级行情实现。"""

    exchange_code: str

    def build_market(self, context: ProviderContext) -> ExchangeMarket: ...


class TradingProvider(Protocol):
    """按交易所与实盘/模拟模式选择的交易实现。"""

    exchange_code: str
    mode: str
    requires_credentials: bool
    supported_account_types: frozenset[str]

    def build_trading(self, context: ProviderContext, market: MarketDataPort) -> TradingSession: ...


__all__ = ["MarketProvider", "TradingProvider", "TradingSession"]
