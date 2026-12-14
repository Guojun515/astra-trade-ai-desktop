"""Risk gate protocol."""

from __future__ import annotations

from typing import Protocol

from astra_trade.trading.domain import AccountSnapshot, OrderRequest, PositionSnapshot


class RiskGate(Protocol):
    """Hook checked before new trading risk is introduced."""

    async def check(
        self,
        request: OrderRequest,
        *,
        account: AccountSnapshot | None,
        positions: list[PositionSnapshot],
    ) -> OrderRequest | None:
        """Check an order before submission.

        Returns:
            Adjusted request, or ``None`` when no adjustment is needed.
        """
        ...


__all__ = ["RiskGate"]
