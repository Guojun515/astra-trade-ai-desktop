"""Package."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.agent.tools.builtin.builder import (
        build_tool_registry as build_tool_registry,
    )
    from astra_trade.backend.modules.agent.tools.builtin.intel import (
        IntelToolBackend as IntelToolBackend,
    )
    from astra_trade.backend.modules.agent.tools.builtin.intel import (
        build_intel_tool_registry as build_intel_tool_registry,
    )
    from astra_trade.backend.modules.agent.tools.builtin.market import (
        build_market_tools as build_market_tools,
    )
    from astra_trade.backend.modules.agent.tools.builtin.trading import (
        build_trading_tools as build_trading_tools,
    )

_EXPORT_MODULES: dict[str, str] = {
    "IntelToolBackend": "astra_trade.backend.modules.agent.tools.builtin.intel",
    "build_intel_tool_registry": "astra_trade.backend.modules.agent.tools.builtin.intel",
    "build_market_tools": "astra_trade.backend.modules.agent.tools.builtin.market",
    "build_tool_registry": "astra_trade.backend.modules.agent.tools.builtin.builder",
    "build_trading_tools": "astra_trade.backend.modules.agent.tools.builtin.trading",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "IntelToolBackend",
    "build_intel_tool_registry",
    "build_market_tools",
    "build_tool_registry",
    "build_trading_tools",
]
