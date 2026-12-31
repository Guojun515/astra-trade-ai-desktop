"""反向研判混入。

提供 AgentService 反向持仓方法。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import structlog

from astra_trade.backend.modules.agent.auto.common import (
    AgentAction,
    AgentContext,
    AgentDecision,
)
from astra_trade.backend.modules.agent.auto.service.result import _ModelUsage
from astra_trade.backend.modules.agent.common import (
    _ACTIVE_STRATEGY_STATUSES,
    _decimal_or_none,
    _reverse_rejection,
    _to_bool,
)
from astra_trade.common.domain.agent import AgentTradeMode
from astra_trade.common.utils.time import utc_now_ms

if TYPE_CHECKING:
    from astra_trade.backend.modules.agent.auto.workflow import WorkflowResult, WorkflowRunner
    from astra_trade.backend.modules.agent.repository import AgentRepository
    from astra_trade.backend.modules.trading.service import TradingAccountService

logger = structlog.get_logger(__name__)


class ReverseProbeMixin:
    """为 AgentService 提供平仓后反向研判能力。"""

    if TYPE_CHECKING:
        _backend: TradingAccountService
        _repository: AgentRepository
        _workflow: WorkflowRunner
        _on_call: Callable[[dict[str, Any]], Awaitable[None]] | None
        _reverse_usage: _ModelUsage

        def _scope_fields(self) -> dict[str, Any]: ...
        async def build_context(
            self,
            symbols: list[str],
            trade_mode: AgentTradeMode = AgentTradeMode.AUTO,
            *,
            trigger: Mapping[str, object] | None = None,
            target: str | None = None,
            allow_open: bool = True,
        ) -> AgentContext:
            """构建只读上下文（由 ``ContextBuilderMixin`` 提供）。"""
            ...

        async def _execute_decision(
            self,
            decision: AgentDecision,
            symbols: list[str],
            *,
            trade_mode: AgentTradeMode = AgentTradeMode.AUTO,
            execution_id: str = "",
            decision_id: str = "",
            idempotency_prefix: str = "agent_create",
            candidate_signal_id: str | None = None,
        ) -> tuple[bool, str, str | None, str]: ...
        async def _persist_tool_calls(self, execution_id: str, result: WorkflowResult) -> None: ...

    async def _reverse_settings(self) -> dict[str, Any] | None:
        """读取风控里的反向研判配置；未开启或读取失败时返回 None。"""
        loader = getattr(self._backend, "get_risk_config", None)
        if loader is None:
            return None
        try:
            config = await loader()
        except Exception as exc:
            logger.warning("agent.reverse_risk_config_unavailable", error=str(exc))
            return None
        if not isinstance(config, Mapping) or not _to_bool(config.get("reverse_probe_enabled")):
            return None
        min_confidence = _decimal_or_none(config.get("reverse_min_confidence"))
        cooldown = _decimal_or_none(config.get("reverse_cooldown_seconds"))
        return {
            "min_confidence": min_confidence if min_confidence is not None else Decimal("0.6"),
            "cooldown_seconds": int(cooldown) if cooldown is not None and cooldown > 0 else 0,
        }

    async def _reverse_position_clear(self, symbol: str) -> bool:
        """确认该交易对已无活跃策略且无持仓，否则不允许反手。

        只要同交易对还有 running/starting/stopping/paused 的策略（例如挂着挂单
        但尚未成交的网格），Worker 启动新策略时也会拒绝；这里提前拦下，避免
        留下一条建好却无法启动的 DRAFT 策略。
        """
        wanted = str(symbol or "").strip().upper()
        try:
            strategies = await self._backend.get_strategies()
        except Exception as exc:
            logger.warning("agent.reverse_strategy_read_failed", symbol=wanted, error=str(exc))
            return False
        for item in strategies or []:
            if not isinstance(item, Mapping):
                continue
            if str(item.get("symbol") or "").strip().upper() != wanted:
                continue
            if str(item.get("status") or "").strip().lower() in _ACTIVE_STRATEGY_STATUSES:
                return False
        try:
            positions = await self._backend.get_position(symbol)
        except Exception as exc:
            logger.warning("agent.reverse_position_read_failed", symbol=wanted, error=str(exc))
            return False
        for item in positions or []:
            if not isinstance(item, Mapping):
                continue
            if str(item.get("symbol") or "").strip().upper() != wanted:
                continue
            volume = _decimal_or_none(item.get("volume")) or Decimal("0")
            if volume > 0:
                return False
        return True

    async def _reverse_in_cooldown(self, symbol: str, cooldown_seconds: int) -> bool:
        """判断该账户该交易对是否仍在反向开仓冷却期内。"""
        if cooldown_seconds <= 0:
            return False
        scope = self._scope_fields()
        latest = await self._repository.latest_reverse_decision(
            symbol=symbol,
            exchange_id=int(scope["exchange_id"]),
            account_id=int(scope["account_id"]),
        )
        if not latest:
            return False
        created_at_ms = int(latest.get("created_at_ms") or 0)
        if created_at_ms <= 0:
            return False
        return utc_now_ms() - created_at_ms < cooldown_seconds * 1000

    async def _maybe_reverse_probe(
        self,
        decision: AgentDecision,
        *,
        closed_side: str,
        trade_mode: AgentTradeMode,
        execution_id: str,
    ) -> None:
        """平仓成功后按风控配置追加一次反向研判，必要时直接反手开仓。

        反向研判的任何失败都只记录与推送，不影响已经完成的平仓结果。

        Args:
            decision: 触发本次反向研判的平仓决策。
            closed_side: 平仓前的持仓方向（long / short）。
            trade_mode: 当前 Agent 交易模式。
            execution_id: 所属运行 ID，反向决策与模型调用归属同一次运行。
        """
        settings = await self._reverse_settings()
        if settings is None:
            return
        symbol = str(decision.symbol or "").strip().upper()
        if not symbol or closed_side not in {"long", "short"}:
            await self._emit_reverse_event(
                execution_id, symbol, "skipped", "无法确定原持仓方向，跳过反向研判"
            )
            return
        if trade_mode is AgentTradeMode.GRID:
            await self._emit_reverse_event(
                execution_id, symbol, "skipped", "当前交易模式为 GRID，不允许反向开仓"
            )
            return
        if not await self._reverse_position_clear(symbol):
            await self._emit_reverse_event(
                execution_id, symbol, "skipped", "该交易对仍有活跃策略或持仓，跳过反向研判"
            )
            return
        if await self._reverse_in_cooldown(symbol, int(settings["cooldown_seconds"])):
            await self._emit_reverse_event(
                execution_id,
                symbol,
                "skipped",
                f"距上次反向开仓不足 {settings['cooldown_seconds']} 秒",
            )
            return
        expected = "short" if closed_side == "long" else "long"
        scanner = getattr(self, "_scanner", None)
        mode_loader = getattr(self, "_setup_engine_mode", None)
        setup_mode = await mode_loader() if mode_loader is not None else "off"
        candidate_signal_id: str | None = None
        if scanner is not None and setup_mode in {"shadow", "live"}:
            scope = self._scope_fields()
            scan_res = await scanner.scan_symbol(
                symbol,
                required_direction=expected,
                exchange_id=int(scope["exchange_id"]),
                account_id=int(scope["account_id"]),
            )
            if scan_res.winner is None or scan_res.mode != "live":
                await self._emit_reverse_event(
                    execution_id,
                    symbol,
                    "skipped",
                    "无通过 12 项闸门的反方向结构候选，跳过反手（0 Token）",
                )
                return
            candidate_signal_id = scan_res.winner.signal_id
        try:
            trigger_meta = (
                {"reason": "setup_candidate", "signal_id": candidate_signal_id}
                if candidate_signal_id
                else None
            )
            context = await self.build_context(
                [symbol], AgentTradeMode.DIRECT, trigger=trigger_meta, target=symbol
            )
            probe_context = context.model_copy(
                update={
                    "allowed_actions": [AgentAction.HOLD.value, AgentAction.OPEN_DIRECT.value],
                    "reverse_probe": {
                        "closed_strategy_id": decision.strategy_id or "",
                        "closed_side": closed_side,
                        "closed_reason": decision.reason,
                        "expected_direction": expected,
                        "min_confidence": str(settings["min_confidence"]),
                    },
                }
            )
            result = await self._workflow.run(probe_context)
        except Exception as exc:
            logger.warning("agent.reverse_probe_failed", symbol=symbol, error=str(exc))
            await self._emit_reverse_event(execution_id, symbol, "skipped", f"反向研判失败: {exc}")
            return
        # 模型已经消耗的用量必须计入本次运行，即使后续审计步骤失败。
        self._reverse_usage = _ModelUsage(
            model=result.model,
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            latency_ms=result.latency_ms,
        )
        await self._persist_tool_calls(execution_id, result)
        reverse = result.decision
        reverse_decision_id = await self._repository.add_decision(
            execution_id=execution_id,
            action=reverse.action.value,
            symbol=reverse.symbol,
            direction=reverse.direction or "",
            confidence=reverse.confidence,
            reason=reverse.reason,
            strategy_id=reverse.strategy_id,
            decision=reverse.model_dump(),
            model_id=result.model_id,
            model=result.model,
            **self._scope_fields(),
        )
        await self._repository.annotate_decision(
            reverse_decision_id,
            {
                "reverse": True,
                "reverse_of": decision.strategy_id or "",
                "reverse_closed_side": closed_side,
                "reverse_min_confidence": str(settings["min_confidence"]),
                "reverse_executed": False,
            },
        )
        rejection = _reverse_rejection(
            reverse,
            symbol=symbol,
            expected=expected,
            min_confidence=settings["min_confidence"],
        )
        if rejection:
            # 观望不是拒绝：模型明确选择不反手时按跳过上报，避免界面显示成错误。
            status = "skipped" if reverse.action is AgentAction.HOLD else "rejected"
            logger.info(
                "agent.reverse_probe_rejected", symbol=symbol, status=status, reason=rejection
            )
            await self._emit_reverse_event(
                execution_id, symbol, status, rejection, decision=reverse
            )
            return
        executed, error, strategy_id, stage = await self._execute_decision(
            reverse,
            [symbol],
            trade_mode=AgentTradeMode.DIRECT,
            execution_id=execution_id,
            decision_id=reverse_decision_id,
            idempotency_prefix="agent_reverse",
            candidate_signal_id=candidate_signal_id,
        )
        await self._repository.annotate_decision(
            reverse_decision_id, {"reverse_executed": bool(executed)}
        )
        if strategy_id:
            await self._repository.attach_decision_strategy(reverse_decision_id, strategy_id)
        logger.info(
            "agent.reverse_probe_finished",
            symbol=symbol,
            executed=executed,
            stage=stage,
            error=error,
            strategy_id=strategy_id,
        )
        await self._emit_reverse_event(
            execution_id,
            symbol,
            "executed" if executed else "rejected",
            error,
            decision=reverse,
            stage=stage,
            strategy_id=strategy_id,
        )

    async def _emit_reverse_event(
        self,
        execution_id: str,
        symbol: str,
        status: str,
        reason: str = "",
        *,
        decision: AgentDecision | None = None,
        stage: str = "",
        strategy_id: str | None = None,
    ) -> None:
        """记录反向研判结果并推送给实时事件流；推送失败不影响主流程。"""
        if status != "executed":
            logger.info("agent.reverse_probe_skipped", symbol=symbol, status=status, reason=reason)
        if self._on_call is None:
            return
        try:
            await self._on_call(
                {
                    "event": "reverse",
                    "execution_id": execution_id,
                    "symbol": symbol,
                    "status": status,
                    "stage": stage,
                    "reason": reason,
                    "error": reason if status != "executed" else "",
                    "strategy_id": strategy_id,
                    "result": decision.model_dump() if decision is not None else None,
                }
            )
        except Exception as exc:
            logger.warning("agent.reverse_event_publish_failed", symbol=symbol, error=str(exc))
