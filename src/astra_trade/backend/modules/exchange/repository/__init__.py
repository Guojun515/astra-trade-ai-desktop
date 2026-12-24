"""交易所模块仓储包。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.exchange.repository.exchange_repository import (
        ExchangeRepository as ExchangeRepository,
    )
    from astra_trade.backend.modules.exchange.repository.leverage_repository import (
        LeverageRepository as LeverageRepository,
    )

_EXPORT_MODULES: dict[str, str] = {
    "ExchangeRepository": "astra_trade.backend.modules.exchange.repository.exchange_repository",
    "LeverageRepository": "astra_trade.backend.modules.exchange.repository.leverage_repository",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "ExchangeRepository",
    "LeverageRepository",
]
