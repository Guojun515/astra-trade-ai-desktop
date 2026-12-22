"""内置工具装配：按域注册行情/交易/舆情工具。

工具定义按域拆分在 ``market.py`` / ``trading.py`` / ``intel.py``，
本模块只负责把各域工具合并成 Agent 使用的统一注册表。
"""

from __future__ import annotations

from astra_trade.backend.modules.agent.tools.adapters import ToolBackend
from astra_trade.backend.modules.agent.tools.builtin.intel import (
    IntelToolBackend,
    build_intel_tool_registry,
)
from astra_trade.backend.modules.agent.tools.builtin.market import build_market_tools
from astra_trade.backend.modules.agent.tools.builtin.trading import build_trading_tools
from astra_trade.backend.modules.agent.tools.common import ToolRegistry
from astra_trade.common.domain.agent import AgentTradeMode


def build_tool_registry(
    backend: ToolBackend,
    *,
    trade_mode: AgentTradeMode = AgentTradeMode.AUTO,
    intel_backend: IntelToolBackend | None = None,
) -> ToolRegistry:
    """注册全部内置工具。

    Args:
        backend: 交易/行情工具后端。
        trade_mode: Agent 交易模式；非 AUTO 时限制模型可直接创建的策略模式。
        intel_backend: 舆情只读工具后端；缺省时不注册舆情工具。

    Returns:
        含行情、交易与（可选）舆情工具的注册表。
    """
    registry = ToolRegistry()
    for tool in build_market_tools(backend).definitions():
        registry.register(tool)
    for tool in build_trading_tools(backend, trade_mode=trade_mode).definitions():
        registry.register(tool)
    if intel_backend is not None:
        for tool in build_intel_tool_registry(intel_backend).definitions():
            registry.register(tool)
    return registry


__all__ = ["build_tool_registry"]
