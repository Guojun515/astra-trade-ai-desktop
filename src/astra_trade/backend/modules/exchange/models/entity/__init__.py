"""Module entity exports."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.exchange.models.entity.exchange import (
        ACCOUNT_TYPES as ACCOUNT_TYPES,
    )
    from astra_trade.backend.modules.exchange.models.entity.exchange import (
        IMPLEMENTED_ACCOUNT_TYPES as IMPLEMENTED_ACCOUNT_TYPES,
    )
    from astra_trade.backend.modules.exchange.models.entity.exchange import (
        AccountLeverage as AccountLeverage,
    )
    from astra_trade.backend.modules.exchange.models.entity.exchange import (
        ExchangeAccount as ExchangeAccount,
    )
    from astra_trade.backend.modules.exchange.models.entity.exchange import (
        ExchangeCashFlow as ExchangeCashFlow,
    )
    from astra_trade.backend.modules.exchange.models.entity.exchange import (
        ExchangeInfo as ExchangeInfo,
    )

_EXPORT_MODULES: dict[str, str] = {
    "ACCOUNT_TYPES": "astra_trade.backend.modules.exchange.models.entity.exchange",
    "AccountLeverage": "astra_trade.backend.modules.exchange.models.entity.exchange",
    "ExchangeAccount": "astra_trade.backend.modules.exchange.models.entity.exchange",
    "ExchangeCashFlow": "astra_trade.backend.modules.exchange.models.entity.exchange",
    "ExchangeInfo": "astra_trade.backend.modules.exchange.models.entity.exchange",
    "IMPLEMENTED_ACCOUNT_TYPES": "astra_trade.backend.modules.exchange.models.entity.exchange",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "ACCOUNT_TYPES",
    "IMPLEMENTED_ACCOUNT_TYPES",
    "AccountLeverage",
    "ExchangeAccount",
    "ExchangeCashFlow",
    "ExchangeInfo",
]
