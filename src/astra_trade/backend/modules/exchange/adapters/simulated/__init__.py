"""模拟交易实现包。

对外只暴露 :class:`SimulatedTradingProvider` 与
:class:`SimulatedTradingSession`；本地撮合与状态持久化细节位于
:mod:`.trading`。行情不在这里：模拟账户与实盘账户共用交易所公共行情。
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.exchange.adapters.simulated.provider import (
        SimulatedTradingProvider as SimulatedTradingProvider,
    )
    from astra_trade.backend.modules.exchange.adapters.simulated.provider import (
        SimulatedTradingSession as SimulatedTradingSession,
    )

_EXPORT_MODULES: dict[str, str] = {
    "SimulatedTradingProvider": "astra_trade.backend.modules.exchange.adapters.simulated.provider",
    "SimulatedTradingSession": "astra_trade.backend.modules.exchange.adapters.simulated.provider",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "SimulatedTradingProvider",
    "SimulatedTradingSession",
]
