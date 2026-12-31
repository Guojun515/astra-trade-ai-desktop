"""决策执行混入。

提供 AgentService 的决策执行方法。
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

import structlog

from astra_trade.backend.modules.agent.auto.common import AgentAction, AgentDecision
from astra_trade.backend.modules.agent.common import (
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
    compute_risk_position_size,
)
from astra_trade.common.domain.agent import AgentTradeMode
from astra_trade.common.utils.time import utc_now_ms

if TYPE_CHECKING:
    from astra_trade.backend.modules.agent.repository import AgentRepository
    from astra_trade.backend.modules.trading.service import TradingAccountService

logger = structlog.get_logger(__name__)

# 未成交限价挂单在创建后短时间内禁止 Agent 主动撤单（避免刚复核下单即被舆情巡检推翻）；
# 结构止损失效、漂移撤单、超时与用户手动停止均不受此限制。
PENDING_ENTRY_MIN_HOLD_SECONDS = 600


class DecisionExecutorMixin:
    """为 AgentService 提供决策风控收敛与策略执行能力。"""

    if TYPE_CHECKING:
        _backend: TradingAccountService
        _repository: AgentRepository

        def _scope_fields(self) -> dict[str, Any]: ...
        async def _maybe_reverse_probe(
            self,
            decision: AgentDecision,
            *,
            closed_side: str,
            trade_mode: AgentTradeMode,
            execution_id: str,
        ) -> None: ...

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
        candidate_signal_id: str | None = None,
    ) -> tuple[bool, str, str | None, str]:
        """按交易模式执行决策；创建策略前先完成信号复检、以损定仓与 Worker 风控预检。"""
        try:
            signal_repo = getattr(self, "_signal_repository", None)
            if decision.action is AgentAction.HOLD:
                if candidate_signal_id and signal_repo is not None:
                    await signal_repo.transition_status(
                        candidate_signal_id,
                        new_status="vetoed",
                        expected_statuses=["candidate"],
                        reject_code="LLM_VETO",
                        execution_id=execution_id or None,
                        decision_id=decision_id or None,
                        llm_confidence=decision.confidence,
                    )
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
                active_signal_id = decision.signal_id or candidate_signal_id
                if decision.action is AgentAction.OPEN_DIRECT and active_signal_id:
                    sig_err = await self._prepare_candidate_direct_params(
                        params,
                        decision,
                        signal_id=active_signal_id,
                        expected_signal_id=candidate_signal_id,
                        execution_id=execution_id,
                        decision_id=decision_id,
                    )
                    if sig_err is not None:
                        return False, sig_err[0], None, sig_err[1]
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
                migrating_id = (
                    await self._pending_direct_strategy_id(str(decision.symbol or ""))
                    if decision.action is AgentAction.OPEN_DIRECT
                    else None
                )
                if migrating_id:
                    created = await self._backend.migrate_strategy(
                        {**params, "strategy_id": migrating_id}
                    )
                    await self._repository.annotate_decision(
                        decision_id, {"migrated_from_strategy_id": migrating_id}
                    )
                else:
                    created = await self._backend.create_strategy(params)
                strategy_id = str(created.get("strategy_id") or "") or None
                status = str(created.get("status") or "")
                if not strategy_id or status not in {"running", "pending_entry"}:
                    return (
                        False,
                        str(created.get("error") or "Worker 未返回有效的运行中策略"),
                        strategy_id,
                        "start_failed",
                    )
                if active_signal_id and signal_repo is not None:
                    await signal_repo.transition_status(
                        active_signal_id,
                        new_status="pending_entry" if status == "pending_entry" else "filled",
                        expected_statuses=["candidate", "approved"],
                        execution_id=execution_id or None,
                        decision_id=decision_id or None,
                        strategy_id=strategy_id,
                        llm_confidence=decision.confidence,
                        size_factor=decision.size_factor
                        if decision.size_factor is not None
                        else 1.0,
                    )
                return True, "", strategy_id, "monitoring"
            if decision.action is AgentAction.UPDATE_STRATEGY:
                await self._backend.update_strategy(
                    {"strategy_id": decision.strategy_id, **decision.model_dump(exclude_none=True)}
                )
                return True, "", None, "monitoring"
            if decision.action is AgentAction.STOP_STRATEGY:
                target_sid = decision.strategy_id or ""
                if target_sid and await self._is_fresh_pending_entry(target_sid):
                    return (
                        False,
                        (
                            f"限价挂单创建未满 {PENDING_ENTRY_MIN_HOLD_SECONDS // 60} 分钟，"
                            "暂不接受 Agent 主动撤单（止损失效与漂移仍由看守实时保护）"
                        ),
                        None,
                        "stop_cooldown",
                    )
                stop_reason = (decision.reason or "").strip() or "agent_stop_strategy"
                stop_fn = self._backend.stop_strategy
                try:
                    stopped = await stop_fn(
                        target_sid,
                        reason=stop_reason,
                        exit_kind="agent_stop",
                        source_decision_id=decision_id or "",
                    )
                except TypeError:
                    stopped = await stop_fn(target_sid)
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
            leverage = Decimal(str(_effective_leverage(config, symbol_key, params.get("leverage"))))
            params["leverage"] = int(leverage)
            amount = Decimal(str(params.get("amount") or 0))
        except (InvalidOperation, TypeError, ValueError):
            return None
        if max_position <= 0 or max_total <= 0 or leverage <= 0 or amount <= 0:
            return None
        migrating_id = await self._pending_direct_strategy_id(symbol_key)
        existing_symbol, existing_total = await self._position_notionals(
            symbol_key,
            exclude_strategy_ids={migrating_id} if migrating_id else None,
        )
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
            assert available is not None
            margin_need = _decimal_or_none(info.get("required_margin"))
            if margin_need is None or margin_need <= 0:
                exposure_for_margin = _decimal_or_none(info.get("both_side_exposure"))
                if exposure_for_margin is None or exposure_for_margin <= 0:
                    exposure_for_margin = max_exposure
                margin_need = exposure_for_margin / leverage
            assert margin_need is not None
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

    async def _position_notionals(
        self,
        symbol: str,
        *,
        exclude_strategy_ids: set[str] | None = None,
    ) -> tuple[Decimal, Decimal]:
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
        excluded = {str(item) for item in (exclude_strategy_ids or set()) if str(item)}
        if excluded:
            strategies = [
                item
                for item in strategies
                if not (
                    isinstance(item, Mapping) and str(item.get("strategy_id") or "") in excluded
                )
            ]
        pos_by_symbol, _strat_by_symbol, grand_total = _occupied_by_symbol(
            [dict(item) for item in (positions or []) if isinstance(item, Mapping)],
            [dict(item) for item in strategies if isinstance(item, Mapping)],
        )
        return pos_by_symbol.get(symbol, Decimal("0")), grand_total

    async def _prepare_candidate_direct_params(
        self,
        params: dict[str, object],
        decision: AgentDecision,
        *,
        signal_id: str,
        expected_signal_id: str | None,
        execution_id: str,
        decision_id: str,
    ) -> tuple[str, str] | None:
        """校验候选信号一致性、执行下单前二次漂移闸门（G10）并以损定仓（G12）。"""
        signal_repo = getattr(self, "_signal_repository", None)
        if signal_repo is None:
            return ("信号仓储未配置，无法校验候选信号", "signal_mismatch")
        if expected_signal_id and decision.signal_id and decision.signal_id != expected_signal_id:
            return (
                f"决策 signal_id({decision.signal_id}) 与候选({expected_signal_id})不一致",
                "signal_mismatch",
            )
        signal = await signal_repo.get_signal(signal_id)
        if signal is None:
            return (f"候选信号不存在: {signal_id}", "signal_mismatch")
        if str(signal.get("symbol") or "").upper() != decision.symbol:
            return ("决策币种与候选信号不一致", "signal_mismatch")
        if str(signal.get("direction") or "").lower() != str(decision.direction or "").lower():
            return ("决策方向与候选信号不一致，禁止篡改方向", "signal_mismatch")

        now_ms = utc_now_ms()
        valid_until = int(signal.get("valid_until_ms") or 0)
        if valid_until > 0 and now_ms >= valid_until:
            await signal_repo.transition_status(
                signal_id, new_status="expired", expected_statuses=["candidate"]
            )
            return ("候选信号已过期，放弃追单", "gate_rejected")

        entry = Decimal(str(signal["suggested_entry"]))
        entry_low = Decimal(str(signal["entry_low"]))
        entry_high = Decimal(str(signal["entry_high"]))
        stop = Decimal(str(signal["stop_price"]))
        t1 = Decimal(str(signal["target1"]))
        t2 = Decimal(str(signal["target2"])) if signal.get("target2") is not None else None
        is_long = decision.direction == "long"

        # 读取账户 setup_config，以精确匹配主结构周期 ATR 并获取可选的以损定仓比例。
        setup_cfg: dict[str, Any] = {}
        scope = getattr(self, "_account_scope", None) or {}
        if hasattr(signal_repo, "get_setup_config"):
            try:
                raw_cfg = await signal_repo.get_setup_config(
                    exchange_id=int(scope.get("exchange_id") or 0),
                    account_id=int(scope.get("account_id") or 0),
                )
                if isinstance(raw_cfg, Mapping):
                    setup_cfg = dict(raw_cfg)
            except Exception:
                setup_cfg = {}

        # 二次闸门 G10_PRICE_DRIFT：读取主结构周期 ATR 防止复核期间拉飞追单或已跌穿止损。
        feats = signal.get("features") if isinstance(signal.get("features"), Mapping) else {}
        preferred_s_tf = str(setup_cfg.get("structure_timeframe") or "").strip().lower()
        tf_candidates = (preferred_s_tf, "1h", "4h", "1d") if preferred_s_tf else ("1h", "4h", "1d")
        s_atr_val = None
        for tf_key in dict.fromkeys(k for k in tf_candidates if k):
            bucket = feats.get(tf_key)
            if isinstance(bucket, Mapping) and bucket.get("atr14") is not None:
                s_atr_val = _decimal_or_none(bucket.get("atr14"))
                break
        drift_buf = (
            (s_atr_val * Decimal("0.25"))
            if s_atr_val and s_atr_val > 0
            else abs(entry - stop) * Decimal("0.25")
        )
        drift_ceiling = (entry_high + drift_buf) if is_long else (entry_low - drift_buf)
        try:
            ticker = await self._backend.get_market_data(decision.symbol)
            live_price = _decimal_or_none(
                ticker.get("last_price") if isinstance(ticker, Mapping) else None
            )
        except Exception:
            live_price = None
        if live_price is not None and live_price > 0:
            drifted = (
                (live_price <= stop or live_price > drift_ceiling)
                if is_long
                else (live_price >= stop or live_price < drift_ceiling)
            )
            if drifted:
                await signal_repo.transition_status(
                    signal_id,
                    new_status="gate_rejected",
                    expected_statuses=["candidate"],
                    reject_code="G10_PRICE_DRIFT",
                    execution_id=execution_id or None,
                    decision_id=decision_id or None,
                )
                return (
                    f"二次闸门拒绝(G10_PRICE_DRIFT): 现价 {live_price} 已偏离入场区",
                    "gate_rejected",
                )

        # 以损定仓（含 G12_MIN_LOT_RISK）。
        account = await self._backend.get_account_info()
        risk_loader = getattr(self._backend, "get_risk_config", None)
        risk_cfg = await risk_loader() if risk_loader is not None else {}
        equity = (
            _decimal_or_none(account.get("equity"))
            or _decimal_or_none(account.get("available"))
            or Decimal("0")
        )
        available = _decimal_or_none(account.get("available")) or equity
        max_pos = _decimal_or_none(risk_cfg.get("max_position_amount")) or Decimal("1000")
        max_total = _decimal_or_none(risk_cfg.get("max_total_position_amount")) or max_pos
        migrating_id = await self._pending_direct_strategy_id(decision.symbol)
        _, grand_total = await self._position_notionals(
            decision.symbol,
            exclude_strategy_ids={migrating_id} if migrating_id else None,
        )
        remaining_total = max(Decimal("0"), max_total - grand_total)

        contract_size = Decimal("1")
        min_volume = Decimal("1")
        calc_grid = getattr(self._backend, "calculate_grid", None)
        if calc_grid is not None:
            try:
                meta = await calc_grid(decision.symbol, quantity_per_grid=1)
                if isinstance(meta, Mapping):
                    contract_size = _decimal_or_none(meta.get("contract_size")) or contract_size
                    min_volume = _decimal_or_none(meta.get("min_volume")) or min_volume
            except Exception:
                pass

        lev = _effective_leverage(risk_cfg, decision.symbol, decision.leverage)
        size_factor = Decimal(
            str(decision.size_factor if decision.size_factor is not None else 1.0)
        )
        cand_reasons = [str(r) for r in (signal.get("reasons") or [])]
        if any("强制半仓" in r for r in cand_reasons):
            size_factor = min(size_factor, Decimal("0.5"))
        # 若 setup_config.gate_overrides 或 risk_cfg 指定了 risk_per_trade_pct，启用以损定仓；
        # 未指定时默认 0.01（1% 净值），设 <=0 可显式切回名义上限口径。
        raw_gate_ov = setup_cfg.get("gate_overrides")
        gate_ov: Mapping[str, Any] = raw_gate_ov if isinstance(raw_gate_ov, Mapping) else {}
        raw_risk_pct = risk_cfg.get("risk_per_trade_pct")
        if raw_risk_pct is None and "risk_per_trade_pct" in gate_ov:
            raw_risk_pct = gate_ov.get("risk_per_trade_pct")
        parsed_risk_pct = _decimal_or_none(raw_risk_pct)
        effective_risk_pct: Decimal | None = (
            None
            if (raw_risk_pct is not None and (parsed_risk_pct is None or parsed_risk_pct <= 0))
            else (parsed_risk_pct if parsed_risk_pct is not None else Decimal("0.01"))
        )
        sizing = compute_risk_position_size(
            equity=equity,
            available=available,
            entry_price=entry,
            stop_price=stop,
            contract_size=contract_size,
            min_volume=min_volume,
            leverage=lev,
            max_position_amount=max_pos,
            remaining_total_notional=remaining_total,
            risk_per_trade_pct=effective_risk_pct,
            size_factor=size_factor,
        )
        if not sizing.approved:
            await signal_repo.transition_status(
                signal_id,
                new_status="gate_rejected",
                expected_statuses=["candidate"],
                reject_code=sizing.reject_code,
                execution_id=execution_id or None,
                decision_id=decision_id or None,
            )
            return (f"二次闸门/定仓拒绝({sizing.reject_code}): {sizing.reason}", "gate_rejected")

        final_amount = sizing.amount
        if decision.amount is not None:
            model_amt = Decimal(str(decision.amount))
            if model_amt > 0:
                final_amount = min(final_amount, model_amt)

        params.update(
            {
                "amount": str(final_amount),
                "leverage": sizing.leverage,
                "entry_type": "limit",
                "entry_price": str(entry),
                "stop_loss_price": str(stop),
                "target1_price": str(t1),
                "target2_price": str(t2) if t2 is not None else None,
                "expire_at_ms": valid_until if valid_until > 0 else None,
                "entry_drift_ceiling": str(drift_ceiling),
                "signal_id": signal_id,
            }
        )
        return None

    async def _is_fresh_pending_entry(self, strategy_id: str, *, now_ms: int | None = None) -> bool:
        """判断目标策略是否处于刚创建不久的 ``pending_entry`` 保护期内。"""
        loader = getattr(self._backend, "get_strategies", None)
        if loader is None:
            return False
        try:
            strategies = list(await loader() or [])
        except Exception:
            return False
        target = next(
            (
                item
                for item in strategies
                if isinstance(item, Mapping) and str(item.get("strategy_id") or "") == strategy_id
            ),
            None,
        )
        if target is None or str(target.get("status") or "").strip().lower() != "pending_entry":
            return False
        created_ms = int(target.get("created_at_ms") or 0)
        if created_ms <= 0:
            return False
        ts = now_ms if now_ms is not None else utc_now_ms()
        return 0 <= (ts - created_ms) < PENDING_ENTRY_MIN_HOLD_SECONDS * 1000

    async def _pending_direct_strategy_id(self, symbol: str) -> str | None:
        """查找同币种未成交的 DIRECT 限价挂单策略，用于迁移重挂。"""
        if getattr(self._backend, "migrate_strategy", None) is None:
            return None
        loader = getattr(self._backend, "get_strategies", None)
        if loader is None:
            return None
        try:
            items = list(await loader() or [])
        except Exception:
            return None
        wanted = str(symbol or "").strip().upper()
        for item in items:
            if not isinstance(item, Mapping):
                continue
            if str(item.get("symbol") or "").strip().upper() != wanted:
                continue
            if str(item.get("mode") or "").strip().upper() != "DIRECT":
                continue
            if str(item.get("status") or "").strip().lower() != "pending_entry":
                continue
            strategy_id = str(item.get("strategy_id") or "").strip()
            if strategy_id:
                return strategy_id
        return None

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


def _effective_leverage(
    risk_cfg: Mapping[str, Any],
    symbol: str,
    decision_leverage: Any,
) -> int:
    """解析 Worker 实际会使用的合约杠杆，确保以损定仓与下单名义一致。

    Worker 创建 DIRECT 策略时以账户-合约杠杆覆盖调用方传入值；Agent 若按模型
    输出或默认值定仓，再被 Worker 换高杠杆，会把名义仓位成倍放大并触发
    「超过单策略最大名义仓位」预检拒单。优先取 Worker 返回的按币种杠杆，
    其次取风控最大杠杆，最后才回退模型值与保守默认值。
    """
    raw_map = risk_cfg.get("symbol_leverages")
    if isinstance(raw_map, Mapping):
        wanted = str(symbol or "").strip().upper()
        value = _decimal_or_none(raw_map.get(wanted) or raw_map.get(wanted.lower()))
        if value is not None and value > 0:
            return int(value)
    max_leverage = _decimal_or_none(risk_cfg.get("max_leverage"))
    if max_leverage is not None and max_leverage > 0:
        return int(max_leverage)
    return int(_decimal_or_none(decision_leverage) or 3)
