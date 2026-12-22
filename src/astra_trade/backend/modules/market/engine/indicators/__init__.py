"""技术指标计算。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.market.engine.indicators.summary import (
        summarize_klines as summarize_klines,
    )
    from astra_trade.common.domain.atr import (
        calculate_atr as calculate_atr,
    )
    from astra_trade.common.domain.atr import (
        stop_distance as stop_distance,
    )
    from astra_trade.common.domain.atr import (
        stop_loss_price as stop_loss_price,
    )
    from astra_trade.common.domain.atr import (
        take_profit_price as take_profit_price,
    )

_EXPORT_MODULES: dict[str, str] = {
    "calculate_atr": "astra_trade.common.domain.atr",
    "stop_distance": "astra_trade.common.domain.atr",
    "stop_loss_price": "astra_trade.common.domain.atr",
    "summarize_klines": "astra_trade.backend.modules.market.engine.indicators.summary",
    "take_profit_price": "astra_trade.common.domain.atr",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "calculate_atr",
    "stop_distance",
    "stop_loss_price",
    "summarize_klines",
    "take_profit_price",
]
