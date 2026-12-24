"""交易所 Provider 注册表与工厂。

* 行情按交易所选择，同一交易所的实盘与模拟账户共享同一个行情提供者；
* 交易按交易所与模式（实盘/模拟）选择，模拟实现以通配交易所编码注册；
* 承载提供者模式常量，并重导出注册表使用的上下文 DTO 与统一异常。
"""

from __future__ import annotations

from astra_trade.backend.infra.ports import MarketDataPort
from astra_trade.backend.modules.exchange.adapters.base import (
    MarketProvider,
    ProviderContext,
    TradingProvider,
    TradingSession,
    UnsupportedExchangeError,
)
from astra_trade.backend.modules.exchange.adapters.market import ExchangeMarket
from astra_trade.common.domain.account import ExchangeAccountConfig

LIVE_MODE = "live"
DEMO_MODE = "demo"
MODE_LABELS: dict[str, str] = {LIVE_MODE: "实盘", DEMO_MODE: "模拟"}
WILDCARD_EXCHANGE = "*"


class ExchangeProviderRegistry:
    """按交易所选择行情实现，并按模式选择交易实现。"""

    def __init__(self) -> None:
        """初始化空的行情与交易提供者注册表。"""
        self._markets: dict[str, MarketProvider] = {}
        self._trading: dict[tuple[str, str], TradingProvider] = {}

    def register_market(self, provider: MarketProvider) -> None:
        """注册交易所级行情提供者。"""
        self._markets[provider.exchange_code.lower()] = provider

    def register_trading(self, provider: TradingProvider) -> None:
        """按交易所与模式注册交易提供者。"""
        self._trading[(provider.exchange_code.lower(), provider.mode)] = provider

    def market_provider(self, config: ExchangeAccountConfig) -> MarketProvider:
        """解析账户所属交易所的行情提供者。"""
        code = config.exchange.exchange_code.lower()
        provider = self._markets.get(code)
        if provider is None:
            implemented = ", ".join(sorted(self._markets)) or "无"
            raise UnsupportedExchangeError(
                f"暂不支持交易所 {code} 的行情实现，目前实现: {implemented}"
            )
        return provider

    def trading_provider(self, config: ExchangeAccountConfig) -> TradingProvider:
        """按账户模式与账户类型解析交易提供者。"""
        provider = self._lookup_trading(config)
        if config.account_type not in provider.supported_account_types:
            raise UnsupportedExchangeError(
                f"暂不支持账户类型 {config.account_type}，目前实现: "
                f"{', '.join(sorted(provider.supported_account_types))}"
            )
        return provider

    def build_market(self, context: ProviderContext) -> ExchangeMarket:
        """按上下文构建交易所公共行情会话。"""
        return self.market_provider(context.config).build_market(context)

    def build_trading(self, context: ProviderContext, market: MarketDataPort) -> TradingSession:
        """按上下文与公共行情构建交易会话。"""
        return self.trading_provider(context.config).build_trading(context, market)

    def requires_credentials(self, config: ExchangeAccountConfig) -> bool:
        """判断账户是否需要交易所凭证；未实现的交易所按需要凭证处理。"""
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
    """构建默认注册表：HTX 行情与实盘交易，以及通配模拟交易。"""
    from astra_trade.backend.modules.exchange.adapters.htx import (
        HtxLiveTradingProvider,
        HtxMarketProvider,
    )
    from astra_trade.backend.modules.exchange.adapters.simulated import SimulatedTradingProvider

    registry = ExchangeProviderRegistry()
    registry.register_market(HtxMarketProvider())
    registry.register_trading(HtxLiveTradingProvider())
    registry.register_trading(SimulatedTradingProvider())
    return registry


__all__ = [
    "DEMO_MODE",
    "LIVE_MODE",
    "MODE_LABELS",
    "WILDCARD_EXCHANGE",
    "ExchangeProviderRegistry",
    "ProviderContext",
    "UnsupportedExchangeError",
    "default_provider_registry",
]
