"""GRID 网格交易策略。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.trading.engine.grid.calculator import GridLevel as GridLevel
    from astra_trade.backend.modules.trading.engine.grid.calculator import GridPlan as GridPlan
    from astra_trade.backend.modules.trading.engine.grid.calculator import (
        calculate_grid as calculate_grid,
    )
    from astra_trade.backend.modules.trading.engine.grid.calculator import (
        margin_requirement as margin_requirement,
    )
    from astra_trade.backend.modules.trading.engine.grid.calculator import (
        round_to_tick as round_to_tick,
    )
    from astra_trade.backend.modules.trading.engine.grid.engine import (
        GridStrategyEngine as GridStrategyEngine,
    )
    from astra_trade.backend.modules.trading.engine.grid.engine_port import (
        EngineGridPort as EngineGridPort,
    )
    from astra_trade.backend.modules.trading.engine.grid.order_ref import (
        GridOrderRef as GridOrderRef,
    )
    from astra_trade.backend.modules.trading.engine.grid.trading_port import (
        GridTradingPort as GridTradingPort,
    )

_EXPORT_MODULES: dict[str, str] = {
    "EngineGridPort": "astra_trade.backend.modules.trading.engine.grid.engine_port",
    "GridLevel": "astra_trade.backend.modules.trading.engine.grid.calculator",
    "GridOrderRef": "astra_trade.backend.modules.trading.engine.grid.order_ref",
    "GridPlan": "astra_trade.backend.modules.trading.engine.grid.calculator",
    "GridStrategyEngine": "astra_trade.backend.modules.trading.engine.grid.engine",
    "GridTradingPort": "astra_trade.backend.modules.trading.engine.grid.trading_port",
    "calculate_grid": "astra_trade.backend.modules.trading.engine.grid.calculator",
    "margin_requirement": "astra_trade.backend.modules.trading.engine.grid.calculator",
    "round_to_tick": "astra_trade.backend.modules.trading.engine.grid.calculator",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "EngineGridPort",
    "GridLevel",
    "GridOrderRef",
    "GridPlan",
    "GridStrategyEngine",
    "GridTradingPort",
    "calculate_grid",
    "margin_requirement",
    "round_to_tick",
]
