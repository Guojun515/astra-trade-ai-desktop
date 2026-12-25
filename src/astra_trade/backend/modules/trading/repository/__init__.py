"""Package."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.trading.repository.risk_repository import (
        RiskRepository as RiskRepository,
    )
    from astra_trade.backend.modules.trading.repository.profile_repository import (
        TradingProfileRepository as TradingProfileRepository,
    )
    from astra_trade.backend.modules.trading.repository.strategy_repository import (
        StrategyRepository as StrategyRepository,
    )
    from astra_trade.backend.modules.trading.repository.trading_repository import (
        TradingRepository as TradingRepository,
    )

_EXPORT_MODULES: dict[str, str] = {
    "RiskRepository": "astra_trade.backend.modules.trading.repository.risk_repository",
    "TradingProfileRepository": "astra_trade.backend.modules.trading.repository.profile_repository",
    "StrategyRepository": "astra_trade.backend.modules.trading.repository.strategy_repository",
    "TradingRepository": "astra_trade.backend.modules.trading.repository.trading_repository",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "RiskRepository",
    "TradingProfileRepository",
    "StrategyRepository",
    "TradingRepository",
]
