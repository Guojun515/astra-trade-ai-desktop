"""上下文构建混入。

提供 AgentService.build_context()。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from astra_trade.backend.modules.agent.auto.common import AgentAction, AgentContext
from astra_trade.backend.modules.agent.common import _agent_monitored, _margin_limits_context
from astra_trade.common.domain.agent import AgentTradeMode

if TYPE_CHECKING:
    from astra_trade.backend.modules.trading.service import TradingAccountService


class ContextBuilderMixin:
    """为 AgentService 提供只读上下文构建能力。"""

    if TYPE_CHECKING:
        _backend: TradingAccountService

    async def build_context(
        self,
        symbols: list[str],
        trade_mode: AgentTradeMode = AgentTradeMode.AUTO,
        *,
        trigger: Mapping[str, object] | None = None,
        target: str | None = None,
        allow_open: bool = True,
    ) -> AgentContext:
        """构建只读上下文，不包含任何密钥。

        Args:
            symbols: 本轮监控/分析币种。
            trade_mode: 本轮允许的交易模式。
            trigger: 触发来源元信息（原因、事件 ID、触发币种等）。
            target: 单币种子运行目标。提供时只向模型暴露该币种的行情、持仓与策略，
                但风控总名义额度仍按账户全部持仓计算。
            allow_open: 是否允许新开仓；已移出监控配置但仍有活跃策略/持仓的币种
                设为 False，仅保留监控与管理动作。
        """
        wanted = str(target or "").strip().upper()
        context_symbols = [wanted] if wanted else list(symbols)
        market: dict[str, object] = {}
        for symbol in context_symbols:
            try:
                market[symbol] = await self._backend.get_market_data(symbol)
            except Exception as exc:
                market[symbol] = {"error": str(exc)}
        all_positions = await self._backend.get_position()
        account = await self._backend.get_account_info()
        strategies_loader = getattr(self._backend, "get_strategies", None)
        risk_loader = getattr(self._backend, "get_risk_config", None)
        strategies = await strategies_loader() if strategies_loader is not None else []
        all_strategies = [dict(item) for item in strategies]
        strategies = (
            [
                item
                for item in all_strategies
                if str(item.get("symbol") or "").strip().upper() == wanted
            ]
            if wanted
            else list(all_strategies)
        )
        for item in strategies:
            item["agent_monitored"] = _agent_monitored(item)
        risk_config = await risk_loader() if risk_loader is not None else {}
        # 风控额度始终按全部持仓与在运行策略计算总名义占用；上下文只展示目标币种持仓。
        risk_limits = _margin_limits_context(
            risk_config,
            all_positions,
            account,
            context_symbols,
            strategies=all_strategies,
        )
        positions = (
            [
                item
                for item in all_positions
                if str(item.get("symbol") or "").strip().upper() == wanted
            ]
            if wanted
            else all_positions
        )
        candidate: dict[str, object] | None = None
        signal_repo = getattr(self, "_signal_repository", None)
        raw_signal_id = str((trigger or {}).get("signal_id") or "").strip()
        if raw_signal_id and signal_repo is not None:
            try:
                loaded = await signal_repo.get_signal(raw_signal_id)
                if loaded is not None:
                    loaded_sym = str(loaded.get("symbol") or "").strip().upper()
                    if not wanted or not loaded_sym or loaded_sym == wanted:
                        candidate = dict(loaded)
            except Exception:
                candidate = None

        allowed_actions = [
            AgentAction.HOLD.value,
            AgentAction.UPDATE_STRATEGY.value,
            AgentAction.CLOSE_POSITION.value,
            AgentAction.STOP_STRATEGY.value,
            AgentAction.EARLY_EXIT.value,
        ]
        if allow_open and trade_mode in {AgentTradeMode.DIRECT, AgentTradeMode.AUTO}:
            allowed_actions.append(AgentAction.OPEN_DIRECT.value)
        grid_regime_ok = candidate is None or str(candidate.get("regime") or "").upper() == "RANGE"
        if (
            allow_open
            and grid_regime_ok
            and trade_mode in {AgentTradeMode.GRID, AgentTradeMode.AUTO}
        ):
            allowed_actions.append(AgentAction.CREATE_GRID.value)
        collector = getattr(self, "_section_collector", None)
        sections = await collector(context_symbols) if collector is not None else {}
        return AgentContext(
            symbols=context_symbols,
            trade_mode=trade_mode.value,
            allowed_actions=allowed_actions,
            market=market,
            positions=positions,
            strategies=strategies,
            risk={"account": account, "config": risk_config, "limits": risk_limits},
            sections=dict(sections),
            trigger=dict(trigger or {}),
            candidate=candidate,
        )
