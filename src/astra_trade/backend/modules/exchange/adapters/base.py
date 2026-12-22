"""交易所适配层协议、统一异常与共享上下文。

包含两部分：

* Provider 协议：行情按交易所共享、交易按实盘/模拟选择，以及构建提供者所需的上下文 DTO；
* 统一的交易所不支持异常。

交易适配器复用 ``backend.infra.ports`` 的统一端口。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from astra_trade.backend.infra.ports import MarketDataPort, TradingAdapter
from astra_trade.backend.modules.exchange.adapters.market import ExchangeMarket
from astra_trade.common.config import Settings
from astra_trade.common.domain.account import ExchangeAccountConfig
from astra_trade.common.domain.trading import ExchangeOrder


class TradingSession(Protocol):
    """单个账户的交易实现。"""

    @property
    def adapter(self) -> TradingAdapter:
        """返回统一交易适配器。"""
        ...

    async def sync_position_mode(self) -> None:
        """把账户持仓模式同步到交易所。"""
        ...

    async def poll_fills(self) -> list[ExchangeOrder]:
        """轮询本地撮合或交易所回报产生的成交变化。"""
        ...

    async def aclose(self) -> None:
        """释放交易会话持有的连接；重复调用安全。"""
        ...


class MarketProvider(Protocol):
    """实盘与模拟账户共享的交易所级行情实现。"""

    exchange_code: str

    def build_market(self, context: ProviderContext) -> ExchangeMarket:
        """按上下文构建该交易所的公共行情会话。"""
        ...


class TradingProvider(Protocol):
    """按交易所与实盘/模拟模式选择的交易实现。"""

    exchange_code: str
    mode: str
    requires_credentials: bool
    supported_account_types: frozenset[str]

    def build_trading(self, context: ProviderContext, market: MarketDataPort) -> TradingSession:
        """按上下文与公共行情构建交易会话。"""
        ...


class UnsupportedExchangeError(RuntimeError):
    """缺少交易所、账户类型或交易模式实现。"""


@dataclass(frozen=True, slots=True)
class ProviderContext:
    """构建交易所实现所需的依赖。

    Attributes:
        settings: 全局配置。
        config: 当前交易所账户配置。
        demo_balance_provider: 读取模拟账户虚拟资金的回调；缺省时按 0 处理。
    """

    settings: Settings
    config: ExchangeAccountConfig
    demo_balance_provider: Callable[[], Awaitable[Decimal]] | None = None


__all__ = [
    "MarketProvider",
    "ProviderContext",
    "TradingAdapter",
    "TradingProvider",
    "TradingSession",
    "UnsupportedExchangeError",
]
