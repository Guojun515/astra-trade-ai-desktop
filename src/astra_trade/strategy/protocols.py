"""策略运行时公共协议。"""

from __future__ import annotations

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


__all__ = ["MarketData"]
