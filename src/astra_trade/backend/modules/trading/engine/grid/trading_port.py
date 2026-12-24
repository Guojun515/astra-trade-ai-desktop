"""网格交易协议。"""

from __future__ import annotations

from typing import Protocol

from astra_trade.backend.modules.trading.engine.grid.calculator import GridLevel, GridPlan
from astra_trade.common.domain.strategy import StrategyDefinition
from astra_trade.common.domain.trading import OrderSnapshot, PositionSnapshot


class GridTradingPort(Protocol):
    """网格引擎所需的交易能力。"""

    async def place(
        self,
        strategy: StrategyDefinition,
        plan: GridPlan,
        level: GridLevel,
        *,
        purpose: str,
        idempotency_key: str,
    ) -> OrderSnapshot: ...

    async def cancel(self, local_order_id: str) -> OrderSnapshot: ...

    async def positions(self, symbol: str) -> list[PositionSnapshot]: ...

    async def close_all(
        self, strategy: StrategyDefinition, *, reason: str
    ) -> list[OrderSnapshot]: ...


__all__ = ["GridTradingPort"]
