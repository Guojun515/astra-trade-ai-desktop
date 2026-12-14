"""Exchange provider registry."""

from __future__ import annotations

from astra_trade.exchange.market import ExchangeMarket
from astra_trade.exchange.provider_constants import (
    DEMO_MODE,
    LIVE_MODE,
    MODE_LABELS,
    WILDCARD_EXCHANGE,
)
from astra_trade.exchange.provider_context import ProviderContext
from astra_trade.exchange.provider_protocols import (
    MarketProvider,
    TradingProvider,
    TradingSession,
)
from astra_trade.market.ports import MarketDataPort
from astra_trade.trading.account.config import ExchangeAccountConfig


class UnsupportedExchangeError(RuntimeError):
    """Missing exchange, account type, or trading mode implementation."""


class ExchangeProviderRegistry:
    """Select market implementation by exchange and trading implementation by mode."""

    def __init__(self) -> None:
        self._markets: dict[str, MarketProvider] = {}
        self._trading: dict[tuple[str, str], TradingProvider] = {}

    def register_market(self, provider: MarketProvider) -> None:
        self._markets[provider.exchange_code.lower()] = provider

    def register_trading(self, provider: TradingProvider) -> None:
        self._trading[(provider.exchange_code.lower(), provider.mode)] = provider

    def market_provider(self, config: ExchangeAccountConfig) -> MarketProvider:
        code = config.exchange.exchange_code.lower()
        provider = self._markets.get(code)
        if provider is None:
            implemented = ", ".join(sorted(self._markets)) or "无"
            raise UnsupportedExchangeError(f"暂不支持交易所 {code} 的行情实现，目前实现: {implemented}")
        return provider

    def trading_provider(self, config: ExchangeAccountConfig) -> TradingProvider:
        provider = self._lookup_trading(config)
        if config.account_type not in provider.supported_account_types:
            raise UnsupportedExchangeError(
                f"暂不支持账户类型 {config.account_type}，目前实现: "
                f"{', '.join(sorted(provider.supported_account_types))}"
            )
        return provider

    def build_market(self, context: ProviderContext) -> ExchangeMarket:
        return self.market_provider(context.config).build_market(context)

    def build_trading(self, context: ProviderContext, market: MarketDataPort) -> TradingSession:
        return self.trading_provider(context.config).build_trading(context, market)

    def requires_credentials(self, config: ExchangeAccountConfig) -> bool:
        try:
            return self.trading_provider(config).requires_credentials
        except UnsupportedExchangeError:
            return True

    def _lookup_trading(self, config: ExchangeAccountConfig) -> TradingProvider:
        code = config.exchange.exchange_code.lower()
        mode = DEMO_MODE if config.demo else LIVE_MODE
        provider = self._trading.get((code, mode)) or self._trading.get((WILDCARD_EXCHANGE, mode))
        if provider is not None:
            return provider
        label = MODE_LABELS.get(mode, mode)
        implemented = (
            ", ".join(sorted({key[0] for key in self._trading if key[0] != WILDCARD_EXCHANGE}))
            or "无"
        )
        raise UnsupportedExchangeError(
            f"暂不支持交易所 {code} 的{label}交易实现，目前实现: {implemented}"
        )


def default_provider_registry() -> ExchangeProviderRegistry:
    from astra_trade.exchange.htx.market import HtxMarketProvider
    from astra_trade.exchange.htx.trading.provider import HtxLiveTradingProvider
    from astra_trade.exchange.simulated import SimulatedTradingProvider

    registry = ExchangeProviderRegistry()
    registry.register_market(HtxMarketProvider())
    registry.register_trading(HtxLiveTradingProvider())
    registry.register_trading(SimulatedTradingProvider())
    return registry


__all__ = [
    "ExchangeProviderRegistry",
    "UnsupportedExchangeError",
    "default_provider_registry",
]
