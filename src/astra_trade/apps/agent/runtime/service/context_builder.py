"""上下文构建混入。

提供 AgentService.build_context()。"""


# pyright: reportAttributeAccessIssue=false

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import structlog

from astra_trade.apps.agent.contracts.context import AgentContext
from astra_trade.apps.agent.contracts.decision import AgentAction
from astra_trade.apps.agent.runtime.limits import _agent_monitored, _margin_limits_context
from astra_trade.libs.domain.agent import AgentTradeMode


class ContextBuilderMixin:
    async def build_context(
        self,
        symbols: list[str],
        trade_mode: AgentTradeMode = AgentTradeMode.AUTO,
        *,
        trigger: Mapping[str, object] | None = None,
    ) -> AgentContext:
        """构建只读上下文，不包含任何密钥。"""
        market: dict[str, object] = {}
        for symbol in symbols:
            try:
                market[symbol] = await self._backend.get_market_data(symbol)
            except Exception as exc:
                market[symbol] = {"error": str(exc)}
        positions = await self._backend.get_position()
        account = await self._backend.get_account_info()
        strategies_loader = getattr(self._backend, "get_strategies", None)
        risk_loader = getattr(self._backend, "get_risk_config", None)
        strategies = await strategies_loader() if strategies_loader is not None else []
        strategies = [dict(item) for item in strategies]
        for item in strategies:
            item["agent_monitored"] = _agent_monitored(item)
        risk_config = await risk_loader() if risk_loader is not None else {}
        risk_limits = _margin_limits_context(risk_config, positions, account, symbols)
        allowed_actions = [
            AgentAction.HOLD.value,
            AgentAction.UPDATE_STRATEGY.value,
            AgentAction.CLOSE_POSITION.value,
            AgentAction.STOP_STRATEGY.value,
            AgentAction.EARLY_EXIT.value,
        ]
        if trade_mode in {AgentTradeMode.DIRECT, AgentTradeMode.AUTO}:
            allowed_actions.append(AgentAction.OPEN_DIRECT.value)
        if trade_mode in {AgentTradeMode.GRID, AgentTradeMode.AUTO}:
            allowed_actions.append(AgentAction.CREATE_GRID.value)
        collector = getattr(self, "_section_collector", None)
        sections = await collector(symbols) if collector is not None else {}
        return AgentContext(
            symbols=symbols,
            trade_mode=trade_mode.value,
            allowed_actions=allowed_actions,
            market=market,
            positions=positions,
            strategies=strategies,
            risk={"account": account, "config": risk_config, "limits": risk_limits},
            sections=dict(sections),
            trigger=dict(trigger or {}),
        )
