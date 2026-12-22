"""DIRECT 直接交易策略。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.trading.engine.direct.engine import (
        DirectRunResult as DirectRunResult,
    )
    from astra_trade.backend.modules.trading.engine.direct.engine import (
        DirectStrategyEngine as DirectStrategyEngine,
    )
    from astra_trade.backend.modules.trading.engine.direct.planner import (
        build_direct_plan as build_direct_plan,
    )

_EXPORT_MODULES: dict[str, str] = {
    "DirectRunResult": "astra_trade.backend.modules.trading.engine.direct.engine",
    "DirectStrategyEngine": "astra_trade.backend.modules.trading.engine.direct.engine",
    "build_direct_plan": "astra_trade.backend.modules.trading.engine.direct.planner",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "DirectRunResult",
    "DirectStrategyEngine",
    "build_direct_plan",
]
