"""Agent 能力模块包。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.agent.auto.service.capabilities.base import (
        AiTaskSpec as AiTaskSpec,
    )
    from astra_trade.backend.modules.agent.auto.service.capabilities.base import (
        Capability as Capability,
    )
    from astra_trade.backend.modules.agent.auto.service.capabilities.base import (
        ContextProvider as ContextProvider,
    )
    from astra_trade.backend.modules.agent.auto.service.capabilities.registry import (
        CapabilityRegistry as CapabilityRegistry,
    )
    from astra_trade.backend.modules.agent.auto.service.capabilities.sentiment import (
        build_sentiment_capability as build_sentiment_capability,
    )
    from astra_trade.backend.modules.agent.auto.service.capabilities.trading import (
        TRADING_CAPABILITY as TRADING_CAPABILITY,
    )

_EXPORT_MODULES: dict[str, str] = {
    "AiTaskSpec": "astra_trade.backend.modules.agent.auto.service.capabilities.base",
    "Capability": "astra_trade.backend.modules.agent.auto.service.capabilities.base",
    "CapabilityRegistry": "astra_trade.backend.modules.agent.auto.service.capabilities.registry",
    "ContextProvider": "astra_trade.backend.modules.agent.auto.service.capabilities.base",
    "TRADING_CAPABILITY": "astra_trade.backend.modules.agent.auto.service.capabilities.trading",
    "build_sentiment_capability": "astra_trade.backend.modules.agent.auto.service.capabilities.sentiment",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "TRADING_CAPABILITY",
    "AiTaskSpec",
    "Capability",
    "CapabilityRegistry",
    "ContextProvider",
    "build_sentiment_capability",
]
