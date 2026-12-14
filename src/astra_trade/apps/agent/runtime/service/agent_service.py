"""Agent 服务编排。"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from typing import Any

import structlog

from astra_trade.apps.agent.contracts.context import AgentContext
from astra_trade.apps.agent.contracts.decision import AgentAction, AgentDecision
from astra_trade.apps.agent.runtime.limits import _agent_monitored
from astra_trade.apps.agent.runtime.service.context_builder import ContextBuilderMixin
from astra_trade.apps.agent.runtime.service.decision_executor import DecisionExecutorMixin
from astra_trade.apps.agent.runtime.service.result import AgentRunResult, _ModelUsage
from astra_trade.apps.agent.runtime.service.reverse_probe import ReverseProbeMixin
from astra_trade.apps.agent.tools.backend import ToolBackend
from astra_trade.apps.agent.workflow import WorkflowResult
from astra_trade.apps.agent.workflow.runner import WorkflowRunner
from astra_trade.libs.common.time import utc_now_ms
from astra_trade.libs.domain.agent import AgentTradeMode
from astra_trade.libs.storage.repositories.agent import AgentRepository

logger = structlog.get_logger(__name__)


class AgentService(ContextBuilderMixin, DecisionExecutorMixin, ReverseProbeMixin):
    """Agent 分析与执行编排。"""

    def __init__(
        self,
        repository: AgentRepository,
        backend: ToolBackend,
        workflow: WorkflowRunner,
        on_call: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        section_collector: Callable[[list[str]], Awaitable[dict[str, object]]] | None = None,
    ) -> None:
        """绑定审计仓储、交易后端与工作流。"""
        self._repository = repository
        self._backend = backend
        self._workflow = workflow
        self._on_call = on_call
        self._section_collector = section_collector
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
            context = await self.build_context(symbols, trade_mode, trigger=trigger)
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
