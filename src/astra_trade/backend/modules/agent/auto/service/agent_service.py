"""Agent 服务编排。"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import structlog

from astra_trade.backend.modules.agent.auto.common import AgentAction, AgentDecision
from astra_trade.backend.modules.agent.auto.service.context_builder import ContextBuilderMixin
from astra_trade.backend.modules.agent.auto.service.decision_executor import DecisionExecutorMixin
from astra_trade.backend.modules.agent.auto.service.result import AgentRunResult, _ModelUsage
from astra_trade.backend.modules.agent.auto.service.reverse_probe import ReverseProbeMixin
from astra_trade.backend.modules.agent.auto.workflow import WorkflowResult, WorkflowRunner
from astra_trade.backend.modules.agent.common import (
    _ACTIVE_STRATEGY_STATUSES,
    _agent_monitored,
    _decimal_or_none,
)
from astra_trade.backend.modules.agent.repository import AgentRepository
from astra_trade.common.domain.agent import AgentTradeMode
from astra_trade.common.utils.time import utc_now_ms

if TYPE_CHECKING:
    from astra_trade.backend.modules.trading.service import TradingAccountService

logger = structlog.get_logger(__name__)


def agent_repository() -> AgentRepository:
    """延迟创建 Agent 审计仓储，供装配层注入查询 Token 统计与模型调用日志。"""
    return AgentRepository.default()


class AgentService(ContextBuilderMixin, DecisionExecutorMixin, ReverseProbeMixin):
    """Agent 分析与执行编排。"""

    def __init__(
        self,
        repository: AgentRepository,
        backend: TradingAccountService,
        workflow: WorkflowRunner,
        on_call: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        section_collector: Callable[[list[str]], Awaitable[dict[str, object]]] | None = None,
        signal_repository: Any | None = None,
        scanner: Any | None = None,
    ) -> None:
        """绑定审计仓储、交易后端、工作流与可选的波段信号仓储/扫描器。"""
        self._repository = repository
        self._backend = backend
        self._workflow = workflow
        self._on_call = on_call
        self._section_collector = section_collector
        self._signal_repository = signal_repository
        self._scanner = scanner
        self._run_lock = asyncio.Lock()
        # 本次循环对应的交易所/账户归属，写入决策与工具调用审计。
        self._account_scope: dict[str, Any] = {}
        # 反向研判追加的模型用量，汇总进本次运行的执行记录。
        self._reverse_usage = _ModelUsage()
        # 扫描池轮询游标：每轮只扫描一个非必查币种，重启后从头开始。
        self._scan_cursor = 0
        # 持仓例行巡检节流缓存：symbol -> (上次巡检价格, 上次巡检参考 ATR)。
        self._last_patrol_state: dict[str, tuple[Decimal, Decimal]] = {}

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

    async def run_cycle(
        self,
        symbols: list[str],
        *,
        trade_mode: AgentTradeMode = AgentTradeMode.AUTO,
        account_scope: Mapping[str, Any] | None = None,
        trigger: Mapping[str, object] | None = None,
    ) -> AgentRunResult:
        """执行一次闭环；周期与手动运行共用互斥锁。

        Args:
            symbols: 本轮监控的交易对。
            trade_mode: Agent 允许的交易模式。
            account_scope: 运行指向的交易所/账户（用于审计归属）。
            trigger: 触发来源元信息（如 ``reason`` / ``event_ids``）。
        """
        async with self._run_lock:
            return await self._run_cycle_locked(
                symbols,
                trade_mode=trade_mode,
                account_scope=account_scope,
                trigger=trigger,
            )

    async def _run_cycle_locked(
        self,
        symbols: list[str],
        *,
        trade_mode: AgentTradeMode,
        account_scope: Mapping[str, Any] | None = None,
        trigger: Mapping[str, object] | None = None,
    ) -> AgentRunResult:
        """在互斥锁内按「监控与扫描分离」逐个币种执行分析→风控→策略→监控闭环。"""
        trade_mode = AgentTradeMode.normalize(trade_mode)
        self._account_scope = dict(account_scope or {})
        configured = list(
            dict.fromkeys(str(item).strip().upper() for item in symbols if str(item).strip())
        )
        if not configured:
            configured = ["BTC-USDT"]

        setup_mode = await self._setup_engine_mode()
        reason = str((trigger or {}).get("reason") or "scheduled").strip().lower()
        if setup_mode in {"shadow", "live"}:
            if reason == "sentiment_event" and self._scanner is not None:
                raw_syms = (trigger or {}).get("symbols")
                news_syms = (
                    [str(s) for s in raw_syms] if isinstance(raw_syms, (list, tuple)) else []
                )
                self._scanner.record_high_impact_news(news_syms)

            if reason in {"scheduled", "sentiment_event"}:
                mandatory = await self._monitored_symbols(configured)
                if reason == "sentiment_event":
                    raw_syms = (trigger or {}).get("symbols")
                    if isinstance(raw_syms, (list, tuple)) and raw_syms:
                        wanted = {str(s).strip().upper() for s in raw_syms}
                        mandatory = [s for s in mandatory if s in wanted]
                if not mandatory:
                    return AgentRunResult(
                        execution_id="",
                        decision=AgentDecision(
                            action=AgentAction.HOLD,
                            reason="当前无持仓或活跃策略，跳过例行巡检（0 Token）",
                        ),
                        executed=False,
                        status="skipped",
                    )
                results = []
                skipped_reasons: list[str] = []
                for target_symbol in mandatory:
                    if reason == "scheduled" and await self._should_throttle_patrol(target_symbol):
                        skipped_reasons.append(target_symbol)
                        continue
                    sub_trigger = dict(trigger or {})
                    sub_trigger.setdefault("cycle_mode", "monitor")
                    results.append(
                        await self._run_single(
                            target_symbol,
                            trade_mode=trade_mode,
                            account_scope=account_scope,
                            trigger=sub_trigger,
                            allow_open=False,
                        )
                    )
                if not results:
                    return AgentRunResult(
                        execution_id="",
                        decision=AgentDecision(
                            action=AgentAction.HOLD,
                            reason=(
                                f"持仓例行巡检节流跳过（价格波动未达 0.3×ATR）："
                                f"{', '.join(skipped_reasons)}"
                            ),
                        ),
                        executed=False,
                        status="skipped",
                    )
                return self._aggregate_results(results)

            if reason == "setup_candidate":
                raw_syms = (trigger or {}).get("symbols")
                cand_syms = (
                    [str(s).strip().upper() for s in raw_syms if str(s).strip()]
                    if isinstance(raw_syms, (list, tuple))
                    else []
                )
                target_list = cand_syms or [configured[0]]
                results = []
                cand_map = (trigger or {}).get("candidates_by_symbol")
                for target_symbol in target_list:
                    sub_trigger = dict(trigger or {})
                    if isinstance(cand_map, Mapping):
                        sym_payload = cand_map.get(target_symbol)
                        if isinstance(sym_payload, Mapping):
                            sub_trigger.update(sym_payload)
                        else:
                            sub_trigger.pop("signal_id", None)
                    sub_trigger.pop("candidates_by_symbol", None)
                    sub_trigger["symbols"] = [target_symbol]
                    sub_trigger.setdefault("cycle_mode", "setup_review")
                    results.append(
                        await self._run_single(
                            target_symbol,
                            trade_mode=trade_mode,
                            account_scope=account_scope,
                            trigger=sub_trigger,
                            allow_open=(setup_mode == "live" and target_symbol in configured),
                        )
                    )
                return self._aggregate_results(results)

        targets = await self._plan_targets(configured, trigger)
        results = []
        for target_symbol, mode in targets:
            sub_trigger = dict(trigger or {})
            sub_trigger.setdefault("cycle_mode", mode)
            results.append(
                await self._run_single(
                    target_symbol,
                    trade_mode=trade_mode,
                    account_scope=account_scope,
                    trigger=sub_trigger,
                    allow_open=(setup_mode == "off" and target_symbol in configured),
                )
            )
        return self._aggregate_results(results)

    async def _should_throttle_patrol(self, symbol: str) -> bool:
        """持仓例行巡检前置过滤：若现价较上次巡检变动 < 0.3×ATR 则跳过 LLM 调用。"""
        sym = symbol.strip().upper()
        try:
            ticker = await self._backend.get_market_data(sym)
        except Exception:
            return False
        if not isinstance(ticker, Mapping):
            return False
        price = _decimal_or_none(ticker.get("last_price"))
        if price is None or price <= 0:
            return False
        raw_atr = ticker.get("atr14") or ticker.get("atr")
        atr = _decimal_or_none(raw_atr)
        # 无 ATR 时按价格的 0.5% 作为兜底波动参考，避免死循环跳过或完全失灵。
        ref_atr = atr if (atr is not None and atr > 0) else price * Decimal("0.005")
        prev = self._last_patrol_state.get(sym)
        if prev is not None:
            prev_price, prev_atr = prev
            threshold = (prev_atr if prev_atr > 0 else ref_atr) * Decimal("0.3")
            if threshold > 0 and abs(price - prev_price) < threshold:
                return True
        self._last_patrol_state[sym] = (price, ref_atr)
        return False

    async def _setup_engine_mode(self) -> str:
        """读取当前账户的机会引擎模式；未挂载信号仓储时回退 off 兼容旧流程。"""
        if self._signal_repository is None:
            return "off"
        scope = self._scope_fields()
        try:
            cfg = await self._signal_repository.get_setup_config(
                exchange_id=int(scope["exchange_id"]),
                account_id=int(scope["account_id"]),
            )
            return str(cfg.get("mode") or "shadow").strip().lower()
        except Exception as exc:
            logger.warning("agent.setup_config_unavailable", error=str(exc))
            return "off"

    async def _monitored_symbols(self, configured: list[str]) -> list[str]:
        """返回当前存在活跃策略或非零持仓的必查币种列表。"""
        positions = await self._safe_positions()
        strategies = await self._safe_strategies()
        active_symbols = {
            str(item.get("symbol") or "").strip().upper()
            for item in strategies
            if str(item.get("status") or "").strip().lower() in _ACTIVE_STRATEGY_STATUSES
        }
        position_symbols = {
            str(item.get("symbol") or "").strip().upper()
            for item in positions
            if self._has_nonzero_position(item)
        }
        monitored = active_symbols | position_symbols
        return [symbol for symbol in configured if symbol in monitored] + sorted(
            symbol for symbol in monitored if symbol and symbol not in configured
        )

    async def _plan_targets(
        self,
        configured: list[str],
        trigger: Mapping[str, object] | None,
    ) -> list[tuple[str, str]]:
        """选择本轮目标：有运行策略/持仓的币种必查，其余币种按游标轮询扫描。"""
        positions = await self._safe_positions()
        strategies = await self._safe_strategies()
        active_symbols = {
            str(item.get("symbol") or "").strip().upper()
            for item in strategies
            if str(item.get("status") or "").strip().lower() in _ACTIVE_STRATEGY_STATUSES
        }
        position_symbols = {
            str(item.get("symbol") or "").strip().upper()
            for item in positions
            if self._has_nonzero_position(item)
        }
        monitored = active_symbols | position_symbols
        # 已在运行的策略或持仓即使被移出监控配置，仍必须继续监控直到平仓/停止，
        # 避免策略成为「无人看管」状态。
        mandatory = [symbol for symbol in configured if symbol in monitored] + sorted(
            symbol for symbol in monitored if symbol and symbol not in configured
        )
        scan_pool = [symbol for symbol in configured if symbol not in mandatory]
        scan_target = self._pick_scan_target(scan_pool, trigger)
        targets: list[tuple[str, str]] = [(symbol, "monitor") for symbol in mandatory]
        if scan_target:
            targets.append((scan_target, "scan"))
        if not targets:
            targets.append((configured[0], "scan"))
        return targets

    def _pick_scan_target(
        self,
        scan_pool: list[str],
        trigger: Mapping[str, object] | None,
    ) -> str | None:
        """从扫描池选 1 个币种：触发币种优先，否则按轮询游标取下一个。"""
        if not scan_pool:
            return None
        raw_symbols = trigger.get("symbols") if isinstance(trigger, Mapping) else None
        if isinstance(raw_symbols, (list, tuple)):
            for item in raw_symbols:
                candidate = str(item).strip().upper()
                if candidate in scan_pool:
                    return candidate
        index = self._scan_cursor % len(scan_pool)
        self._scan_cursor = (index + 1) % len(scan_pool)
        return scan_pool[index]

    @staticmethod
    def _has_nonzero_position(item: Mapping[str, Any]) -> bool:
        """判断单条持仓是否非零（张数或名义金额大于 0）。"""
        volume = _decimal_or_none(item.get("volume")) or Decimal("0")
        notional = _decimal_or_none(item.get("notional")) or Decimal("0")
        return volume > 0 or notional > 0

    async def _safe_positions(self) -> list[dict[str, Any]]:
        """读取全部持仓；失败时降级为空列表，不阻塞本轮运行。"""
        loader = getattr(self._backend, "get_position", None)
        if loader is None:
            return []
        try:
            items = await loader()
        except Exception as exc:
            logger.warning("agent.positions_unavailable", error=str(exc))
            return []
        return [dict(item) for item in (items or []) if isinstance(item, Mapping)]

    async def _safe_strategies(self) -> list[dict[str, Any]]:
        """读取全部策略；失败时降级为空列表，不阻塞本轮运行。"""
        loader = getattr(self._backend, "get_strategies", None)
        if loader is None:
            return []
        try:
            items = await loader()
        except Exception as exc:
            logger.warning("agent.strategies_unavailable", error=str(exc))
            return []
        return [dict(item) for item in (items or []) if isinstance(item, Mapping)]

    @staticmethod
    def _aggregate_results(results: list[AgentRunResult]) -> AgentRunResult:
        """把多个币种子运行聚合为本轮结果，同时保留每个子运行明细。"""
        if not results:
            return AgentRunResult("", "observed", None)
        if len(results) == 1:
            sub = results[0]
            return AgentRunResult(
                sub.execution_id,
                sub.status,
                sub.decision,
                sub.executed,
                sub.error,
                sub.stage,
                sub.symbol,
                (sub,),
            )
        statuses = [item.status for item in results]
        if all(status == "failed" for status in statuses):
            status = "failed"
        elif any(status == "executed" for status in statuses):
            status = "executed"
        elif any(status == "rejected" for status in statuses):
            status = "rejected"
        else:
            status = "observed"
        primary = next((item for item in results if item.executed), None)
        if primary is None:
            primary = next((item for item in results if item.status == "failed"), results[0])
        errors = [f"{item.symbol}: {item.error}" for item in results if item.error]
        return AgentRunResult(
            primary.execution_id,
            status,
            primary.decision,
            any(item.executed for item in results),
            "; ".join(errors),
            primary.stage,
            ",".join(item.symbol for item in results if item.symbol),
            tuple(results),
        )

    async def _run_single(
        self,
        target_symbol: str,
        *,
        trade_mode: AgentTradeMode,
        account_scope: Mapping[str, Any] | None,
        trigger: Mapping[str, object] | None,
        allow_open: bool = True,
    ) -> AgentRunResult:
        """对单个目标币种执行完整决策闭环，每个目标独立一条 execution 记录。"""
        self._account_scope = dict(account_scope or {})
        self._reverse_usage = _ModelUsage()
        execution_id = await self._repository.start_execution(model="")
        logger.info(
            "agent.cycle_started",
            execution_id=execution_id,
            symbols=[target_symbol],
        )
        set_execution = getattr(self._workflow, "set_execution", None)
        if set_execution is not None:
            set_execution(execution_id)
        try:
            context = await self.build_context(
                [target_symbol],
                trade_mode,
                trigger=trigger,
                target=target_symbol,
                allow_open=allow_open,
            )
            result = await self._workflow.run(context)
        except Exception as exc:
            logger.exception("agent.cycle_failed", execution_id=execution_id, error=str(exc))
            # 失败发生在模型调用之后（如决策不合法）时回填已调用的模型名，
            # 避免运行记录永远停在空 model。
            called_model = await self._last_called_model(execution_id)
            await self._repository.finish_execution(
                execution_id, status="failed", error=str(exc), model=called_model
            )
            # 候选机会复核失败时不能让信号永远停留在 candidate（待复核）。
            if (
                trigger is not None
                and str(trigger.get("reason") or "") == "setup_candidate"
                and self._signal_repository is not None
            ):
                failed_sig_id = str(trigger.get("signal_id") or "").strip()
                if failed_sig_id:
                    with suppress(Exception):
                        await self._signal_repository.transition_status(
                            failed_sig_id,
                            new_status="expired",
                            expected_statuses=["candidate"],
                            reject_code="AGENT_REVIEW_FAILED",
                            execution_id=execution_id,
                        )
            if self._on_call is not None:
                await self._on_call(
                    {
                        "event": "cycle",
                        "execution_id": execution_id,
                        "symbol": target_symbol,
                        "status": "failed",
                        "error": str(exc),
                    }
                )
            return AgentRunResult(
                execution_id,
                "failed",
                None,
                error=str(exc),
                symbol=target_symbol,
            )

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
        decision_symbol = str(result.decision.symbol or "").strip().upper()
        cand_sig_id = (
            str(context.candidate.get("signal_id") or "")
            if isinstance(context.candidate, Mapping)
            else str((trigger or {}).get("signal_id") or "")
        ) or None
        if decision_symbol and decision_symbol != target_symbol.upper():
            executed = False
            error = f"决策币种 {decision_symbol} 不在本轮目标 {target_symbol}"
            strategy_id = None
            stage = "symbol_rejected"
        else:
            executed, error, strategy_id, stage = await self._execute_decision(
                result.decision,
                [target_symbol] if allow_open else [],
                trade_mode=trade_mode,
                execution_id=execution_id,
                decision_id=decision_id,
                candidate_signal_id=cand_sig_id,
            )
        if not executed and cand_sig_id and self._signal_repository is not None:
            terminal_map = {
                "symbol_rejected": ("vetoed", "SYMBOL_MISMATCH"),
                "risk_rejected": ("gate_rejected", "RISK_REJECTED"),
                "start_failed": ("expired", "START_FAILED"),
            }
            mapped = terminal_map.get(stage)
            if mapped is not None:
                await self._signal_repository.transition_status(
                    cand_sig_id,
                    new_status=mapped[0],
                    expected_statuses=["candidate", "approved"],
                    reject_code=mapped[1],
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
        sentiment_refs = _extract_sentiment_refs(context.sections.get("sentiment"))
        await self._repository.finish_execution(
            execution_id,
            status=final_status,
            error=error,
            model=total_model,
            prompt_tokens=total_prompt_tokens,
            completion_tokens=total_completion_tokens,
            latency_ms=total_latency_ms,
            prompt_hash=result.prompt_hash,
            prompt_versions_json=json.dumps(
                list(result.prompt_versions), ensure_ascii=False, default=str
            ),
            sentiment_refs_json=json.dumps(sentiment_refs, ensure_ascii=False, default=str),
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
                    "symbol": target_symbol,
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
        return AgentRunResult(
            execution_id,
            final_status,
            result.decision,
            executed,
            error,
            stage,
            target_symbol,
        )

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


def _extract_sentiment_refs(raw_section: object) -> list[dict[str, Any]]:
    """从上下文 sentiment 分段提取精简审计快照，随交易执行记录永久固化。"""
    if not isinstance(raw_section, Mapping):
        return []
    refs: list[dict[str, Any]] = []
    for symbol, data in raw_section.items():
        if not isinstance(data, Mapping):
            continue
        events = [
            {
                "id": ev.get("id") or ev.get("item_id"),
                "summary": ev.get("summary") or ev.get("ai_summary"),
                "importance": ev.get("importance"),
            }
            for ev in (data.get("top_events") or [])
            if isinstance(ev, Mapping)
        ]
        refs.append(
            {
                "symbol": symbol,
                "composite_score": data.get("composite_score"),
                "label": data.get("label"),
                "narrative": data.get("narrative", ""),
                "events": events,
            }
        )
    return refs
