"""行情采集与缓存。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.market.job.derivative_collector import (
        DerivativeCollector as DerivativeCollector,
    )
    from astra_trade.backend.modules.market.job.market_stream import (
        MarketInterestRouter as MarketInterestRouter,
    )
    from astra_trade.backend.modules.market.job.market_stream import (
        MarketStreamHub as MarketStreamHub,
    )

_EXPORT_MODULES: dict[str, str] = {
    "DerivativeCollector": "astra_trade.backend.modules.market.job.derivative_collector",
    "MarketInterestRouter": "astra_trade.backend.modules.market.job.market_stream",
    "MarketStreamHub": "astra_trade.backend.modules.market.job.market_stream",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "DerivativeCollector",
    "MarketInterestRouter",
    "MarketStreamHub",
]
