"""网格交易执行端口。

网格引擎只依赖该端口，生产实现走统一 Trading Engine 与风控，
测试可以使用内存伪实现。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from astra_trade.storage.repositories.leverage import LeverageRepository
from astra_trade.strategy.grid.calculator import GridLevel, GridPlan
from astra_trade.strategy.models import GridConfig, StrategyDefinition
from astra_trade.trading.domain import (
    OrderRequest,
    OrderSide,
    OrderSnapshot,
    OrderType,
    PositionSide,
    PositionSnapshot,
)
from astra_trade.trading.engine.engine import TradingEngine


@dataclass(frozen=True, slots=True)
class GridOrderRef:
    """网格内部订单引用。"""

    local_order_id: str
    level_index: int
    purpose: str
    side: str
    price: Decimal
    volume: Decimal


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
    ) -> OrderSnapshot:
        """挂出网格订单。"""
        ...

    async def cancel(self, local_order_id: str) -> OrderSnapshot:
        """撤销网格订单。"""
        ...

    async def positions(self, symbol: str) -> list[PositionSnapshot]:
        """读取持仓。"""
        ...

    async def close_all(self, strategy: StrategyDefinition, *, reason: str) -> list[OrderSnapshot]:
        """平掉策略整体持仓。"""
        ...


class EngineGridPort:
    """通过统一 Trading Engine 执行网格订单。"""

    def __init__(
        self,
        trading: TradingEngine,
        leverage: LeverageRepository | None = None,
    ) -> None:
        """绑定统一交易引擎与可选的账户杠杆配置。"""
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
        """挂网格开仓单或止盈平仓单。"""
        if strategy.grid is None:
            raise ValueError("GRID 策略缺少 grid 配置")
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
        """撤销网格订单。"""
        return await self._trading.cancel(local_order_id)

    async def positions(self, symbol: str) -> list[PositionSnapshot]:
        """读取指定交易对持仓。"""
        return [item for item in await self._trading.positions() if item.symbol == symbol]

    async def set_leverage(self, symbol: str, leverage: int) -> None:
        """设置网格合约杠杆，已一致时不重复写入。"""
        await self._trading.ensure_leverage(
            symbol=symbol,
            leverage=leverage,
            position_side="both",
        )

    async def _leverage_rate(self, symbol: str, config: GridConfig) -> int:
        """网格下单杠杆：优先取账户-合约杠杆配置。"""
        if self._leverage is None:
            return _grid_leverage(config)
        return await self._leverage.rate(symbol, fallback=_grid_leverage(config))

    async def close_all(self, strategy: StrategyDefinition, *, reason: str) -> list[OrderSnapshot]:
        """按当前持仓方向平仓。"""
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
                    idempotency_key=f"grid_close_{strategy.strategy_id}_{position.position_side.value}",
                    reason=reason,
                )
            )
        return result


def _grid_leverage(config: GridConfig) -> int:
    """网格默认杠杆；由系统风控上限再次约束。"""
    # 网格不单独暴露杠杆参数，使用保守值。
    return 3


__all__ = ["EngineGridPort", "GridOrderRef", "GridTradingPort"]
