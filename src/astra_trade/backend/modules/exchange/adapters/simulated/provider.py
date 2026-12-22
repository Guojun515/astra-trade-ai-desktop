"""模拟交易实现：本地撮合，不访问交易所的私有接口。

模拟账户与实盘账户共用交易所的公共行情（见
:class:`astra_trade.backend.modules.exchange.adapters.hub.ExchangeMarketHub`），因此模拟盘看到的价格、
K 线与 ATR 与实盘完全一致；差异只在交易侧：下单、撤单、持仓与余额全部
由 :class:`astra_trade.backend.modules.exchange.adapters.simulated.trading.SimulatedTradingAdapter`
在本地完成，不签名、不调用私有 REST。

该实现以通配交易所编码注册，任意交易所的模拟账户都可以直接复用。
"""

from __future__ import annotations

from astra_trade.backend.infra.ports import MarketDataPort, TradingAdapter
from astra_trade.backend.modules.exchange.adapters.base import ProviderContext, TradingSession
from astra_trade.backend.modules.exchange.adapters.registry import DEMO_MODE, WILDCARD_EXCHANGE
from astra_trade.backend.modules.exchange.adapters.simulated.trading import SimulatedTradingAdapter
from astra_trade.common.domain.exchange import IMPLEMENTED_ACCOUNT_TYPES
from astra_trade.common.domain.trading import ExchangeOrder


class SimulatedTradingSession:
    """模拟交易会话：只负责本地撮合，行情由交易所公共部分注入。"""

    def __init__(self, adapter: SimulatedTradingAdapter) -> None:
        """保存本地撮合适配器。"""
        self._adapter = adapter

    @property
    def adapter(self) -> TradingAdapter:
        """返回本地撮合适配器。"""
        return self._adapter

    async def sync_position_mode(self) -> None:
        """模拟账户没有持仓模式接口，空操作即可。"""

    async def poll_fills(self) -> list[ExchangeOrder]:
        """撮合价格已穿越的本地挂单。"""
        return await self._adapter.poll_fills()

    async def aclose(self) -> None:
        """模拟实现不持有连接，无需释放。"""


class SimulatedTradingProvider:
    """模拟交易提供者，适用于任意交易所的模拟账户。"""

    exchange_code = WILDCARD_EXCHANGE
    mode = DEMO_MODE
    requires_credentials = False
    supported_account_types = IMPLEMENTED_ACCOUNT_TYPES

    def build_trading(self, context: ProviderContext, market: MarketDataPort) -> TradingSession:
        """构建模拟交易会话：行情取交易所公共行情，状态写入独立 JSON 文件。"""
        adapter = SimulatedTradingAdapter(
            market,
            context.demo_balance_provider,
            account_id=context.config.account_id,
            exchange_id=context.config.exchange_id,
            trading_enabled=context.config.trading_enabled,
            # 目录沿用 ``demo``，避免升级后丢失既有模拟持仓与订单状态。
            state_path=(
                context.settings.data_dir / "demo" / f"account_{context.config.account_id}.json"
            ),
        )
        return SimulatedTradingSession(adapter)


__all__ = ["SimulatedTradingProvider", "SimulatedTradingSession"]
