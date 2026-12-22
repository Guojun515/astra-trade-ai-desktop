"""进程内事件总线包。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.infra.events.bus import EventHub as EventHub
    from astra_trade.backend.infra.events.relay import (
        InProcessMarketRelay as InProcessMarketRelay,
    )
    from astra_trade.backend.infra.events.relay import (
        MarketRelayRouter as MarketRelayRouter,
    )

_EXPORT_MODULES: dict[str, str] = {
    "EventHub": "astra_trade.backend.infra.events.bus",
    "InProcessMarketRelay": "astra_trade.backend.infra.events.relay",
    "MarketRelayRouter": "astra_trade.backend.infra.events.relay",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "EventHub",
    "InProcessMarketRelay",
    "MarketRelayRouter",
]
