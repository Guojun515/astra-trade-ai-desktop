"""交易所实现提供者：标准接口与实盘/模拟的策略选择。

职责按「交易所」与「账户」拆分：

* **行情是交易所的公共部分**：:class:`MarketProvider` 按交易所编码提供，
  与账户是否模拟无关，实盘账户与模拟账户共用同一份行情（实例由
  :class:`astra_trade.exchange.hub.ExchangeMarketHub` 按交易所共享）。
* **交易实现按模式区分**：:class:`TradingProvider` 按「交易所 + 实盘/模拟」
  选择，向上暴露 :class:`TradingSession`（下单适配器、持仓模式同步、
  本地撮合与生命周期）。

新增交易所时注册一行行情实现与实盘交易实现；模拟交易由通用的
:class:`astra_trade.exchange.simulated.SimulatedTradingProvider` 以通配编码兜底。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.common.config import Settings
from astra_trade.exchange.market import ExchangeMarket
from astra_trade.market.ports import MarketDataPort
from astra_trade.trading.account.config import ExchangeAccountConfig
from astra_trade.trading.adapters.base import TradingAdapter
from astra_trade.trading.domain import ExchangeOrder

# 交易实现模式：实盘访问交易所接口，模拟完全本地实现。
LIVE_MODE = "live"
DEMO_MODE = "demo"
MODE_LABELS: dict[str, str] = {LIVE_MODE: "实盘", DEMO_MODE: "模拟"}
# 模拟交易实现以通配交易所编码注册，任意交易所的模拟账户都能直接使用。
WILDCARD_EXCHANGE = "*"


class UnsupportedExchangeError(RuntimeError):
    """暂未实现该交易所、账户类型或模式。"""


class TradingSession(Protocol):
    """一个账户的交易实现；实盘与模拟提供完全相同的接口。

    Note:
        行情不在此接口内：行情由交易所公共部分提供，模拟账户也使用
        真实公共行情，只有下单、持仓、余额与撮合是本地实现。
    """

    @property
    def adapter(self) -> TradingAdapter:
        """交易执行适配器。"""
        ...

    async def sync_position_mode(self) -> None:
        """把账户持仓模式同步到交易所；模拟实现为空操作。"""
        ...

    async def poll_fills(self) -> list[ExchangeOrder]:
        """撮合本地挂单并返回状态变化的订单；实盘实现恒返回空列表。"""
        ...

    async def aclose(self) -> None:
        """释放底层连接；模拟实现为空操作。"""
        ...


@dataclass(frozen=True, slots=True)
class ProviderContext:
    """构建实现时所需的依赖。

    Attributes:
        settings: 系统设置（数据目录、默认连接地址等）。
        config: 账户配置，包含交易所、模式与账户类型。
        session_factory: 数据库会话工厂；模拟适配器读取虚拟资金时使用。
    """

    settings: Settings
    config: ExchangeAccountConfig
    session_factory: async_sessionmaker[AsyncSession]


class MarketProvider(Protocol):
    """交易所公共行情提供者（策略），实盘与模拟账户共用。"""

    exchange_code: str

    def build_market(self, context: ProviderContext) -> ExchangeMarket:
        """构建该交易所的公共行情会话。"""
        ...


class TradingProvider(Protocol):
    """交易实现提供者（策略），按实盘/模拟区分。"""

    exchange_code: str
    mode: str
    requires_credentials: bool
    supported_account_types: frozenset[str]

    def build_trading(self, context: ProviderContext, market: MarketDataPort) -> TradingSession:
        """按账户配置构建交易实现；``market`` 来自交易所公共行情。"""
        ...


class ExchangeProviderRegistry:
    """按交易所选择行情实现，按「交易所 + 模式」选择交易实现。"""

    def __init__(self) -> None:
        """创建空注册表。"""
        self._markets: dict[str, MarketProvider] = {}
        self._trading: dict[tuple[str, str], TradingProvider] = {}

    # ------------------------------------------------------------------
    # 注册
    # ------------------------------------------------------------------
    def register_market(self, provider: MarketProvider) -> None:
        """注册交易所公共行情实现；相同编码后注册者覆盖先注册者。"""
        self._markets[provider.exchange_code.lower()] = provider

    def register_trading(self, provider: TradingProvider) -> None:
        """注册交易实现；相同键后注册者覆盖先注册者。"""
        self._trading[(provider.exchange_code.lower(), provider.mode)] = provider

    # ------------------------------------------------------------------
    # 解析与构建
    # ------------------------------------------------------------------
    def market_provider(self, config: ExchangeAccountConfig) -> MarketProvider:
        """按交易所编码选择行情实现；模拟与实盘账户解析结果一致。"""
        code = config.exchange.exchange_code.lower()
        provider = self._markets.get(code)
        if provider is None:
            implemented = ", ".join(sorted(self._markets)) or "无"
            raise UnsupportedExchangeError(
                f"暂不支持交易所 {code} 的行情实现，目前实现: {implemented}"
            )
        return provider

    def trading_provider(self, config: ExchangeAccountConfig) -> TradingProvider:
        """按账户配置选择交易实现并校验账户类型。"""
        provider = self._lookup_trading(config)
        if config.account_type not in provider.supported_account_types:
            raise UnsupportedExchangeError(
                f"暂不支持账户类型 {config.account_type}，目前实现: "
                f"{', '.join(sorted(provider.supported_account_types))}"
            )
        return provider

    def build_market(self, context: ProviderContext) -> ExchangeMarket:
        """构建该交易所的公共行情（调用方负责复用与释放）。"""
        return self.market_provider(context.config).build_market(context)

    def build_trading(self, context: ProviderContext, market: MarketDataPort) -> TradingSession:
        """为账户构建交易实现，行情取自交易所公共部分。"""
        return self.trading_provider(context.config).build_trading(context, market)

    def requires_credentials(self, config: ExchangeAccountConfig) -> bool:
        """该账户是否必须有 API 凭证才能启动；无可用实现时按需要凭证处理。"""
        try:
            return self.trading_provider(config).requires_credentials
        except UnsupportedExchangeError:
            return True

    # ------------------------------------------------------------------
    # 内部实现
    # ------------------------------------------------------------------
    def _lookup_trading(self, config: ExchangeAccountConfig) -> TradingProvider:
        """先按交易所编码精确匹配，再回退到通配实现。"""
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
    """注册内置实现：HTX 公共行情 + HTX 实盘交易 + 通用模拟交易。"""
    # 延迟导入，避免 exchange 包与 trading/market 包在模块加载时互相依赖。
    from astra_trade.exchange.htx.market import HtxMarketProvider
    from astra_trade.exchange.htx.trading.provider import HtxLiveTradingProvider
    from astra_trade.exchange.simulated import SimulatedTradingProvider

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
    "MarketProvider",
    "ProviderContext",
    "TradingProvider",
    "TradingSession",
    "UnsupportedExchangeError",
    "default_provider_registry",
]
