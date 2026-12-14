"""Risk ports."""

from __future__ import annotations

from decimal import Decimal
from typing import Protocol


class PriceProvider(Protocol):
    """Price source used by the local stop-loss monitor."""

    async def price(self, symbol: str) -> Decimal:
        """Return the latest market price for a symbol."""
        ...


__all__ = ["PriceProvider"]
