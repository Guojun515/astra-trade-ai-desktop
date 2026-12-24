"""测试与离线模式使用的内存行情。"""

from __future__ import annotations

from decimal import Decimal


class InMemoryMarketData:
    """直接读表返回价格与 ATR 的内存行情。"""

    def __init__(
        self,
        prices: dict[str, Decimal] | None = None,
        atrs: dict[tuple[str, str, int], Decimal] | None = None,
    ) -> None:
        """初始化价格与 ATR 表。"""
        self.prices = prices or {}
        self.atrs = atrs or {}

    async def price(self, symbol: str) -> Decimal:
        """读取价格。"""
        if symbol not in self.prices:
            raise KeyError(f"未配置价格: {symbol}")
        return self.prices[symbol]

    async def atr(self, symbol: str, timeframe: str, period: int) -> Decimal:
        """读取 ATR。"""
        key = (symbol, timeframe, period)
        if key in self.atrs:
            return self.atrs[key]
        default = self.atrs.get((symbol, timeframe, 0))
        if default is not None:
            return default
        raise KeyError(f"未配置 ATR: {symbol} {timeframe} {period}")


__all__ = ["InMemoryMarketData"]
