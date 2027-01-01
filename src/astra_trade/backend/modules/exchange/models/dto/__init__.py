"""Module DTO package."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.exchange.models.dto.api import (
        AccountSwitchRequest as AccountSwitchRequest,
    )
    from astra_trade.backend.modules.exchange.models.dto.api import (
        AccountSwitchResponse as AccountSwitchResponse,
    )
    from astra_trade.backend.modules.exchange.models.dto.api import CashFlowDTO as CashFlowDTO
    from astra_trade.backend.modules.exchange.models.dto.api import (
        DemoDepositRequest as DemoDepositRequest,
    )
    from astra_trade.backend.modules.exchange.models.dto.api import (
        DemoDepositResponse as DemoDepositResponse,
    )
    from astra_trade.backend.modules.exchange.models.dto.api import (
        ExchangeAccountDTO as ExchangeAccountDTO,
    )
    from astra_trade.backend.modules.exchange.models.dto.api import (
        ExchangeAccountWriteRequest as ExchangeAccountWriteRequest,
    )
    from astra_trade.backend.modules.exchange.models.dto.api import ExchangeDTO as ExchangeDTO
    from astra_trade.backend.modules.exchange.models.dto.api import (
        ExchangeStatusDTO as ExchangeStatusDTO,
    )
    from astra_trade.backend.modules.exchange.models.dto.api import (
        ExchangeTestResponse as ExchangeTestResponse,
    )
    from astra_trade.backend.modules.exchange.models.dto.api import (
        ExchangeWriteRequest as ExchangeWriteRequest,
    )
    from astra_trade.backend.modules.exchange.models.dto.api import (
        LeverageSnapshotDTO as LeverageSnapshotDTO,
    )
    from astra_trade.backend.modules.exchange.models.dto.api import (
        LeverageWriteRequest as LeverageWriteRequest,
    )
    from astra_trade.backend.modules.exchange.models.dto.exchange import DepthLevel as DepthLevel
    from astra_trade.backend.modules.exchange.models.dto.exchange import Kline as Kline
    from astra_trade.backend.modules.exchange.models.dto.exchange import MarketDepth as MarketDepth
    from astra_trade.backend.modules.exchange.models.dto.exchange import MarketTrade as MarketTrade
    from astra_trade.backend.modules.exchange.models.dto.exchange import SymbolInfo as SymbolInfo
    from astra_trade.backend.modules.exchange.models.dto.exchange import Ticker as Ticker

_EXPORT_MODULES: dict[str, str] = {
    "AccountSwitchRequest": "astra_trade.backend.modules.exchange.models.dto.api",
    "AccountSwitchResponse": "astra_trade.backend.modules.exchange.models.dto.api",
    "CashFlowDTO": "astra_trade.backend.modules.exchange.models.dto.api",
    "DemoDepositRequest": "astra_trade.backend.modules.exchange.models.dto.api",
    "DemoDepositResponse": "astra_trade.backend.modules.exchange.models.dto.api",
    "DepthLevel": "astra_trade.backend.modules.exchange.models.dto.exchange",
    "ExchangeAccountDTO": "astra_trade.backend.modules.exchange.models.dto.api",
    "ExchangeAccountWriteRequest": "astra_trade.backend.modules.exchange.models.dto.api",
    "ExchangeDTO": "astra_trade.backend.modules.exchange.models.dto.api",
    "ExchangeStatusDTO": "astra_trade.backend.modules.exchange.models.dto.api",
    "ExchangeTestResponse": "astra_trade.backend.modules.exchange.models.dto.api",
    "ExchangeWriteRequest": "astra_trade.backend.modules.exchange.models.dto.api",
    "Kline": "astra_trade.backend.modules.exchange.models.dto.exchange",
    "LeverageSnapshotDTO": "astra_trade.backend.modules.exchange.models.dto.api",
    "LeverageWriteRequest": "astra_trade.backend.modules.exchange.models.dto.api",
    "MarketDepth": "astra_trade.backend.modules.exchange.models.dto.exchange",
    "MarketTrade": "astra_trade.backend.modules.exchange.models.dto.exchange",
    "SymbolInfo": "astra_trade.backend.modules.exchange.models.dto.exchange",
    "Ticker": "astra_trade.backend.modules.exchange.models.dto.exchange",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "AccountSwitchRequest",
    "AccountSwitchResponse",
    "CashFlowDTO",
    "DemoDepositRequest",
    "DemoDepositResponse",
    "DepthLevel",
    "ExchangeAccountDTO",
    "ExchangeAccountWriteRequest",
    "ExchangeDTO",
    "ExchangeStatusDTO",
    "ExchangeTestResponse",
    "ExchangeWriteRequest",
    "Kline",
    "LeverageSnapshotDTO",
    "LeverageWriteRequest",
    "MarketDepth",
    "MarketTrade",
    "SymbolInfo",
    "Ticker",
]
