"""Package."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.trading.job.stop_loss_monitor import (
        StopLossMonitor as StopLossMonitor,
    )

_EXPORT_MODULES: dict[str, str] = {
    "StopLossMonitor": "astra_trade.backend.modules.trading.job.stop_loss_monitor",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "StopLossMonitor",
]
