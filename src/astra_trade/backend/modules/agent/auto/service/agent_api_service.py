"""Agent 运行时查询与触发服务（从旧 Agent HTTP 子应用迁移的业务层实现）。"""

from __future__ import annotations

from typing import Any, cast

from astra_trade.backend.infra.http import NotFoundError


class SignalNotFoundError(NotFoundError, LookupError):
    """信号记录不存在。"""


async def _current_scope(runtime: Any) -> tuple[int, int]:
    """读取当前交易所/账户归属；运行时未提供时返回 (0, 0)。"""
    resolver = getattr(runtime, "_resolve_account_scope", None)
    if not callable(resolver):
        return 0, 0
    scope = await resolver()
    if not isinstance(scope, dict):
        return 0, 0
    return int(scope.get("exchange_id") or 0), int(scope.get("account_id") or 0)


async def run_once(runtime: Any) -> dict[str, Any]:
    """手动触发一次分析并返回执行结果摘要。"""
    result = await runtime.run_once()
    return {
        "execution_id": result.execution_id,
        "status": result.status,
        "executed": result.executed,
        "error": result.error,
        "decision": result.decision.model_dump() if result.decision else None,
        "results": [
            {
                "symbol": item.symbol,
                "execution_id": item.execution_id,
                "status": item.status,
                "executed": item.executed,
                "error": item.error,
                "decision": item.decision.model_dump() if item.decision else None,
            }
            for item in result.results
        ],
    }


async def list_decisions(
    runtime: Any,
    *,
    limit: int = 100,
    before_ms: int | None = None,
    before_id: int | None = None,
    since_ms: int | None = None,
    symbol: str | None = None,
    action: str | None = None,
) -> list[dict[str, Any]]:
    """决策记录（支持游标分页与筛选）。"""
    return cast(
        list[dict[str, Any]],
        await runtime.repository.list_decisions(
            limit=limit,
            before_ms=before_ms,
            before_id=before_id,
            since_ms=since_ms,
            symbol=symbol,
            action=action,
        ),
    )


