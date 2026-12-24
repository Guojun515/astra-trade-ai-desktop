"""行情行为端口：跨模块共享的行情最小协议。"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import Protocol


class MarketData(Protocol):
    """策略运行所需的行情与指标来源。"""

    async def price(self, symbol: str) -> Decimal:
        """返回最新价格。"""
        ...

    async def atr(self, symbol: str, timeframe: str, period: int) -> Decimal:
        """返回只基于已完成 K 线计算的 ATR。"""
        ...


class MarketDataPort(MarketData, Protocol):
    """行情与指标来源的标准接口。"""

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


__all__ = ["MarketData", "MarketDataPort"]
