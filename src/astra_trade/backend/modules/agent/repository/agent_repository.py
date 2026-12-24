"""Agent 执行、决策与工具调用仓储。"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import and_, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.infra.db import BaseRepository
from astra_trade.backend.modules.agent.models.entity import (
    AgentDecision,
    AgentExecution,
    AgentModelCall,
    AgentToolCall,
)
from astra_trade.common.utils.ids import new_id
from astra_trade.common.utils.time import utc_now_ms


class AgentRepository(BaseRepository[AgentExecution]):
    """Agent 审计记录仓储。"""

    model = AgentExecution

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """绑定会话工厂。"""
        super().__init__(session_factory)
        self._session_factory = session_factory

    async def start_execution(self, *, model: str) -> str:
        """创建运行记录并返回 execution_id。"""
        execution_id = new_id("agx")
        async with self._session_factory() as session:
            session.add(
                AgentExecution(
                    execution_id=execution_id,
                    status="running",
                    model=model,
                    started_at_ms=utc_now_ms(),
                    finished_at_ms=utc_now_ms(),
                )
            )
            await session.commit()
        return execution_id

    async def finish_execution(
        self,
        execution_id: str,
        *,
        status: str,
        error: str = "",
        model: str = "",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        latency_ms: int = 0,
        prompt_hash: str = "",
        prompt_versions_json: str = "[]",
        sentiment_refs_json: str = "[]",
    ) -> None:
        """更新运行记录状态。"""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(AgentExecution).where(AgentExecution.execution_id == execution_id)
            )
            if row is None:
                raise KeyError(f"Agent 执行记录不存在: {execution_id}")
            row.status = status
            row.error = error
            if model:
                row.model = model
            row.prompt_tokens = prompt_tokens
            row.completion_tokens = completion_tokens
            row.latency_ms = latency_ms
            if prompt_hash:
                row.prompt_hash = prompt_hash
            if prompt_versions_json and prompt_versions_json != "[]":
                row.prompt_versions_json = prompt_versions_json
            if sentiment_refs_json and sentiment_refs_json != "[]":
                row.sentiment_refs_json = sentiment_refs_json
            row.finished_at_ms = utc_now_ms()
            await session.commit()

    async def fail_stale_executions(self, *, error: str) -> int:
        """把仍处于 running 的运行记录标记为 failed，返回处理条数。

        Agent 为单进程运行，启动时不存在真正的在途运行，
        残留 running 一律视为上次进程异常退出或被取消留下的僵尸记录。
        """
        async with self._session_factory() as session:
            rows = list(
                await session.scalars(
                    select(AgentExecution).where(AgentExecution.status == "running")
                )
            )
            now_ms = utc_now_ms()
            for row in rows:
                row.status = "failed"
                row.error = error
                row.finished_at_ms = now_ms
            await session.commit()
            return len(rows)

    async def add_decision(
        self,
        *,
        execution_id: str,
        action: str,
        symbol: str = "",
        direction: str = "",
        confidence: float = 0,
        reason: str = "",
        strategy_id: str | None = None,
        decision: Mapping[str, Any] | None = None,
        exchange_id: int = 0,
        account_id: int = 0,
        account_label: str = "",
        model_id: str = "",
        model: str = "",
    ) -> str:
        """写入决策记录并返回 decision_id。

        Args:
            execution_id: 所属运行 ID。
            action: 决策动作。
            symbol: 交易对。
            direction: 交易方向。
            confidence: 置信度。
            reason: 决策理由。
            strategy_id: 关联策略 ID。
            decision: 完整决策模型。
            exchange_id: 决策指向的交易所 ID。
            account_id: 决策指向的账户 ID。
            account_label: 交易所编号 + 账户名，用于历史留档。
            model_id: 产出该决策的模型配置 ID。
            model: 产出该决策的模型名称。

        Returns:
            新决策 ID。
        """
        decision_id = new_id("dec")
        async with self._session_factory() as session:
            session.add(
                AgentDecision(
                    decision_id=decision_id,
                    execution_id=execution_id,
                    exchange_id=exchange_id,
                    account_id=account_id,
                    account_label=account_label,
                    model_id=model_id,
                    model=model,
                    strategy_id=strategy_id,
                    symbol=symbol,
                    action=action,
                    direction=direction,
                    confidence=str(confidence),
                    reason=reason,
                    decision_json=json.dumps(decision or {}, ensure_ascii=False, default=str),
                    created_at_ms=utc_now_ms(),
                )
            )
            await session.commit()
        return decision_id

    async def annotate_decision(self, decision_id: str, extra: Mapping[str, Any]) -> None:
        """把附加审计信息合并进决策 JSON，不覆盖模型原始输出。"""
        if not decision_id or not extra:
            return
        async with self._session_factory() as session:
            row = await session.scalar(
                select(AgentDecision).where(AgentDecision.decision_id == decision_id)
            )
            if row is None:
                return
            try:
                payload = json.loads(row.decision_json)
            except (TypeError, ValueError):
                payload = {}
            if not isinstance(payload, dict):
                payload = {}
            payload.update(dict(extra))
            row.decision_json = json.dumps(payload, ensure_ascii=False, default=str)
            await session.commit()

    async def add_tool_call(
        self,
        *,
        execution_id: str,
        tool_name: str,
        arguments: Mapping[str, Any] | None = None,
        result: Mapping[str, Any] | None = None,
        status: str = "ok",
        error: str = "",
        exchange_id: int = 0,
        account_id: int = 0,
        account_label: str = "",
    ) -> str:
        """写入工具调用记录并返回 call_id。"""
        call_id = new_id("call")
        async with self._session_factory() as session:
            session.add(
                AgentToolCall(
                    call_id=call_id,
                    execution_id=execution_id,
                    exchange_id=exchange_id,
                    account_id=account_id,
                    account_label=account_label,
                    tool_name=tool_name,
                    status=status,
                    arguments_json=json.dumps(arguments or {}, ensure_ascii=False, default=str),
                    result_json=json.dumps(result or {}, ensure_ascii=False, default=str),
                    error=error,
                    created_at_ms=utc_now_ms(),
                )
            )
            await session.commit()
        return call_id

    async def list_executions(self, *, limit: int = 100) -> list[dict[str, Any]]:
        """按时间倒序列出 Agent 运行记录。"""
        async with self._session_factory() as session:
            rows = await session.scalars(
                select(AgentExecution).order_by(AgentExecution.started_at_ms.desc()).limit(limit)
            )
            return [
                {
                    "execution_id": row.execution_id,
                    "status": row.status,
                    "model": row.model,
                    "prompt_tokens": row.prompt_tokens,
                    "completion_tokens": row.completion_tokens,
                    "latency_ms": row.latency_ms,
                    "error": row.error,
                    "started_at_ms": row.started_at_ms,
                    "finished_at_ms": row.finished_at_ms,
                }
                for row in rows
            ]

    async def add_model_call(
        self,
        *,
        execution_id: str,
        model_id: str,
        model: str,
        task: str,
        request: Mapping[str, Any],
        response: str = "",
        status: str = "ok",
        error: str = "",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        latency_ms: int = 0,
        exchange_id: int = 0,
        account_id: int = 0,
        account_label: str = "",
    ) -> dict[str, Any]:
        """持久化一次模型调用，供日志、统计与实时推送共用。"""
        now_ms = utc_now_ms()
        async with self._session_factory() as session:
            row = AgentModelCall(
                call_id=new_id("aml"),
                execution_id=execution_id,
                exchange_id=exchange_id,
                account_id=account_id,
                account_label=account_label,
                model_id=model_id,
                model=model,
                task=task,
                status=status,
                request_json=json.dumps(dict(request), ensure_ascii=False, default=str),
                response_text=response,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                latency_ms=latency_ms,
                error=error,
                created_at_ms=now_ms,
            )
            session.add(row)
            await session.commit()
            return _model_call_dict(row)

    async def list_model_calls(
        self,
        *,
        model_id: str | None = None,
        model: str | None = None,
        execution_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """按时间倒序读取模型调用日志。"""
        statement = select(AgentModelCall).order_by(
            AgentModelCall.created_at_ms.desc(), AgentModelCall.id.desc()
        )
        if model_id:
            statement = statement.where(AgentModelCall.model_id == model_id)
        if model:
            statement = statement.where(AgentModelCall.model == model)
        if execution_id:
            statement = statement.where(AgentModelCall.execution_id == execution_id)
        async with self._session_factory() as session:
            rows = await session.scalars(statement.limit(max(1, min(limit, 1000))))
            return [_model_call_dict(row) for row in rows]

    async def token_summary(self) -> dict[str, Any]:
        """汇总总计、模型、日、月 Token；日/月桶内嵌套每模型小计。"""
        day = func.strftime("%Y-%m-%d", AgentModelCall.created_at_ms / 1000, "unixepoch")
        month = func.strftime("%Y-%m", AgentModelCall.created_at_ms / 1000, "unixepoch")
        calls = select(
            AgentModelCall.model_id.label("model_id"),
            AgentModelCall.model.label("model"),
            day.label("day"),
            month.label("month"),
            func.sum(AgentModelCall.prompt_tokens).label("prompt_tokens"),
            func.sum(AgentModelCall.completion_tokens).label("completion_tokens"),
            func.count().label("calls"),
        ).group_by("model_id", "model", "day", "month")
        legacy_day = func.strftime("%Y-%m-%d", AgentExecution.started_at_ms / 1000, "unixepoch")
        legacy_month = func.strftime("%Y-%m", AgentExecution.started_at_ms / 1000, "unixepoch")
        legacy = (
            select(
                literal("").label("model_id"),
                AgentExecution.model.label("model"),
                legacy_day.label("day"),
                legacy_month.label("month"),
                func.sum(AgentExecution.prompt_tokens).label("prompt_tokens"),
                func.sum(AgentExecution.completion_tokens).label("completion_tokens"),
                func.count().label("calls"),
            )
            .where(
                ~select(AgentModelCall.id)
                .where(AgentModelCall.execution_id == AgentExecution.execution_id)
                .exists()
            )
            .group_by("model", "day", "month")
        )
        statement = calls.union_all(legacy).subquery()
        async with self._session_factory() as session:
            rows = (await session.execute(select(statement).order_by(statement.c.day))).all()
        totals = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "calls": 0}
        models: dict[str, dict[str, Any]] = {}
        daily: dict[str, dict[str, Any]] = {}
        monthly: dict[str, dict[str, Any]] = {}
        # 日/月桶内的模型小计，桶键 -> (模型键 -> 小计)。
        daily_models: dict[str, dict[str, dict[str, Any]]] = {}
        monthly_models: dict[str, dict[str, dict[str, Any]]] = {}

        def _model_bucket(
            store: dict[str, dict[str, dict[str, Any]]],
            bucket_key: str,
            row: Any,
        ) -> dict[str, Any]:
            key = row.model_id or row.model or "未记录模型"
            return store.setdefault(bucket_key, {}).setdefault(
                key,
                {
                    "model_id": row.model_id,
                    "model": row.model,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "calls": 0,
                },
            )

        for row in rows:
            prompt = int(row.prompt_tokens or 0)
            completion = int(row.completion_tokens or 0)
            count = int(row.calls or 0)
            key = row.model_id or row.model or "未记录模型"
            model = models.setdefault(
                key,
                {
                    "model_id": row.model_id,
                    "model": row.model,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "calls": 0,
                },
            )
            day_bucket = daily.setdefault(
                row.day,
                {
                    "date": row.day,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "calls": 0,
                    "models": [],
                },
            )
            month_bucket = monthly.setdefault(
                row.month,
                {
                    "month": row.month,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "calls": 0,
                    "models": [],
                },
            )
            buckets = (totals, model, day_bucket, month_bucket)
            for bucket in buckets:
                bucket["prompt_tokens"] += prompt
                bucket["completion_tokens"] += completion
                bucket["total_tokens"] += prompt + completion
                bucket["calls"] += count
            day_model = _model_bucket(daily_models, row.day, row)
            month_model = _model_bucket(monthly_models, row.month, row)
            for sub in (day_model, month_model):
                sub["prompt_tokens"] += prompt
                sub["completion_tokens"] += completion
                sub["total_tokens"] += prompt + completion
                sub["calls"] += count
        for day_key, day_subs in daily_models.items():
            daily[day_key]["models"] = sorted(
                day_subs.values(), key=lambda row_item: row_item["total_tokens"], reverse=True
            )
        for month_key, month_subs in monthly_models.items():
            monthly[month_key]["models"] = sorted(
                month_subs.values(), key=lambda row_item: row_item["total_tokens"], reverse=True
            )
        return {
            "total": totals,
            "models": sorted(models.values(), key=lambda item: item["total_tokens"], reverse=True),
            "daily": sorted(daily.values(), key=lambda item: item["date"], reverse=True),
            "monthly": sorted(monthly.values(), key=lambda item: item["month"], reverse=True),
        }

    async def latest_decision(
        self,
        *,
        strategy_id: str,
        symbol: str,
        fallback_by_symbol: bool = False,
    ) -> dict[str, Any] | None:
        """读取归属指定策略的最近一条 AI 决策；仅在显式开启时按交易对回退。"""
        async with self._session_factory() as session:
            row = None
            if strategy_id:
                row = await session.scalar(
                    select(AgentDecision)
                    .where(AgentDecision.strategy_id == strategy_id)
                    .order_by(AgentDecision.created_at_ms.desc(), AgentDecision.id.desc())
                    .limit(1)
                )
            if row is None and fallback_by_symbol and symbol:
                row = await session.scalar(
                    select(AgentDecision)
                    .where(AgentDecision.symbol == symbol.upper())
                    .order_by(AgentDecision.created_at_ms.desc(), AgentDecision.id.desc())
                    .limit(1)
                )
            return _decision_dict(row) if row is not None else None

    async def latest_reverse_decision(
        self, *, symbol: str, exchange_id: int = 0, account_id: int = 0
    ) -> dict[str, Any] | None:
        """读取该账户该交易对最近一条已执行的反向研判开仓决策。

        ``reverse_executed`` 写在 ``decision_json`` 里（由 ``annotate_decision`` 合并），
        这里直接用 ``json_extract`` 在 SQL 层过滤：只取真正执行过的反向记录，
        不会被后续大量被拒绝的 ``open_direct`` 决策挤出取数窗口。

        Args:
            symbol: 交易对，大小写不敏感。
            exchange_id: 决策归属的交易所 ID；冷却判定只统计同一交易所。
            account_id: 决策归属的账户 ID；冷却判定只统计同一账户。

        Returns:
            最近一条反向开仓决策；没有时返回 None。
        """
        async with self._session_factory() as session:
            row = await session.scalar(
                select(AgentDecision)
                .where(
                    AgentDecision.symbol == symbol.strip().upper(),
                    AgentDecision.action == "open_direct",
                    AgentDecision.exchange_id == exchange_id,
                    AgentDecision.account_id == account_id,
                    func.json_extract(AgentDecision.decision_json, "$.reverse_executed") == 1,
                )
                .order_by(AgentDecision.created_at_ms.desc(), AgentDecision.id.desc())
                .limit(1)
            )
            return _decision_dict(row) if row is not None else None

    async def list_strategy_decisions(
        self, *, strategy_id: str, limit: int = 50
    ) -> list[dict[str, Any]]:
        """按时间倒序读取归属本策略的多轮 AI 决策。

        只统计决策记录里 ``strategy_id`` 命中本策略的行；同一交易对下其它策略
        或无归属的分析记录不计入，避免详情页混入与本策略无关的决策。

        Args:
            strategy_id: 策略 ID。
            limit: 返回条数上限，最大 500。

        Returns:
            决策明细列表，最新的在前。
        """
        async with self._session_factory() as session:
            rows = await session.scalars(
                select(AgentDecision)
                .where(AgentDecision.strategy_id == strategy_id)
                .order_by(AgentDecision.created_at_ms.desc(), AgentDecision.id.desc())
                .limit(max(1, min(limit, 500)))
            )
            return [_decision_dict(row) for row in rows]

    async def attach_decision_strategy(self, decision_id: str, strategy_id: str) -> None:
        """把决策与实际创建的策略关联起来。"""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(AgentDecision).where(AgentDecision.decision_id == decision_id)
            )
            if row is None:
                raise KeyError(f"AI 决策记录不存在: {decision_id}")
            row.strategy_id = strategy_id
            await session.commit()

    async def list_decisions(
        self,
        *,
        limit: int = 100,
        before_ms: int | None = None,
        before_id: int | None = None,
        since_ms: int | None = None,
        symbol: str | None = None,
        action: str | None = None,
    ) -> list[dict[str, Any]]:
        """按时间倒序分页列出 AI 决策，支持游标与多维筛选。"""
        safe_limit = max(1, min(int(limit), 500))
        statement = select(AgentDecision).order_by(
            AgentDecision.created_at_ms.desc(), AgentDecision.id.desc()
        )
        if before_ms is not None:
            if before_id is not None:
                statement = statement.where(
                    or_(
                        AgentDecision.created_at_ms < before_ms,
                        and_(
                            AgentDecision.created_at_ms == before_ms,
                            AgentDecision.id < before_id,
                        ),
                    )
                )
            else:
                statement = statement.where(AgentDecision.created_at_ms < before_ms)
        if since_ms is not None:
            statement = statement.where(AgentDecision.created_at_ms >= since_ms)
        cleaned_symbol = (symbol or "").strip().upper()
        if cleaned_symbol:
            statement = statement.where(AgentDecision.symbol == cleaned_symbol)
        cleaned_action = (action or "").strip().lower()
        if cleaned_action in {"trade_only", "__trade__"}:
            statement = statement.where(
                AgentDecision.action != "hold",
                AgentDecision.action != "",
            )
        elif cleaned_action:
            statement = statement.where(AgentDecision.action == cleaned_action)
        async with self._session_factory() as session:
            rows = list(await session.scalars(statement.limit(safe_limit)))
            exec_ids = list({r.execution_id for r in rows if r.execution_id})
            exec_map: dict[str, tuple[str, str]] = {}
            if exec_ids:
                exec_rows = await session.execute(
                    select(
                        AgentExecution.execution_id,
                        AgentExecution.status,
                        AgentExecution.error,
                    ).where(AgentExecution.execution_id.in_(exec_ids))
                )
                exec_map = {str(eid): (str(st or ""), str(err or "")) for eid, st, err in exec_rows}
            result: list[dict[str, Any]] = []
            for row in rows:
                item = _decision_dict(row)
                st, err = exec_map.get(row.execution_id, ("", ""))
                item["execution_status"] = st
                item["execution_error"] = err
                result.append(item)
            return result

    async def list_tool_calls(
        self,
        *,
        limit: int = 200,
        execution_ids: Sequence[str] | None = None,
    ) -> list[dict[str, Any]]:
        """按时间倒序列出工具调用；可按运行 ID 批量精确查询。"""
        safe_limit = max(1, min(int(limit), 1000))
        statement = select(AgentToolCall).order_by(
            AgentToolCall.created_at_ms.desc(), AgentToolCall.id.desc()
        )
        if execution_ids is not None:
            cleaned_ids = [str(item).strip() for item in execution_ids if str(item).strip()]
            if not cleaned_ids:
                return []
            statement = statement.where(AgentToolCall.execution_id.in_(cleaned_ids))
        async with self._session_factory() as session:
            rows = await session.scalars(statement.limit(safe_limit))
            return [
                {
                    "call_id": row.call_id,
                    "execution_id": row.execution_id,
                    "exchange_id": row.exchange_id,
                    "account_id": row.account_id,
                    "account_label": row.account_label,
                    "tool_name": row.tool_name,
                    "status": row.status,
                    "arguments": json.loads(row.arguments_json),
                    "result": json.loads(row.result_json),
                    "error": row.error,
                    "created_at_ms": row.created_at_ms,
                }
                for row in rows
            ]


def _model_call_dict(row: AgentModelCall) -> dict[str, Any]:
    """序列化模型调用，解析完整入参。"""
    try:
        request = json.loads(row.request_json)
    except (ValueError, TypeError):
        request = {}
    return {
        "call_id": row.call_id,
        "execution_id": row.execution_id,
        "exchange_id": row.exchange_id,
        "account_id": row.account_id,
        "account_label": row.account_label,
        "model_id": row.model_id,
        "model": row.model,
        "task": row.task,
        "status": row.status,
        "request": request,
        "response": row.response_text,
        "prompt_tokens": row.prompt_tokens,
        "completion_tokens": row.completion_tokens,
        "latency_ms": row.latency_ms,
        "error": row.error,
        "created_at_ms": row.created_at_ms,
    }


def _decision_dict(row: AgentDecision) -> dict[str, Any]:
    """序列化单条 AI 决策。"""
    return {
        "id": row.id,
        "decision_id": row.decision_id,
        "execution_id": row.execution_id,
        "exchange_id": row.exchange_id,
        "account_id": row.account_id,
        "account_label": row.account_label,
        "model_id": row.model_id,
        "model": row.model,
        "strategy_id": row.strategy_id,
        "symbol": row.symbol,
        "action": row.action,
        "direction": row.direction,
        "confidence": row.confidence,
        "reason": row.reason,
        "decision": json.loads(row.decision_json),
        "created_at_ms": row.created_at_ms,
    }


__all__ = ["AgentRepository"]
