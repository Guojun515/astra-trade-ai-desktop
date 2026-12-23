"""内置工具装配：按域注册行情/交易/舆情工具。

工具定义按域拆分在 ``market.py`` / ``trading.py`` / ``intel.py``，
本模块只负责把各域工具合并成 Agent 使用的统一注册表。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from astra_trade.backend.modules.agent.tools.builtin.chat import ChatToolDeps, build_chat_tools
from astra_trade.backend.modules.agent.tools.builtin.intel import (
    build_intel_tool_registry,
)
from astra_trade.backend.modules.agent.tools.builtin.market import build_market_tools
from astra_trade.backend.modules.agent.tools.builtin.trading import build_trading_tools
from astra_trade.backend.modules.agent.tools.common import ToolRegistry
from astra_trade.common.domain.agent import AgentTradeMode

if TYPE_CHECKING:
    from astra_trade.backend.modules.intel.service import IntelRuntime
    from astra_trade.backend.modules.trading.service import TradingAccountService


def build_tool_registry(
    service: TradingAccountService,
    *,
    trade_mode: AgentTradeMode = AgentTradeMode.AUTO,
    intel_runtime: IntelRuntime | None = None,
    chat_tool_deps: ChatToolDeps | None = None,
) -> ToolRegistry:
    """注册全部内置工具。

    Args:
        service: 交易账户服务（行情/交易/风控/策略操作）。
        trade_mode: Agent 交易模式；非 AUTO 时限制模型可直接创建的策略模式。
        intel_runtime: 舆情运行时；缺省时不注册舆情工具。
        chat_tool_deps: 对话专用工具依赖；传入时注册仅对 ``chat`` 可见的工具。

    Returns:
        含行情、交易与（可选）舆情、对话工具的注册表。
    """
    registry = ToolRegistry()
    for tool in build_market_tools(service).definitions():
        registry.register(tool)
    for tool in build_trading_tools(service, trade_mode=trade_mode).definitions():
        registry.register(tool)
    if intel_runtime is not None:
        for tool in build_intel_tool_registry(intel_runtime).definitions():
            registry.register(tool)
    if chat_tool_deps is not None:
        for tool in build_chat_tools(chat_tool_deps).definitions():
            registry.register(tool)
    return registry


__all__ = ["build_tool_registry"]
