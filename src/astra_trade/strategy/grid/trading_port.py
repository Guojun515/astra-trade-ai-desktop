"""Grid trading protocol."""

from __future__ import annotations

from typing import Protocol

from astra_trade.strategy.grid.calculator import GridLevel, GridPlan
from astra_trade.strategy.models import StrategyDefinition
from astra_trade.trading.domain import OrderSnapshot, PositionSnapshot


class GridTradingPort(Protocol):
    """Trading abilities required by the grid engine."""

    async def place(
        self,
        strategy: StrategyDefinition,
        plan: GridPlan,
        level: GridLevel,
        *,
        purpose: str,
        idempotency_key: str,
    ) -> OrderSnapshot:
        ...

    async def cancel(self, local_order_id: str) -> OrderSnapshot:
        ...

    async def positions(self, symbol: str) -> list[PositionSnapshot]:
        ...

    async def close_all(self, strategy: StrategyDefinition, *, reason: str) -> list[OrderSnapshot]:
        ...


__all__ = ["GridTradingPort"]
