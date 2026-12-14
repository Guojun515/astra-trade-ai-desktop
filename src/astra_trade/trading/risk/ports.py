"""风控端口。"""

from __future__ import annotations

from decimal import Decimal
from typing import Protocol


class PriceProvider(Protocol):
    """本地止损监控使用的价格源。"""

    async def price(self, symbol: str) -> Decimal:
        """返回交易对的最新市场价格。"""
        ...


__all__ = ["PriceProvider"]
