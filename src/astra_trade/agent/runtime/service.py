"""Agent 运行服务。

一次运行负责：构建只读上下文、调用模型、记录工具调用与决策、
把结构化决策交给 Trading Worker 后端执行。任何模型异常都只记录并返回
失败结果，不影响 Worker 的止损监控。
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from typing import Any, Protocol

import structlog

from astra_trade.agent.config import AgentTradeMode
from astra_trade.agent.contracts import AgentAction, AgentContext, AgentDecision
from astra_trade.agent.tools.registry import ToolBackend
from astra_trade.agent.workflows.workflow import WorkflowResult
from astra_trade.common.time import utc_now_ms
from astra_trade.storage.repositories.agent import AgentRepository
from astra_trade.trading.risk.config import RiskConfig
from astra_trade.trading.risk.limits import amount_text, margin_cap, margins_by_leverage

logger = structlog.get_logger(__name__)


class WorkflowRunner(Protocol):
    """Agent 工作流协议。"""

    async def run(self, context: AgentContext) -> WorkflowResult:
        """运行一次分析并返回结构化结果。"""
        ...


@dataclass(frozen=True, slots=True)
class AgentRunResult:
    """一次 Agent 运行结果。"""

    execution_id: str
    status: str
    decision: AgentDecision | None
    executed: bool = False
    error: str = ""
    stage: str = "observed"


@dataclass(frozen=True, slots=True)
class _ModelUsage:
    """一次运行内追加轮次（反向研判）消耗的模型用量。"""

    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0


class AgentService:
    """Agent 分析与执行编排。"""

    def __init__(
        self,
        repository: AgentRepository,
        backend: ToolBackend,
        workflow: WorkflowRunner,
        on_call: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    ) -> None:
        """绑定审计仓储、交易后端与工作流。"""
        self._repository = repository
        self._backend = backend
        self._workflow = workflow
        self._on_call = on_call
        self._run_lock = asyncio.Lock()
        # 本次循环对应的交易所/账户归属，写入决策与工具调用审计。
        self._account_scope: dict[str, Any] = {}
        # 反向研判追加的模型用量，汇总进本次运行的执行记录。
        self._reverse_usage = _ModelUsage()

    def _scope_fields(self) -> dict[str, Any]:
        """把账户归属展开为仓储插入参数。"""
        scope = self._account_scope
        return {
            "exchange_id": int(scope.get("exchange_id") or 0),
            "account_id": int(scope.get("account_id") or 0),
            "account_label": str(scope.get("account_label") or ""),
        }

    async def _last_called_model(self, execution_id: str) -> str:
        """取本次运行最近一次模型调用的模型名，供失败收尾回填。

        查询失败只降级为空串，不得掩盖原始异常。
        """
        try:
            calls = await self._repository.list_model_calls(execution_id=execution_id, limit=20)
        except Exception as exc:
            logger.warning(
                "agent.last_model_lookup_failed",
                execution_id=execution_id,
                error=str(exc),
            )
            return ""
        for item in calls:
            model = str(item.get("model") or "").strip()
            if model:
                return model
        return ""

    async def build_context(
        self, symbols: list[str], trade_mode: AgentTradeMode = AgentTradeMode.AUTO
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
        return AgentContext(
            symbols=symbols,
            trade_mode=trade_mode.value,
            allowed_actions=allowed_actions,
            market=market,
            positions=positions,
            strategies=strategies,
            risk={"account": account, "config": risk_config, "limits": risk_limits},
        )

    async def run_cycle(
        self,
        symbols: list[str],
        *,
        trade_mode: AgentTradeMode = AgentTradeMode.AUTO,
        account_scope: Mapping[str, Any] | None = None,
    ) -> AgentRunResult:
        """执行一次闭环；周期与手动运行共用互斥锁。

        Args:
            symbols: 本轮监控的交易对。
            trade_mode: Agent 允许的交易模式。
            account_scope: 运行指向的交易所/账户（用于审计归属）。
        """
        async with self._run_lock:
            return await self._run_cycle_locked(
                symbols, trade_mode=trade_mode, account_scope=account_scope
            )

    async def _run_cycle_locked(
        self,
        symbols: list[str],
        *,
        trade_mode: AgentTradeMode,
        account_scope: Mapping[str, Any] | None = None,
    ) -> AgentRunResult:
        """在互斥锁内执行分析→风控预检→策略执行→监控闭环。"""
        trade_mode = AgentTradeMode.normalize(trade_mode)
        self._account_scope = dict(account_scope or {})
        self._reverse_usage = _ModelUsage()
        execution_id = await self._repository.start_execution(model="")
        logger.info("agent.cycle_started", execution_id=execution_id, symbols=symbols)
        set_execution = getattr(self._workflow, "set_execution", None)
        if set_execution is not None:
            set_execution(execution_id)
        try:
            context = await self.build_context(symbols, trade_mode)
            result = await self._workflow.run(context)
        except Exception as exc:
            logger.exception("agent.cycle_failed", execution_id=execution_id, error=str(exc))
            # 失败发生在模型调用之后（如决策不合法）时回填已调用的模型名，
            # 避免运行记录永远停在空 model。
            called_model = await self._last_called_model(execution_id)
            await self._repository.finish_execution(
                execution_id, status="failed", error=str(exc), model=called_model
            )
            if self._on_call is not None:
                await self._on_call(
                    {
                        "event": "cycle",
                        "execution_id": execution_id,
                        "status": "failed",
                        "error": str(exc),
                    }
                )
            return AgentRunResult(execution_id, "failed", None, error=str(exc))

        await self._persist_tool_calls(execution_id, result)
        decision_id = await self._repository.add_decision(
            execution_id=execution_id,
            action=result.decision.action.value,
            symbol=result.decision.symbol,
            direction=result.decision.direction or "",
            confidence=result.decision.confidence,
            reason=result.decision.reason,
            strategy_id=result.decision.strategy_id,
            decision=result.decision.model_dump(),
            model_id=result.model_id,
            model=result.model,
            **self._scope_fields(),
        )
        logger.info(
            "agent.decision_made",
            execution_id=execution_id,
            action=result.decision.action.value,
            symbol=result.decision.symbol,
            confidence=result.decision.confidence,
        )
        executed, error, strategy_id, stage = await self._execute_decision(
            result.decision,
            symbols,
            trade_mode=trade_mode,
            execution_id=execution_id,
            decision_id=decision_id,
        )
        monitoring = await self._monitoring_snapshot()
        if strategy_id:
            await self._repository.attach_decision_strategy(decision_id, strategy_id)
        final_status = (
            "executed"
            if executed
            else "failed"
            if stage.endswith("failed")
            else "rejected"
            if error
            else "observed"
        )
        # 反向研判追加的模型调用同样计入本次运行的用量汇总。
        extra = self._reverse_usage
        total_model = result.model or extra.model
        total_prompt_tokens = result.prompt_tokens + extra.prompt_tokens
        total_completion_tokens = result.completion_tokens + extra.completion_tokens
        total_latency_ms = result.latency_ms + extra.latency_ms
        await self._repository.finish_execution(
            execution_id,
            status=final_status,
            error=error,
            model=total_model,
            prompt_tokens=total_prompt_tokens,
            completion_tokens=total_completion_tokens,
            latency_ms=total_latency_ms,
        )
        logger.info(
            "agent.cycle_finished",
            execution_id=execution_id,
            status=final_status,
            error=error,
            model=total_model,
            prompt_tokens=total_prompt_tokens,
            completion_tokens=total_completion_tokens,
            latency_ms=total_latency_ms,
        )
        if self._on_call is not None:
            await self._on_call(
                {
                    "event": "cycle",
                    "execution_id": execution_id,
                    "status": final_status,
                    "stage": stage,
                    "model": total_model,
                    "prompt_tokens": total_prompt_tokens,
                    "completion_tokens": total_completion_tokens,
                    "trade_mode": trade_mode.value,
                    "strategy_id": strategy_id,
                    "error": error,
                    "result": result.decision.model_dump(),
                    "monitoring": monitoring,
                }
            )
        return AgentRunResult(execution_id, final_status, result.decision, executed, error, stage)

    async def _monitoring_snapshot(self) -> dict[str, int]:
        """执行后重新读取策略状态，避免监控统计停留在决策前。"""
        loader = getattr(self._backend, "get_strategies", None)
        if loader is None:
            return {"strategy_count": 0, "running": 0, "errors": 0, "agent_monitored": 0}
        try:
            items = await loader()
        except Exception as exc:
            logger.warning("agent.monitoring_refresh_failed", error=str(exc))
            return {
                "strategy_count": 0,
                "running": 0,
                "errors": 0,
                "agent_monitored": 0,
                "unavailable": 1,
            }
        return {
            "strategy_count": len(items),
            "running": sum(item.get("status") == "running" for item in items),
            "errors": sum(item.get("status") == "error" for item in items),
            "agent_monitored": sum(_agent_monitored(item) for item in items),
        }

    async def run_loop(
        self,
        symbols: list[str],
        *,
        interval_seconds: float,
        trade_mode: AgentTradeMode = AgentTradeMode.AUTO,
        stop_event: asyncio.Event | None = None,
    ) -> None:
        """周期性运行，直到 stop_event 被设置。

        与 ``AgentRuntime._loop`` 保持一致：按「固定节拍」调度，下一轮开始时刻
        = 本轮开始时刻 + interval，等待时间扣掉本轮耗时，避免实际周期被
        分析耗时撑大（配置 180 秒却每隔 200 秒以上才出结论）。
        """
        event = stop_event or asyncio.Event()
        while not event.is_set():
            cycle_started_ms = utc_now_ms()
            await self.run_cycle(symbols, trade_mode=trade_mode)
            delay = max(0.0, interval_seconds - (utc_now_ms() - cycle_started_ms) / 1000)
            if delay <= 0:
                # 本轮已超时：立即下一轮，但让出事件循环。
                await asyncio.sleep(0)
                continue
            try:
                await asyncio.wait_for(event.wait(), timeout=delay)
            except TimeoutError:
                continue

    async def _persist_tool_calls(self, execution_id: str, result: WorkflowResult) -> None:
        """持久化工作流中的工具调用。"""
        for call in result.tool_calls:
            await self._repository.add_tool_call(
                execution_id=execution_id,
                tool_name=call.name,
                arguments=call.arguments,
                result=call.result,
                status="error" if call.error else "ok",
                error=call.error,
                **self._scope_fields(),
            )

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
        try:
            context = await self.build_context([symbol], AgentTradeMode.DIRECT)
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

    async def _limit_direct_amount(
        self, params: dict[str, object], decision: AgentDecision
    ) -> tuple[Decimal, Decimal] | None:
        """按风控单笔上限收敛保证金，返回 ``(原始, 生效)`` 供审计。

        Agent 上下文里虽然给出了上限，但模型不保证遵守；这里在预检前
        主动把 ``amount`` 压到 ``单笔名义上限 / 杠杆``，预检仍作为兜底。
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
            max_order = Decimal(
                str(symbol_override.get("max_order_amount") or config.get("max_order_amount") or 0)
            )
            leverage = Decimal(str(params.get("leverage") or 0))
            amount = Decimal(str(params.get("amount") or 0))
        except (InvalidOperation, TypeError, ValueError):
            return None
        if max_order <= 0 or leverage <= 0 or amount <= 0:
            return None
        cap = max_order / leverage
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
            max_order_amount=str(max_order),
        )
        return amount, adjusted

    async def _limit_grid_quantity(
        self, params: dict[str, object], decision: AgentDecision
    ) -> tuple[Decimal, Decimal] | None:
        """按单笔/仓位/保证金上限校正网格每格数量，返回 ``(原始, 生效)``。

        网格预检校验两件事：最贵一层的名义金额 ≤ 单笔上限，整体敞口
        ≤ 仓位上限与可用保证金。这里先用 ``calculate_grid`` 预估计划，
        再按最小比例校正 ``quantity_per_grid``。

        比例来自各项上限除以当前名义量，因此两个方向都成立：模型给多了就
        下调，给少了（历史缺陷是永远给 1 张）就上调到上限允许的张数，让
        网格单笔名义真正落在风控预算内，而不是长期只占预算的零头。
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
        max_order = _decimal_or_none(
            symbol_override.get("max_order_amount") or config.get("max_order_amount")
        )
        max_position = _decimal_or_none(
            symbol_override.get("max_position_amount") or config.get("max_position_amount")
        )
        requested = _decimal_or_none(params.get("quantity_per_grid"))
        if max_order is None or max_order <= 0 or requested is None or requested <= 0:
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
        level_notional = _decimal_or_none(info.get("level_notional"))
        max_exposure = _decimal_or_none(info.get("max_exposure"))
        leverage = _decimal_or_none(info.get("leverage")) or _GRID_DEFAULT_LEVERAGE
        if not level_notional or level_notional <= 0 or not max_exposure or max_exposure <= 0:
            return None
        scale = max_order / level_notional
        position_known = max_position is not None and max_position > 0
        if position_known:
            remaining = max_position - await self._symbol_notional(symbol_key)
            if remaining <= 0:
                return None
            scale = min(scale, remaining / max_exposure)
        account = await self._backend.get_account_info()
        available = (
            _decimal_or_none(account.get("available")) if isinstance(account, Mapping) else None
        )
        margin_known = available is not None and available > 0 and leverage > 0
        if margin_known:
            # 中性网格买卖两侧都占用保证金，必须按整网需求而不是最大单侧
            # 计算，否则会把张数放大到账户实际承接不了的水平，随后被
            # 交易所以 1047 拒单。
            margin_need = _decimal_or_none(info.get("required_margin"))
            if margin_need is None or margin_need <= 0:
                exposure_for_margin = _decimal_or_none(info.get("both_side_exposure"))
                if exposure_for_margin is None or exposure_for_margin <= 0:
                    exposure_for_margin = max_exposure
                margin_need = exposure_for_margin / leverage
            scale = min(scale, available / margin_need)
        if scale >= 1:
            # 上调只在仓位与保证金上限都拿到时才做：只有单笔上限约束时，
            # 把张数放大到「单笔上限」会让整体敞口失去约束。
            if not (position_known and margin_known):
                return requested, requested
            target = min(requested * scale, _GRID_MAX_QUANTITY)
        else:
            target = requested * scale
        adjusted = target.to_integral_value(rounding=ROUND_DOWN)
        if adjusted == requested:
            return requested, requested
        if adjusted < 1:
            # 上限凑不出 1 张时不能收敛，交给预检拒绝并记录原因。
            return None
        params["quantity_per_grid"] = float(adjusted)
        fields = {
            "symbol": symbol_key,
            "requested": str(requested),
            "quantity": str(adjusted),
            "max_order_amount": str(max_order),
        }
        if adjusted > requested:
            logger.info("agent.grid_quantity_raised", **fields)
        else:
            logger.warning("agent.grid_quantity_limited", **fields)
        return requested, adjusted

    async def _symbol_notional(self, symbol: str) -> Decimal:
        """估算该交易对已有持仓名义，与 Worker 风控口径保持一致。"""
        try:
            positions = await self._backend.get_position(symbol)
        except Exception:
            return Decimal("0")
        total = Decimal("0")
        for item in positions or []:
            if not isinstance(item, Mapping):
                continue
            if str(item.get("symbol") or "").strip().upper() != symbol:
                continue
            total += _position_notional(item)
        return total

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


_MONEY_CHECKS = frozenset({"max_order_amount", "max_position_amount", "available_margin"})
# 反向研判前必须确认原策略已真正结束；这些状态视为仍在占用该交易对。
_ACTIVE_STRATEGY_STATUSES = frozenset({"running", "starting", "stopping", "paused"})
# 仅用于让 calculate_grid 预估完整计划，不参与风控；真实预算由预检校验。
_GRID_PLAN_BUDGET = Decimal("1000000000")
_GRID_DEFAULT_LEVERAGE = Decimal("3")
# 上调每格张数时的硬上限，避免单格张数被推到离谱量级。
_GRID_MAX_QUANTITY = Decimal("10000")


def _agent_idempotency_key(prefix: str, execution_id: str, decision_id: str) -> str:
    """构造 Agent 创建策略的幂等键。

    带上决策 ID，保证同一轮运行里若出现多次开仓决策，各自的幂等键互不冲突，
    不会因为键相同而静默复用上一条策略。

    Args:
        prefix: 幂等键前缀，区分常规开仓与反向开仓。
        execution_id: 所属运行 ID。
        decision_id: 所属决策 ID；为空时退化为仅运行 ID。

    Returns:
        形如 ``agent_reverse_<execution_id>_<decision_id>`` 的幂等键。
    """
    return "_".join(part for part in (prefix, execution_id, decision_id) if part)


def _reverse_rejection(
    decision: AgentDecision,
    *,
    symbol: str,
    expected: str,
    min_confidence: Decimal,
) -> str:
    """校验反向研判结果是否允许执行，返回拒绝原因；允许执行时返回空串。

    Args:
        decision: 反向研判产出的决策。
        symbol: 必须匹配的交易对。
        expected: 允许的反向方向。
        min_confidence: 风控要求的最低置信度。

    Returns:
        拒绝原因；通过全部校验时为空串。
    """
    if decision.action is not AgentAction.OPEN_DIRECT:
        if decision.action is AgentAction.HOLD:
            return "反向研判选择观望，不反手"
        return f"反向研判未给出开仓决策（{decision.action.value}）"
    if str(decision.symbol or "").strip().upper() != symbol:
        return f"反向研判交易对不一致: {decision.symbol}"
    direction = str(decision.direction or "").strip().lower()
    if direction != expected:
        return f"反向研判方向 {direction or '未知'} 不是反向（应为 {expected}）"
    confidence = _decimal_or_none(decision.confidence) or Decimal("0")
    if confidence < min_confidence:
        return f"反向研判置信度 {confidence} 低于风控阈值 {min_confidence}"
    return ""


def _clamp_direct_amount(params: dict[str, object], preflight: Mapping[str, Any]) -> Decimal | None:
    """预检只因金额类上限失败时，把保证金收敛到风控允许的最大值。

    Args:
        params: 最近一次提交给预检的策略参数，会就地更新 ``amount``。
        preflight: 预检返回结果。

    Returns:
        收敛后的保证金；无需收敛或额度不足以满足最小下单量时返回 None。
    """
    checks = preflight.get("checks")
    if not isinstance(checks, Mapping):
        return None
    failed = {str(name) for name, ok in checks.items() if ok is False}
    if not failed or not failed <= _MONEY_CHECKS:
        return None
    limits = preflight.get("limits")
    if not isinstance(limits, Mapping):
        return None
    cap = _decimal_or_none(limits.get("max_margin"))
    if cap is None or cap <= 0:
        return None
    minimum = _decimal_or_none(limits.get("min_margin"))
    # 额度只够一笔最小下单时不再收敛：金额按 8 位小数取整后可能差一点
    # 不足一张合约，反而会触发「低于最小下单量」。
    if minimum is not None and cap <= minimum:
        return None
    current = _decimal_or_none(params.get("amount"))
    if current is not None and cap >= current:
        return None
    adjusted = cap.quantize(Decimal("0.00000001"), rounding=ROUND_DOWN)
    if adjusted <= 0:
        return None
    params["amount"] = float(adjusted)
    return adjusted


def _apply_adjusted_params(params: dict[str, object], preflight: Mapping[str, Any]) -> None:
    """把预检返回的降额参数写回策略参数。

    Args:
        params: 即将提交给创建策略的参数，会就地更新。
        preflight: 预检返回结果。
    """
    adjusted = preflight.get("adjusted")
    if not isinstance(adjusted, Mapping):
        return
    for key in ("amount", "quantity_per_grid"):
        value = adjusted.get(key)
        if value is not None:
            params[key] = value


def _margin_hint(preflight: Mapping[str, Any]) -> str:
    """把预检返回的额度上限整理成可读提示。"""
    limits = preflight.get("limits")
    if not isinstance(limits, Mapping):
        return ""
    cap = limits.get("max_margin")
    return f"（当前杠杆下最大可用保证金约 {cap} USDT）" if cap is not None else ""


def _to_bool(value: object) -> bool:
    """把外部开关值转换为布尔；字符串按常见真值解析。"""
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _decimal_or_none(value: object) -> Decimal | None:
    """把外部数值转换为 Decimal；非法值返回 None。"""
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None


def _position_notional(item: Mapping[str, Any]) -> Decimal:
    """取单条持仓的名义金额，与 Worker 风控口径保持一致。

    优先用交易所口径的 ``notional``，其次用 ``initial_margin × leverage``
    反推，两者都缺失时才退回 ``volume × 价格``。

    ``volume`` 是「张数」，必须再乘合约面值 ``contract_size`` 才是名义金额；
    只有最后一步拿不到面值，是明确的降级路径，调用方应尽量提供前两个字段。
    """
    notional = _decimal_or_none(item.get("notional"))
    if notional is not None and notional > 0:
        return abs(notional)
    initial_margin = _decimal_or_none(item.get("initial_margin"))
    leverage = _decimal_or_none(item.get("leverage"))
    if initial_margin is not None and initial_margin > 0 and leverage is not None and leverage > 0:
        return abs(initial_margin * leverage)
    volume = _decimal_or_none(item.get("volume")) or Decimal("0")
    price = _decimal_or_none(item.get("mark_price") or item.get("entry_price")) or Decimal("0")
    contract_size = _decimal_or_none(item.get("contract_size"))
    if contract_size is not None and contract_size > 0:
        return abs(volume * price * contract_size)
    return abs(volume * price)


def _margin_limits_context(
    risk_config: Mapping[str, Any],
    positions: list[dict[str, Any]],
    account: dict[str, Any],
    symbols: list[str],
) -> dict[str, Any]:
    """把风控名义上限换算成 Agent 可直接使用的保证金上限与建议金额。"""
    if not risk_config:
        return {}
    try:
        config = RiskConfig.from_mapping(risk_config)
    except Exception as exc:
        logger.warning("agent.risk_limits_unavailable", error=str(exc))
        return {}
    scoped = [str(symbol).strip().upper() for symbol in symbols if str(symbol).strip()]
    overrides = risk_config.get("symbol_overrides")
    overrides = overrides if isinstance(overrides, Mapping) else {}
    existing_by_symbol: dict[str, Decimal] = {}
    for item in positions:
        symbol = str(item.get("symbol") or "").strip().upper()
        if scoped and symbol not in scoped:
            continue
        # 必须按名义金额累加：volume 是张数，直接乘价格会漏掉合约面值，
        # 在 BTC/ETH 这类 contract_size < 1 的币种上把已有持仓放大上百倍，
        # 使剩余仓位额度变成负数、每一档保证金上限都被算成 0。
        existing_by_symbol[symbol] = existing_by_symbol.get(
            symbol, Decimal("0")
        ) + _position_notional(item)
    available = _decimal_or_none(account.get("available")) if account else None
    if available is not None and available <= 0:
        # 账户快照未刷新时后端会返回 0；上下文不据此封死额度，
        # 真正下单前 Worker 会刷新账户并由预检重新计算。
        available = None
    default_limits = _leverage_limits(
        config,
        existing_notional=sum(existing_by_symbol.values(), Decimal("0")),
        available_margin=available,
    )
    by_symbol: dict[str, Any] = {}
    for symbol in scoped:
        symbol_config = _config_with_override(config, overrides.get(symbol))
        by_symbol[symbol] = _leverage_limits(
            symbol_config,
            existing_notional=existing_by_symbol.get(symbol, Decimal("0")),
            available_margin=available,
        )
    return {
        **default_limits,
        "by_symbol": by_symbol,
        "note": (
            "amount 是保证金；名义金额 = amount × leverage；单笔必须 ≤ max_order_amount。"
            "先定 leverage，再从 by_symbol[symbol].max_margin_by_leverage[str(leverage)]"
            "（缺失时用本级 max_margin_by_leverage）取上限 M，amount 不得超过 M；"
            "suggested_leverage 取风控 max_leverage，"
            "suggested_amount 是按该杠杆算出的建议保证金。"
        ),
    }


def _leverage_limits(
    config: RiskConfig,
    *,
    existing_notional: Decimal,
    available_margin: Decimal | None,
) -> dict[str, Any]:
    """把单个风控配置换算成保证金上限与建议金额。

    建议杠杆取风控 ``max_leverage``：单笔名义上限固定时，杠杆越高所需保证金越少。

    Args:
        config: 当前账户或币种覆盖后的风控配置。
        existing_notional: 同一交易对已有持仓的名义金额。
        available_margin: 账户可用保证金；为空时不做约束。

    Returns:
        建议杠杆、建议保证金与各档位保证金上限。
    """
    suggested = config.max_leverage
    return {
        "suggested_leverage": suggested,
        "suggested_amount": amount_text(
            margin_cap(
                config,
                suggested,
                existing_notional=existing_notional,
                available_margin=available_margin,
            )
        ),
        "max_margin_by_leverage": margins_by_leverage(
            config,
            existing_notional=existing_notional,
            available_margin=available_margin,
        ),
    }


def _config_with_override(base: RiskConfig, override: object) -> RiskConfig:
    """把按币种覆盖叠加到账户默认风控上；非法覆盖回退默认配置。"""
    if not isinstance(override, Mapping) or not override:
        return base
    data = base.to_dict()
    for key in ("max_order_amount", "max_position_amount", "take_profit", "atr_multiplier"):
        if override.get(key) is not None:
            data[key] = override[key]
    if override.get("atr_period") is not None:
        with contextlib.suppress(TypeError, ValueError):
            data["atr_period"] = int(str(override["atr_period"]))
    for key in ("atr_timeframe", "take_profit_mode"):
        if override.get(key):
            data[key] = str(override[key])
    try:
        return RiskConfig.from_mapping(data)
    except Exception:
        return base


def _agent_monitored(item: Mapping[str, object]) -> bool:
    """判断策略是否纳入 Agent 监控。

    Worker 新版本会显式返回 ``agent_monitored``；兼容旧版 Worker 时，
    回退到策略止盈模式判断，``NONE`` 只能由人工策略使用且不纳入监控。
    """
    explicit = item.get("agent_monitored")
    if isinstance(explicit, bool):
        return explicit
    config = item.get("direct") or item.get("grid") or {}
    if isinstance(config, Mapping):
        mode = str(config.get("take_profit_mode") or "").upper()
        if mode:
            return mode != "NONE"
    mode = str(item.get("take_profit_mode") or "").upper()
    return bool(mode) and mode != "NONE"


__all__ = ["AgentRunResult", "AgentService"]
