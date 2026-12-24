"""由统一 Trading Engine 支撑的网格交易端口。"""

from __future__ import annotations

import uuid

from astra_trade.backend.modules.exchange.service import LeverageConfigService
from astra_trade.backend.modules.trading.engine.engine import TradingEngine
from astra_trade.backend.modules.trading.engine.grid.calculator import GridLevel, GridPlan
from astra_trade.common.domain.strategy import GridConfig, StrategyDefinition
from astra_trade.common.domain.trading import (
    OrderRequest,
    OrderSide,
    OrderSnapshot,
    OrderType,
    PositionSide,
    PositionSnapshot,
)


def _grid_leverage(_: GridConfig) -> int:
    return 3


class EngineGridPort:
    """通过统一 Trading Engine 执行网格订单。"""

    def __init__(
        self,
        trading: TradingEngine,
        leverage: LeverageConfigService | None = None,
    ) -> None:
        self._trading = trading
        self._leverage = leverage

    async def place(
        self,
        strategy: StrategyDefinition,
        plan: GridPlan,
        level: GridLevel,
        *,
        purpose: str,
        idempotency_key: str,
    ) -> OrderSnapshot:
        if strategy.grid is None:
            raise ValueError("GRID strategy requires grid config")
        config = strategy.grid
        if purpose == "exit":
            return await self._trading.close_position(
                symbol=strategy.symbol,
                position_side=PositionSide(level.position_side),
                volume=level.volume,
                price=level.price,
                order_type=OrderType.LIMIT,
                strategy_id=strategy.strategy_id,
                idempotency_key=idempotency_key,
                reason="grid_take_profit",
            )

        notional = level.price * level.volume * config.contract_size
        request = OrderRequest(
            symbol=strategy.symbol,
            side=OrderSide.BUY if level.side == "buy" else OrderSide.SELL,
            volume=level.volume,
            order_type=OrderType.LIMIT,
            position_side=PositionSide(level.position_side),
            price=level.price,
            strategy_id=strategy.strategy_id,
            idempotency_key=idempotency_key,
            leverage=await self._leverage_rate(strategy.symbol, config),
            notional=notional,
            metadata={
                "grid_order": True,
                "grid_overall_stop_price": str(plan.overall_stop_price),
                "grid_mode": config.grid_mode.value,
                "grid_level": level.index,
                "contract_size": str(config.contract_size),
            },
        )
        return await self._trading.open_position(request)

    async def cancel(self, local_order_id: str) -> OrderSnapshot:
        return await self._trading.cancel(local_order_id)

    async def positions(self, symbol: str) -> list[PositionSnapshot]:
        return [item for item in await self._trading.positions() if item.symbol == symbol]

    async def set_leverage(self, symbol: str, leverage: int) -> None:
        await self._trading.ensure_leverage(
            symbol=symbol,
            leverage=leverage,
            position_side="both",
        )

    async def _leverage_rate(self, symbol: str, config: GridConfig) -> int:
        if self._leverage is None:
            return _grid_leverage(config)
        return await self._leverage.rate(symbol, fallback=_grid_leverage(config))

    async def close_all(self, strategy: StrategyDefinition, *, reason: str) -> list[OrderSnapshot]:
        result: list[OrderSnapshot] = []
        for position in await self.positions(strategy.symbol):
            if position.volume <= 0:
                continue
            result.append(
                await self._trading.close_position(
                    symbol=position.symbol,
                    position_side=position.position_side,
                    volume=position.available or position.volume,
                    strategy_id=strategy.strategy_id,
                    idempotency_key=(
                        f"grid_close_{strategy.strategy_id}"
                        f"_{position.position_side.value}_{uuid.uuid4().hex[:8]}"
                    ),
                    reason=reason,
                )
            )
        return result


__all__ = ["EngineGridPort"]
