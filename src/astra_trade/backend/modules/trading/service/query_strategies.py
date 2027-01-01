"""策略查询、名义敞口计算与生命周期命令。"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from astra_trade.backend.modules.trading.service.account_runtime import AccountRuntime
from astra_trade.backend.modules.trading.service.strategy_service import (
    create_strategy as create_strategy_command,
)
from astra_trade.backend.modules.trading.service.strategy_service import (
    edit_strategy as edit_strategy_command,
)
from astra_trade.backend.modules.trading.service.strategy_service import (
    migrate_strategy as migrate_strategy_command,
)
from astra_trade.common.domain.strategy import (
    StrategyEventType,
    StrategyMode,
    StrategyStatus,
)


class UnknownStrategyAction(LookupError):
    """策略操作名称未识别。"""


async def _exposure_snapshot(selected: AccountRuntime) -> dict[str, Any]:
    """读取当前持仓、挂单与网格计划，用于计算策略名义占用。"""
    return {
        "positions": await selected.trading.positions(),
        "orders": await selected.trading_repository.list_open_orders(),
        "plans": selected.strategies.grid.plans,
    }


def _symbol_exposure(snapshot: dict[str, Any], symbol: str) -> Decimal:
    """汇总同一交易对的持仓与挂单名义金额。"""
    total = Decimal("0")
    for position in snapshot["positions"]:
        if position.symbol != symbol:
            continue
        if position.notional > 0:
            total += abs(position.notional)
        elif position.initial_margin > 0 and position.leverage > 0:
            # 没有交易所口径的名义金额时用保证金反推，避免退回价格乘张数
            total += abs(position.initial_margin * Decimal(position.leverage))
        else:
            price = position.mark_price or position.entry_price
            total += abs(price * position.volume)
    for order in snapshot["orders"]:
        if order.symbol != symbol or getattr(order, "reduce_only", False):
            # 减仓单（止盈/止损）不增加敞口，不计入占用。
            continue
        price = order.price or order.avg_price
        remaining = order.remaining_volume
        if price is not None and price > 0 and remaining > 0:
            total += abs(price * remaining)
    return total


def _occupied_notional(item: Any, snapshot: dict[str, Any]) -> tuple[Decimal, str]:
    """计算策略名义占用（USDT）及来源。"""
    if item.status in {StrategyStatus.STOPPED, StrategyStatus.EXPIRED}:
        return Decimal("0"), "none"
    if item.mode is StrategyMode.GRID:
        plan = snapshot["plans"].get(item.strategy_id)
        if plan is not None:
            return abs(plan.max_exposure), "plan"
    if item.status in {StrategyStatus.RUNNING, StrategyStatus.PAUSED, StrategyStatus.STARTING}:
        actual = _symbol_exposure(snapshot, item.symbol)
        if actual > 0:
            return actual, "position"
    if item.mode is StrategyMode.DIRECT and item.direct is not None:
        return abs(item.direct.amount * Decimal(item.direct.leverage)), "config"
    return Decimal("0"), "none"


def _order_ids(result: Any) -> list[str]:
    """把平仓结果转换为订单 ID 列表。"""
    if result is None:
        return []
    if isinstance(result, list):
        return [item.local_order_id for item in result]
    return [result.local_order_id]


def _direct_dict(config: Any) -> dict[str, Any] | None:
    """DIRECT 配置序列化。"""
    if config is None:
        return None
    return {
        "direction": config.direction,
        "amount": str(config.amount),
        "leverage": config.leverage,
        "contract_size": str(config.contract_size),
        "take_profit_mode": config.take_profit_mode.value,
        "take_profit_distance": (
            str(config.take_profit_distance) if config.take_profit_distance is not None else None
        ),
        "price_tick": str(config.price_tick),
        "min_volume": str(config.min_volume),
    }


def _grid_dict(config: Any) -> dict[str, Any] | None:
    """GRID 配置序列化。"""
    if config is None:
        return None
    return {
        "grid_mode": config.grid_mode.value,
        "lower_price": str(config.lower_price),
        "upper_price": str(config.upper_price),
        "grid_count": config.grid_count,
        "quantity_per_grid": str(config.quantity_per_grid),
        "contract_size": str(config.contract_size),
        "price_tick": str(config.price_tick),
        "take_profit_mode": config.take_profit_mode.value,
        "take_profit_distance": (
            str(config.take_profit_distance) if config.take_profit_distance is not None else None
        ),
        "stop_atr_multiplier": str(config.stop_atr_multiplier),
        "max_position_amount": str(config.max_position_amount),
    }


def _strategy_dict(item: Any) -> dict[str, Any]:
    """把策略对象转换为 API 字典。"""
    return {
        "strategy_id": item.strategy_id,
        "name": item.name,
        "source": item.source.value,
        "source_execution_id": item.source_execution_id,
        "source_decision_id": item.source_decision_id,
        "agent_monitored": item.agent_monitored,
        "exchange_id": item.exchange_id,
        "account_id": item.account_id,
        "symbol": item.symbol,
        "mode": item.mode.value,
        "status": item.status.value,
        "budget": str(item.budget),
        "stop_loss_enabled": item.stop_loss_enabled,
        "error": item.error,
        "created_at_ms": item.created_at_ms,
        "updated_at_ms": item.updated_at_ms,
        "direct": _direct_dict(item.direct),
        "grid": _grid_dict(item.grid),
    }


async def strategy_payload(
    selected: AccountRuntime,
    item: Any,
    *,
    snapshot: dict[str, Any] | None = None,
    position_limit: Decimal | None = None,
    last_fill_at: int | None = None,
) -> dict[str, Any]:
    """策略 API 数据附带最近一条 AI 决策与名义占用。"""
    if snapshot is None:
        snapshot = await _exposure_snapshot(selected)
    if position_limit is None:
        # 单策略名义上限按币种取：账户默认叠加币种覆盖。
        position_limit = (await selected.risk.config_for(item.symbol)).max_position_amount
    occupied, occupied_source = _occupied_notional(item, snapshot)
    payload = _strategy_dict(item)
    payload["ai_decision"] = (
        await selected.decision_lookup.latest_decision(
            strategy_id=item.strategy_id, symbol=item.symbol
        )
        if selected.decision_lookup is not None
        else None
    )
    is_running_grid = item.mode is StrategyMode.GRID and item.status is StrategyStatus.RUNNING
    engine_loaded = item.strategy_id in selected.strategies.grid.plans if is_running_grid else None
    monitoring = selected.strategies.grid.monitoring(item.strategy_id)
    payload.update(
        {
            "engine_loaded": engine_loaded,
            "open_order_count": len(selected.strategies.grid.orders(item.strategy_id)),
            "health": (
                "error"
                if item.status is StrategyStatus.ERROR
                else "unavailable"
                if engine_loaded is False
                else "healthy"
            ),
            "generation": monitoring["generation"],
            "last_fill_at": (
                monitoring["last_fill_at"]
                if monitoring["last_fill_at"] is not None
                else last_fill_at
            ),
            "agent_monitored": item.agent_monitored,
            "occupied_notional": str(occupied),
            "occupied_source": occupied_source,
            "risk_position_limit": str(position_limit),
        }
    )
    return payload


async def list_strategies(runtime: Any, account: str | None = None) -> list[dict[str, Any]]:
    """策略列表。"""
    selected = runtime.account(account)
    items = await selected.strategies.list_strategies()
    if not items:
        return []
    # 持仓/挂单只读一次；名义上限按币种取（账户默认 + 币种覆盖）。
    snapshot = await _exposure_snapshot(selected)
    symbols = {item.symbol for item in items}
    limits = {
        symbol: (await selected.risk.config_for(symbol)).max_position_amount for symbol in symbols
    }
    fill_times = await selected.strategy_repository.latest_fill_times(
        [item.strategy_id for item in items]
    )
    return [
        await strategy_payload(
            selected,
            item,
            snapshot=snapshot,
            position_limit=limits.get(item.symbol),
            last_fill_at=fill_times.get(item.strategy_id),
        )
        for item in items
    ]


async def get_strategy_detail(
    runtime: Any,
    account: str | None,
    strategy_id: str,
) -> dict[str, Any]:
    """策略详情。"""
    selected = runtime.account(account)
    item = await selected.strategies.get(strategy_id)
    payload = await strategy_payload(selected, item)
    # 详情页只看归属本策略的决策；列表页只带最近一条，避免逐策略查询。
    payload["ai_decisions"] = (
        await selected.decision_lookup.list_strategy_decisions(strategy_id=strategy_id)
        if selected.decision_lookup is not None
        else []
    )
    payload["executions"] = await selected.strategy_repository.list_executions(strategy_id)
    if payload["last_fill_at"] is None:
        payload["last_fill_at"] = next(
            (
                event["created_at_ms"]
                for event in payload["executions"]
                if event.get("event_type")
                in {StrategyEventType.FILLED.value, StrategyEventType.POSITION_OPENED.value}
            ),
            None,
        )
    return payload


async def create_strategy_from_runtime(
    runtime: Any,
    account: str | None,
    body: Mapping[str, Any],
) -> dict[str, Any]:
    """创建策略（Agent/UI 共用）；策略归属于 account 指定的账户。"""
    return await create_strategy_command(runtime.account_service_for(account), dict(body))


async def edit_strategy_from_runtime(
    runtime: Any,
    account: str | None,
    strategy_id: str,
    body: Mapping[str, Any],
) -> dict[str, Any]:
    """编辑未启动或已停止且无持仓、无委托的策略。"""
    payload = {**body, "strategy_id": strategy_id}
    return await edit_strategy_command(runtime.account_service_for(account), dict(payload))


async def migrate_strategy_from_runtime(
    runtime: Any,
    account: str | None,
    strategy_id: str,
    body: Mapping[str, Any],
) -> dict[str, Any]:
    """迁移未成交限价挂单策略：撤销旧挂单并按新信号改价重挂。"""
    payload = {**body, "strategy_id": strategy_id}
    return await migrate_strategy_command(runtime.account_service_for(account), dict(payload))


async def run_strategy_action(
    runtime: Any,
    account: str | None,
    strategy_id: str,
    action: str,
) -> dict[str, Any]:
    """启动、暂停、恢复、停止或平仓策略。"""
    selected = runtime.account(account)
    strategies = selected.strategies
    if action == "start":
        result = await strategies.start(strategy_id)
        target = result.strategy if hasattr(result, "strategy") else result
        return await strategy_payload(selected, target)
    if action == "pause":
        return await strategy_payload(selected, await strategies.pause(strategy_id))
    if action == "resume":
        return await strategy_payload(selected, await strategies.resume(strategy_id))
    if action == "stop":
        return await strategy_payload(selected, await strategies.stop(strategy_id))
    if action == "close":
        closed = await strategies.close(strategy_id)
        return {"strategy_id": strategy_id, "orders": _order_ids(closed)}
    if action == "early-exit":
        exited = await strategies.early_exit(strategy_id, reason="agent")
        return {"strategy_id": strategy_id, "orders": _order_ids(exited)}
    raise UnknownStrategyAction(f"未知操作: {action}")


__all__ = [
    "UnknownStrategyAction",
    "_occupied_notional",
    "create_strategy_from_runtime",
    "edit_strategy_from_runtime",
    "get_strategy_detail",
    "list_strategies",
    "migrate_strategy_from_runtime",
    "run_strategy_action",
    "strategy_payload",
]
