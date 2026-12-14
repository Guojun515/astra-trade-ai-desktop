"""Exchange provider protocols."""

from __future__ import annotations

from typing import Protocol

from astra_trade.exchange.market import ExchangeMarket
from astra_trade.exchange.provider_context import ProviderContext
from astra_trade.market.ports import MarketDataPort
from astra_trade.trading.adapters.base import TradingAdapter
from astra_trade.trading.domain import ExchangeOrder


class TradingSession(Protocol):
    """Trading implementation for one account."""

    @property
    def adapter(self) -> TradingAdapter:
        ...

    async def sync_position_mode(self) -> None:
        ...

    async def poll_fills(self) -> list[ExchangeOrder]:
        ...

    async def aclose(self) -> None:
        ...


class MarketProvider(Protocol):
    """Exchange-wide market implementation shared by live and demo accounts."""

    exchange_code: str

    def build_market(self, context: ProviderContext) -> ExchangeMarket:
        ...


class TradingProvider(Protocol):
    """Trading implementation selected by exchange and live/demo mode."""

    exchange_code: str
    mode: str
    requires_credentials: bool
    supported_account_types: frozenset[str]

    def build_trading(self, context: ProviderContext, market: MarketDataPort) -> TradingSession:
        ...


__all__ = ["MarketProvider", "TradingProvider", "TradingSession"]
