"""决策执行混入。

提供 AgentService 的决策执行方法。
"""


# pyright: reportAttributeAccessIssue=false

from __future__ import annotations

from collections.abc import Mapping
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from typing import Any

import structlog

from astra_trade.apps.agent.contracts.decision import AgentAction, AgentDecision
from astra_trade.apps.agent.runtime.limits import (
    _GRID_DEFAULT_LEVERAGE,
    _GRID_MAX_QUANTITY,
    _GRID_PLAN_BUDGET,
    _agent_idempotency_key,
    _agent_monitored,
    _apply_adjusted_params,
    _clamp_direct_amount,
    _decimal_or_none,
    _margin_hint,
    _occupied_by_symbol,
)
from astra_trade.libs.domain.agent import AgentTradeMode

logger = structlog.get_logger(__name__)


class DecisionExecutorMixin:
    """为 AgentService 提供决策风控收敛与策略执行能力。"""

    async def _record_preflight(
        self,
        execution_id: str,
        params: Mapping[str, object],
        preflight: Mapping[str, Any],
    ) -> None:
        """记录一次策略风控预检，包括自动收敛前后的两次结果。"""
        if not execution_id:
            return
        approved = bool(preflight.get("approved"))
        await self._repository.add_tool_call(
            execution_id=execution_id,
            tool_name="check_strategy_risk",
            arguments=dict(params),
            result=dict(preflight),
            status="ok" if approved else "error",
            error="" if approved else str(preflight.get("reason")),
            **self._scope_fields(),
        )

    async def _execute_decision(
        self,
        decision: AgentDecision,
        symbols: list[str],
        *,
        trade_mode: AgentTradeMode = AgentTradeMode.AUTO,
        execution_id: str = "",
        decision_id: str = "",
        idempotency_prefix: str = "agent_create",
    ) -> tuple[bool, str, str | None, str]:
        """按交易模式执行决策；创建策略前先完成 Worker 风控预检。"""
        try:
            if decision.action is AgentAction.HOLD:
                return False, "", None, "observed"
            if decision.action in {AgentAction.OPEN_DIRECT, AgentAction.CREATE_GRID}:
                allowed = {str(symbol).strip().upper() for symbol in symbols}
                if str(decision.symbol or "").strip().upper() not in allowed:
                    return (
                        False,
                        f"币种不在当前监控列表中: {decision.symbol}",
                        None,
                        "symbol_rejected",
                    )
                required_mode = (
                    AgentTradeMode.DIRECT
                    if decision.action is AgentAction.OPEN_DIRECT
                    else AgentTradeMode.GRID
                )
                if trade_mode not in {AgentTradeMode.AUTO, required_mode}:
                    return (
                        False,
                        f"当前交易模式为 {trade_mode.value}，不允许 {decision.action.value}",
                        None,
                        "mode_rejected",
                    )
            if decision.action in {AgentAction.OPEN_DIRECT, AgentAction.CREATE_GRID}:
                params = self._strategy_params(decision)
                amount_audit = await self._limit_direct_amount(params, decision)
                if amount_audit is not None:
                    requested, effective = amount_audit
                    await self._repository.annotate_decision(
                        decision_id,
                        {
                            "amount_requested": str(requested),
                            "amount_effective": str(effective),
                            "amount_limited": requested != effective,
                        },
                    )
                grid_audit = await self._limit_grid_quantity(params, decision)
                if grid_audit is not None:
                    requested_qty, effective_qty = grid_audit
                    await self._repository.annotate_decision(
                        decision_id,
                        {
                            "grid_quantity_requested": str(requested_qty),
                            "grid_quantity_effective": str(effective_qty),
                            "grid_quantity_limited": requested_qty != effective_qty,
                        },
                    )
                params.update(
                    {
                        "source": "AGENT",
                        "source_execution_id": execution_id,
                        "source_decision_id": decision_id,
                        "idempotency_key": _agent_idempotency_key(
                            idempotency_prefix, execution_id, decision_id
                        ),
                    }
                )
                checker = getattr(self._backend, "check_strategy_risk", None)
                if checker is None:
                    return False, "交易后端缺少策略风控预检能力", None, "risk_rejected"
                preflight = await checker(params)
                await self._record_preflight(execution_id, params, preflight)
                if decision.action is AgentAction.OPEN_DIRECT:
                    clamped = _clamp_direct_amount(params, preflight)
                    if clamped is not None:
                        logger.warning(
                            "agent.amount_clamped",
                            requested=str(decision.amount),
                            amount=str(clamped),
                            leverage=str(params.get("leverage")),
                        )
                        preflight = await checker(params)
                        await self._record_preflight(execution_id, params, preflight)
                if not preflight.get("approved"):
                    reason = str(preflight.get("reason") or "未知原因")
                    hint = (
                        _margin_hint(preflight)
                        if decision.action is AgentAction.OPEN_DIRECT
                        else ""
                    )
                    retry = preflight.get("retry_after_ms")
                    if retry:
                        # 行情断流类拒绝：把重试节奏带进审计与下一轮上下文。
                        hint += f"（建议 {retry}ms 后重试）"
                    return (
                        False,
                        f"策略风控预检拒绝: {reason}{hint}",
                        None,
                        "risk_rejected",
                    )
                _apply_adjusted_params(params, preflight)
                created = await self._backend.create_strategy(params)
                strategy_id = str(created.get("strategy_id") or "") or None
                status = str(created.get("status") or "")
                if not strategy_id or status != "running":
                    return (
                        False,
                        str(created.get("error") or "Worker 未返回有效的运行中策略"),
                        strategy_id,
                        "start_failed",
                    )
                return True, "", strategy_id, "monitoring"
            if decision.action is AgentAction.UPDATE_STRATEGY:
                await self._backend.update_strategy(
                    {"strategy_id": decision.strategy_id, **decision.model_dump(exclude_none=True)}
                )
                return True, "", None, "monitoring"
            if decision.action is AgentAction.STOP_STRATEGY:
                stopped = await self._backend.stop_strategy(decision.strategy_id or "")
                if stopped.get("status") not in {"stopped", "stopping"}:
                    return False, "策略停止结果未确认", None, "stop_failed"
                return True, "", None, "monitoring"
            if decision.action in {AgentAction.CLOSE_POSITION, AgentAction.EARLY_EXIT}:
                strategies = await self._backend.get_strategies()
                target = next(
                    (
                        item
                        for item in strategies
                        if str(item.get("strategy_id") or "") == decision.strategy_id
                    ),
                    None,
                )
                if target is None:
                    return False, "策略不存在或当前账户不可见", None, "monitoring_rejected"
                if not _agent_monitored(target):
                    return (
                        False,
                        "不启用止盈的策略不纳入 Agent 监控，不能由 Agent 平仓",
                        None,
                        "monitoring_rejected",
                    )
                target_symbol = decision.symbol or str(target.get("symbol") or "").strip().upper()
                probe_decision = (
                    decision
                    if decision.symbol or not target_symbol
                    else decision.model_copy(update={"symbol": target_symbol})
                )
                closed_side = await self._open_position_side(target_symbol)
                early = decision.action is AgentAction.EARLY_EXIT
                await self._backend.close_position(
                    {
                        "strategy_id": decision.strategy_id,
                        "reason": decision.reason
                        or ("agent_early_exit" if early else "agent_close"),
                        **({"early": True} if early else {}),
                    }
                )
                allowed_open = {str(item).strip().upper() for item in symbols}
                if str(target_symbol).strip().upper() in allowed_open:
                    try:
                        await self._maybe_reverse_probe(
                            probe_decision,
                            closed_side=closed_side,
                            trade_mode=trade_mode,
                            execution_id=execution_id,
                        )
                    except Exception as exc:
                        # 反向研判是平仓后的附加动作：审计或后端的任何意外都只记录，
                        # 不得把已经完成的平仓改写成失败。
                        logger.exception(
                            "agent.reverse_probe_unexpected",
                            symbol=target_symbol,
                            execution_id=execution_id,
                            error=str(exc),
                        )
                return True, "", None, "monitoring"
        except Exception as exc:
            logger.exception("agent.execute_failed", action=decision.action.value)
            message = str(exc)
            stage = (
                "worker_unavailable"
                if "Worker 不可用" in message
                else "risk_rejected"
                if "风控" in message
                else "create_failed"
            )
            return False, message, None, stage
        return False, f"未知动作: {decision.action}", None, "decision_failed"

    async def _open_position_side(self, symbol: str) -> str:
        """读取该交易对当前持仓方向；无持仓或读取失败时返回空串。"""
        try:
            positions = await self._backend.get_position(symbol)
        except Exception as exc:
            logger.warning("agent.reverse_position_read_failed", symbol=symbol, error=str(exc))
            return ""
        wanted = str(symbol or "").strip().upper()
        for item in positions or []:
            if not isinstance(item, Mapping):
                continue
            if str(item.get("symbol") or "").strip().upper() != wanted:
                continue
            volume = _decimal_or_none(item.get("volume")) or Decimal("0")
            if volume > 0:
                return str(item.get("position_side") or "").strip().lower()
        return ""

    async def _limit_direct_amount(
        self, params: dict[str, object], decision: AgentDecision
    ) -> tuple[Decimal, Decimal] | None:
        """按单策略最大名义仓位与总名义剩余额度收敛保证金，返回 ``(原始, 生效)`` 供审计。

        Agent 上下文里虽然给出了上限，但模型不保证遵守；这里在预检前
        主动把 ``amount`` 压到剩余名义额度换算出的保证金，预检仍作为兜底。
        """
        if decision.action is not AgentAction.OPEN_DIRECT:
            return None
        try:
            risk_config = await self._backend.get_risk_config()
        except Exception as exc:
            logger.warning("agent.risk_config_unavailable", error=str(exc))
            return None
        config = risk_config if isinstance(risk_config, Mapping) else {}
        overrides = config.get("symbol_overrides")
        symbol_key = str(decision.symbol or "").strip().upper()
        symbol_override = overrides.get(symbol_key, {}) if isinstance(overrides, Mapping) else {}
        if not isinstance(symbol_override, Mapping):
            symbol_override = {}
        try:
            max_position = Decimal(
                str(
                    symbol_override.get("max_position_amount")
                    or config.get("max_position_amount")
                    or 0
                )
            )
            max_total = Decimal(str(config.get("max_total_position_amount") or 0))
            leverage = Decimal(str(params.get("leverage") or 0))
            amount = Decimal(str(params.get("amount") or 0))
        except (InvalidOperation, TypeError, ValueError):
            return None
        if max_position <= 0 or max_total <= 0 or leverage <= 0 or amount <= 0:
            return None
        existing_symbol, existing_total = await self._position_notionals(symbol_key)
        remaining = min(
            max_position - existing_symbol,
            max_total - existing_total,
        )
        if remaining <= 0:
            return None
        cap = remaining / leverage
        if amount <= cap:
            return amount, amount
        adjusted = cap.quantize(Decimal("0.00000001"), rounding=ROUND_DOWN)
        if adjusted <= 0:
            return None
        params["amount"] = float(adjusted)
        logger.warning(
            "agent.amount_limited",
            symbol=symbol_key,
            requested=str(amount),
            amount=str(adjusted),
            leverage=str(leverage),
            max_position_amount=str(max_position),
            max_total_position_amount=str(max_total),
        )
        return amount, adjusted

    async def _limit_grid_quantity(
        self, params: dict[str, object], decision: AgentDecision
    ) -> tuple[Decimal, Decimal] | None:
        """按单策略最大名义仓位与总名义剩余额度校正网格每格数量，返回 ``(原始, 生效)``。

        网格预检校验：最昂贵层的名义不限制单笔，但整个网格敞口必须落在
        单策略最大名义仓与账户总名义额度内。这里先用 ``calculate_grid``
        预估整网计划，再按剩余额度与可用保证金校正 ``quantity_per_grid``。
        """
        if decision.action is not AgentAction.CREATE_GRID:
            return None
        calculator = getattr(self._backend, "calculate_grid", None)
        if calculator is None:
            return None
        try:
            risk_config = await self._backend.get_risk_config()
        except Exception as exc:
            logger.warning("agent.risk_config_unavailable", error=str(exc))
            return None
        config = risk_config if isinstance(risk_config, Mapping) else {}
        overrides = config.get("symbol_overrides")
        symbol_key = str(decision.symbol or "").strip().upper()
        symbol_override = overrides.get(symbol_key, {}) if isinstance(overrides, Mapping) else {}
        if not isinstance(symbol_override, Mapping):
            symbol_override = {}
        max_position = _decimal_or_none(
            symbol_override.get("max_position_amount") or config.get("max_position_amount")
        )
        max_total = _decimal_or_none(config.get("max_total_position_amount"))
        requested = _decimal_or_none(params.get("quantity_per_grid"))
        if (
            max_position is None
            or max_position <= 0
            or max_total is None
            or max_total <= 0
            or requested is None
            or requested <= 0
        ):
            return None
        existing_symbol, existing_total = await self._position_notionals(symbol_key)
        remaining = min(max_position - existing_symbol, max_total - existing_total)
        if remaining <= 0:
            return None
        try:
            info = await calculator(
                symbol_key,
                grid_mode=params.get("grid_mode"),
                lower_price=params.get("lower_price"),
                upper_price=params.get("upper_price"),
                grid_count=params.get("grid_count"),
                quantity_per_grid=float(requested),
                stop_atr_multiplier=params.get("stop_atr_multiplier"),
                max_position_amount=str(_GRID_PLAN_BUDGET),
            )
        except Exception as exc:
            logger.warning("agent.grid_plan_failed", symbol=symbol_key, error=str(exc))
            return None
        if not isinstance(info, Mapping):
            return None
        max_exposure = _decimal_or_none(info.get("max_exposure"))
        leverage = _decimal_or_none(info.get("leverage")) or _GRID_DEFAULT_LEVERAGE
        if not max_exposure or max_exposure <= 0:
            return None
        scale = remaining / max_exposure
        account = await self._backend.get_account_info()
        available = (
            _decimal_or_none(account.get("available")) if isinstance(account, Mapping) else None
        )
        margin_known = available is not None and available > 0 and leverage > 0
        if margin_known:
            margin_need = _decimal_or_none(info.get("required_margin"))
            if margin_need is None or margin_need <= 0:
                exposure_for_margin = _decimal_or_none(info.get("both_side_exposure"))
                if exposure_for_margin is None or exposure_for_margin <= 0:
                    exposure_for_margin = max_exposure
                margin_need = exposure_for_margin / leverage
            scale = min(scale, available / margin_need)
        if scale >= 1 and not margin_known:
            # 账户可用保证金未知时不盲目放大张数，避免因余额不足被预检拒绝。
            return requested, requested
        target = min(requested * scale, _GRID_MAX_QUANTITY) if scale >= 1 else requested * scale
        adjusted = target.to_integral_value(rounding=ROUND_DOWN)
        if adjusted == requested:
            return requested, requested
        if adjusted < 1:
            return None
        params["quantity_per_grid"] = float(adjusted)
        fields = {
            "symbol": symbol_key,
            "requested": str(requested),
            "quantity": str(adjusted),
            "max_position_amount": str(max_position),
            "max_total_position_amount": str(max_total),
        }
        if adjusted > requested:
            logger.info("agent.grid_quantity_raised", **fields)
        else:
            logger.warning("agent.grid_quantity_limited", **fields)
        return requested, adjusted

    async def _position_notionals(self, symbol: str) -> tuple[Decimal, Decimal]:
        """返回 ``(该币种持仓名义, 账户持仓与在运行策略总占用名义)``，读取失败按 0 处理。"""
        try:
            positions = await self._backend.get_position()
        except Exception:
            positions = []
        strategies: list[Any] = []
        loader = getattr(self._backend, "get_strategies", None)
        if loader is not None:
            try:
                strategies = list(await loader() or [])
            except Exception:
                strategies = []
        pos_by_symbol, _strat_by_symbol, grand_total = _occupied_by_symbol(
            [dict(item) for item in (positions or []) if isinstance(item, Mapping)],
            [dict(item) for item in strategies if isinstance(item, Mapping)],
        )
        return pos_by_symbol.get(symbol, Decimal("0")), grand_total

    def _strategy_params(self, decision: AgentDecision) -> dict[str, object]:
        """把开仓决策转换为 Worker 创建策略参数。"""
        if decision.action is AgentAction.OPEN_DIRECT:
            return {
                "name": f"AI DIRECT {decision.symbol}",
                "symbol": decision.symbol,
                "mode": "DIRECT",
                "direction": decision.direction,
                "amount": decision.amount,
                "leverage": decision.leverage,
                "auto_start": True,
            }
        return {
            "name": f"AI GRID {decision.symbol}",
            "symbol": decision.symbol,
            "mode": "GRID",
            "grid_mode": decision.grid_mode,
            "lower_price": decision.lower_price,
            "upper_price": decision.upper_price,
            "grid_count": decision.grid_count,
            "quantity_per_grid": decision.quantity_per_grid,
            "stop_atr_multiplier": decision.stop_atr_multiplier or 2.0,
            "auto_start": True,
        }