async def list_executions(
    runtime: Any,
    *,
    limit: int = 100,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """运行记录（用于把失败的轮次也呈现在决策流里）。"""
    rows = await runtime.repository.list_executions(limit=limit)
    if status:
        wanted = {item.strip().lower() for item in status.split(",") if item.strip()}
        rows = [row for row in rows if str(row.get("status") or "").lower() in wanted]
    return cast(list[dict[str, Any]], rows)


async def list_tool_calls(
    runtime: Any,
    *,
    limit: int = 200,
    execution_ids: str | None = None,
) -> list[dict[str, Any]]:
    """工具调用记录（支持按运行 ID 批量筛选）。"""
    id_list = (
        [item.strip() for item in execution_ids.split(",") if item.strip()]
        if execution_ids is not None
        else None
    )
    return cast(
        list[dict[str, Any]],
        await runtime.repository.list_tool_calls(limit=limit, execution_ids=id_list),
    )


async def list_signals(
    runtime: Any,
    *,
    symbol: str | None = None,
    status: str | None = None,
    setup_type: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """查询波段/多周期候选与被拦截信号流水。"""
    return cast(
        list[dict[str, Any]],
        await runtime.signal_repository.list_signals(
            symbol=symbol, status=status, setup_type=setup_type, limit=limit
        ),
    )


async def signals_performance(runtime: Any, horizon: str = "24h") -> dict[str, Any]:
    """按形态聚合事后期望 R、胜率与 LLM 否决/闸门拦截归因统计。"""
    return cast(
        dict[str, Any],
        await runtime.signal_repository.summarize_performance(horizon=horizon),
    )


async def scan_signals(runtime: Any, symbols: list[str] | None = None) -> dict[str, Any]:
    """手动立即触发一次确定性机会扫描。"""
    return cast(dict[str, Any], await runtime.scan_signals_once(symbols=symbols))


async def signal_detail(runtime: Any, signal_id: str) -> dict[str, Any]:
    """查询单条信号完整详情（含 13 项闸门明细与多窗口结果追踪）。"""
    item = await runtime.signal_repository.get_signal(signal_id)
    if item is None:
        raise SignalNotFoundError(f"信号不存在: {signal_id}")
    outcomes = await runtime.signal_repository.list_outcomes(signal_id)
    return {**item, "outcomes": outcomes}


async def get_setup_config(
    runtime: Any,
    *,
    exchange_id: int | None = None,
    account_id: int | None = None,
) -> dict[str, Any]:
    """读取指定/当前主账户的机会引擎模式、扫盘周期预设、最近扫盘摘要与下次扫盘时间。"""
    cur_ex, cur_acc = await _current_scope(runtime)
    ex_id = int(exchange_id) if exchange_id is not None and exchange_id > 0 else cur_ex
    acc_id = int(account_id) if account_id is not None and account_id > 0 else cur_acc
    cfg = await runtime.signal_repository.get_setup_config(
        exchange_id=ex_id,
        account_id=acc_id,
    )
    last_scan = getattr(runtime, "last_scan", None)
    if last_scan is not None:
        cfg["last_scan"] = last_scan
    scheduler = getattr(runtime, "bar_scheduler", None)
    if scheduler is not None and hasattr(scheduler, "next_scan_ms"):
        cfg["next_scan_ms"] = await scheduler.next_scan_ms()
    return cast(dict[str, Any], cfg)


async def update_setup_config(
    runtime: Any,
    body: dict[str, Any] | None,
    *,
    exchange_id: int | None = None,
    account_id: int | None = None,
) -> dict[str, Any]:
    """更新指定/当前主账户的机会引擎模式、扫盘周期预设与闸门参数。"""
    payload = dict(body or {})
    cur_ex, cur_acc = await _current_scope(runtime)
    raw_ex = exchange_id if exchange_id is not None else payload.pop("exchange_id", None)
    raw_acc = account_id if account_id is not None else payload.pop("account_id", None)
    ex_id = int(raw_ex) if raw_ex is not None and int(raw_ex) > 0 else cur_ex
    acc_id = int(raw_acc) if raw_acc is not None and int(raw_acc) > 0 else cur_acc
    return cast(
        dict[str, Any],
        await runtime.signal_repository.update_setup_config(
            payload,
            exchange_id=ex_id,
            account_id=acc_id,
        ),
    )


def tool_descriptors(runtime: Any) -> list[dict[str, Any]]:
    """返回 Agent 内置工具的完整描述；运行时缺失或异常时返回空列表。"""
    if runtime is None:
        return []
    try:
        descriptors = runtime.tool_descriptors()
    except Exception:
        return []
    return [item for item in (descriptors or []) if isinstance(item, dict)]


def tool_sources(runtime: Any) -> list[dict[str, Any]]:
    """返回工具源清单（内置工具源 + 已登记外部源）。"""
    if runtime is None:
        return []
    service = getattr(runtime, "tool_source_service", None)
    if service is None:
        return []
    try:
        return [dict(item) for item in service.list_sources()]
    except Exception:
        return []


async def model_token_summary() -> dict[str, Any]:
    """Token 总计、模型、日、月聚合。"""
    from astra_trade.backend.modules.agent.auto.service.agent_service import agent_repository

    return await agent_repository().token_summary()


async def list_model_call_logs(
    model_id: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """查看全局或指定模型的逐次调用日志。"""
    from astra_trade.backend.modules.agent.auto.service.agent_service import agent_repository

    return await agent_repository().list_model_calls(model_id=model_id, limit=limit)


__all__ = [
    "SignalNotFoundError",
    "get_setup_config",
    "list_decisions",
    "list_executions",
    "list_model_call_logs",
    "list_signals",
    "list_tool_calls",
    "model_token_summary",
    "run_once",
    "scan_signals",
    "signal_detail",
    "signals_performance",
    "tool_descriptors",
    "tool_sources",
    "update_setup_config",
]
