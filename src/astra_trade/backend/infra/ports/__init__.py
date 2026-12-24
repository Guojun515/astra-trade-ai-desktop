"""行为端口包：跨模块依赖的 typing.Protocol 统一由包门面导出。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.infra.ports.agent_data import (
        AgentDecisionLookup as AgentDecisionLookup,
    )
    from astra_trade.backend.infra.ports.agent_data import (
        SignalStatusUpdater as SignalStatusUpdater,
    )
    from astra_trade.backend.infra.ports.market import MarketData as MarketData
    from astra_trade.backend.infra.ports.market import MarketDataPort as MarketDataPort
    from astra_trade.backend.infra.ports.prompt import PromptProvider as PromptProvider
    from astra_trade.backend.infra.ports.trading import TradingAdapter as TradingAdapter

_EXPORT_MODULES: dict[str, str] = {
    "AgentDecisionLookup": "astra_trade.backend.infra.ports.agent_data",
    "MarketData": "astra_trade.backend.infra.ports.market",
    "MarketDataPort": "astra_trade.backend.infra.ports.market",
    "PromptProvider": "astra_trade.backend.infra.ports.prompt",
    "SignalStatusUpdater": "astra_trade.backend.infra.ports.agent_data",
    "TradingAdapter": "astra_trade.backend.infra.ports.trading",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "AgentDecisionLookup",
    "MarketData",
    "MarketDataPort",
    "PromptProvider",
    "SignalStatusUpdater",
    "TradingAdapter",
]
