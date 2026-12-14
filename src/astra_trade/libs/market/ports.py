"""行情数据源标准接口。

实盘行情（:class:`astra_trade.libs.exchange.htx.market.HtxMarketData`）由
:class:`astra_trade.libs.exchange.market.ExchangeMarket` 包装为交易所公共行情，
同一交易所下的实盘与模拟账户共用；上层 Worker、策略与 UI 因此无需区分
当前账户是真实还是模拟。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from astra_trade.libs.strategy.protocols import MarketData


class MarketDataPort(MarketData, Protocol):
    """行情与指标来源的标准接口。

    Note:
        在策略所需的最小接口（价格、ATR）之上，增加了行情快照与 K 线，
        供 Worker 的行情 API、K 线回源与 Agent 工具使用。
    """

    async def contract_info(self, symbol: str) -> dict[str, object]:
        """返回交易对的合约规格，包括面值、价格精度与最小下单量。"""
        ...

    async def ticker(self, symbol: str) -> dict[str, object]:
        """返回单个交易对的行情快照。"""
        ...

    async def tickers(self, symbols: Sequence[str] | None = None) -> dict[str, dict[str, object]]:
        """批量返回行情快照；未命中的交易对不会出现在结果中。"""
        ...

    async def klines(self, symbol: str, timeframe: str, limit: int) -> list[dict[str, object]]:
        """返回 K 线字典列表，按开盘时间升序。"""
        ...


__all__ = ["MarketDataPort"]
