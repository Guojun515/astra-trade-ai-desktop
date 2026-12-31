"""持仓、订单、事件查询与手动撤单/平仓命令。"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

import structlog

from astra_trade.backend.modules.trading.service.account_runtime import AccountRuntime
from astra_trade.common.domain.risk import ProtectionStatus
from astra_trade.common.domain.strategy import (
    GridMode,
    StrategyDefinition,
    StrategyMode,
    StrategyStatus,
)
from astra_trade.common.domain.trading import PositionSide

logger = structlog.get_logger(__name__)

_MANUAL_CLOSE_LINKED_STATUSES = frozenset(
    {
        StrategyStatus.RUNNING,
        StrategyStatus.PAUSED,
        StrategyStatus.PENDING_ENTRY,
    }
)


async def list_positions(runtime: Any, account: str | None = None) -> list[dict[str, Any]]:
    """当前持仓；字段口径与交易所持仓一致。"""
    items = await runtime.account(account).trading.positions()
    return [
        {
            "exchange_id": item.exchange_id,
            "account_id": item.account_id,
            "symbol": item.symbol,
            "position_side": item.position_side.value,
            "margin_mode": item.margin_mode,
            "volume": str(item.volume),
            "available": str(item.available),
            "notional": str(item.notional),
            "initial_margin": str(item.initial_margin),
            "entry_price": str(item.entry_price),
            "mark_price": str(item.mark_price),
            "unrealized_pnl": str(item.unrealized_pnl),
            "profit_rate": (str(item.profit_rate) if item.profit_rate is not None else None),
            "margin_rate": (str(item.margin_rate) if item.margin_rate is not None else None),
            "leverage": item.leverage,
            "liquidation_price": (
                str(item.liquidation_price) if item.liquidation_price is not None else None
            ),
        }
        for item in items
    ]


async def list_orders(
    runtime: Any,
    account: str | None = None,
    *,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """最近订单。"""
    selected = runtime.account(account)
    items = await selected.trading_repository.list_orders(limit=limit)
    # 成交手续费按订单汇总（逐笔成交表求和），无成交记录时为 0。
    fees = await selected.trading_repository.fee_totals_by_order(
        [item.local_order_id for item in items]
    )
    return [
        {
            "local_order_id": item.local_order_id,
            "exchange_id": item.exchange_id,
            "account_id": item.account_id,
            "exchange_order_id": item.exchange_order_id,
            "symbol": item.symbol,
            "side": item.side.value,
            "position_side": item.position_side.value,
            "order_type": item.order_type.value,
            "status": item.status.value,
            "price": str(item.price) if item.price is not None else None,
            "volume": str(item.volume),
            "filled_volume": str(item.filled_volume),
            "avg_price": str(item.avg_price),
            "fee": str(fees.get(item.local_order_id, Decimal("0"))),
            "reduce_only": item.reduce_only,
            "strategy_id": item.strategy_id,
            "created_at_ms": item.created_at_ms,
            "updated_at_ms": item.updated_at_ms,
        }
        for item in items
    ]


async def list_events(
    runtime: Any,
    account: str | None = None,
    *,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """合并策略执行、关键交易与风控事件，按时间倒序返回。"""
    selected = runtime.account(account)
    trade_events, strategy_events, risk_records, strategies = await asyncio.gather(
        selected.trading_repository.list_events(limit=limit, exclude_routine=True),
        selected.strategy_repository.list_recent_executions(limit=limit),
        selected.risk_repository.list_records(limit=limit),
        selected.strategies.list_strategies(),
    )
    strategy_names = {item.strategy_id: item.name for item in strategies}
    risk_events = [
        {
            "event_id": record["record_id"],
            "category": "risk",
            "strategy_id": record["strategy_id"],
            "strategy_name": strategy_names.get(record["strategy_id"], ""),
            "symbol": record["symbol"],
            "event_type": record["record_type"],
            "status": record["status"],
            "message": record["reason"],
            "payload": {
                **record["payload"],
                "position_side": record["position_side"],
                "stop_loss_price": record["stop_loss_price"],
                "take_profit_price": record["take_profit_price"],
            },
            "created_at_ms": record["created_at_ms"],
        }
        for record in risk_records
        if not (
            record["record_type"] == "check" and record["status"] in {"approved", "strategy_start"}
        )
    ]
    # 合约规格每轮都会校准，重复的 adjusted 记录不属于需要关注的业务事件。
    items = [
        *trade_events,
        *risk_events,
        *(item for item in strategy_events if item.get("event_type") != "adjusted"),
    ]
    items.sort(key=lambda item: item.get("created_at_ms", 0), reverse=True)
    return items[:limit]


async def cancel_order(
    runtime: Any,
    account: str | None,
    local_order_id: str,
) -> dict[str, Any]:
    """撤销订单（KeyError 表示订单不存在；其余异常由 API 转 400）。"""
    order = await runtime.account(account).trading.cancel(local_order_id)
    return {"local_order_id": order.local_order_id, "status": order.status.value}


async def _resolve_strategy_position_side(
    selected: AccountRuntime,
    strategy: StrategyDefinition,
) -> str:
    """解析策略当前实际持仓方向（``long`` / ``short``），无法判定时返回空串。"""
    if strategy.mode is StrategyMode.DIRECT:
        config = strategy.direct
        if config is None:
            return ""
        if config.direction in {"long", "short"}:
            return config.direction
        protection = await selected.risk.latest_protection(strategy.strategy_id)
        if protection is not None and protection.status in {
            ProtectionStatus.ACTIVE,
            ProtectionStatus.PENDING,
        }:
            return protection.position_side
        return ""
    if strategy.mode is StrategyMode.GRID:
        plan = selected.grid.plans.get(strategy.strategy_id)
        if plan is not None:
            return plan.stop_side
        protection = await selected.risk.latest_protection(strategy.strategy_id)
        if protection is not None and protection.status in {
            ProtectionStatus.ACTIVE,
            ProtectionStatus.PENDING,
        }:
            return protection.position_side
        if strategy.grid is not None:
            if strategy.grid.grid_mode is GridMode.LONG:
                return "long"
            if strategy.grid.grid_mode is GridMode.SHORT:
                return "short"
        return ""
    return ""


async def _match_manual_close_strategies(
    selected: AccountRuntime,
    *,
    strategy_id: str,
    symbol: str,
    side: PositionSide,
) -> list[StrategyDefinition]:
    """匹配本次手动全平需要联动结束的策略（方向不符或无法判定的策略不误停）。"""
    repository = getattr(selected, "strategy_repository", None)
    if repository is None:
        return []
    target_symbol = symbol.strip().upper()
    if not target_symbol:
        return []
    if strategy_id:
        strategy = await repository.get(strategy_id)
        if strategy is None or strategy.status not in _MANUAL_CLOSE_LINKED_STATUSES:
            return []
        if str(strategy.symbol or "").strip().upper() != target_symbol:
            return []
        resolved = await _resolve_strategy_position_side(selected, strategy)
        if resolved and resolved != side.value:
            return []
        return [strategy]
    try:
        strategies = await repository.list_strategies()
    except Exception as exc:
        logger.warning("manual_close.list_strategies_failed", symbol=target_symbol, error=str(exc))
        return []
    matched: list[StrategyDefinition] = []
    for strategy in strategies:
        if str(strategy.symbol or "").strip().upper() != target_symbol:
            continue
        if strategy.status not in _MANUAL_CLOSE_LINKED_STATUSES:
            continue
        resolved = await _resolve_strategy_position_side(selected, strategy)
        if not resolved or resolved != side.value:
            continue
        matched.append(strategy)
    return matched


async def _close_linked_strategies(
    selected: AccountRuntime,
    strategies: list[StrategyDefinition],
) -> dict[str, Any]:
    """按统一策略退出链路平仓：撤挂单、关保护、置 STOPPED 并收口关联信号。"""
    closed_strategy_ids: list[str] = []
    orders: list[Any] = []
    for strategy in strategies:
        result = await selected.strategies.close(strategy.strategy_id, reason="manual_ui")
        closed_strategy_ids.append(strategy.strategy_id)
        if isinstance(result, (list, tuple)):
            orders.extend(item for item in result if item is not None)
        elif result is not None:
            orders.append(result)
    first = orders[0] if orders else None
    status_obj = getattr(first, "status", None)
    status_text = str(getattr(status_obj, "value", status_obj) or "") or "stopped"
    return {
        "local_order_id": getattr(first, "local_order_id", "") or "",
        "status": status_text,
        "strategy_ids": closed_strategy_ids,
    }


async def close_position(
    runtime: Any,
    account: str | None,
    body: Mapping[str, Any],
) -> dict[str, Any]:
    """手动平仓（只允许减仓）；全平后同步停止关联策略并收口信号状态。"""
    selected = runtime.account(account)
    side = PositionSide(str(body.get("position_side") or ""))
    raw_volume = body.get("volume")
    if raw_volume is None:
        raise ValueError("缺少平仓数量")
    volume = Decimal(str(raw_volume))
    if volume <= 0:
        raise ValueError("平仓数量必须大于 0")
    symbol = str(body.get("symbol") or "").strip()
    strategy_id = str(body.get("strategy_id") or "").strip()

    full_close = True
    positions_loader = getattr(selected.trading, "positions", None)
    if callable(positions_loader):
        try:
            positions = await positions_loader()
        except Exception as exc:
            logger.warning("manual_close.load_positions_failed", symbol=symbol, error=str(exc))
            positions = None
        if positions is not None:
            position = next(
                (
                    item
                    for item in positions
                    if str(item.symbol).strip().upper() == symbol.upper()
                    and getattr(item.position_side, "value", item.position_side) == side.value
                ),
                None,
            )
            full_close = volume >= Decimal(str(position.volume)) if position is not None else True
        else:
            # 无法读取本地持仓时保持原行为，只按请求数量减仓，不擅自结束策略。
            full_close = False

    if full_close:
        strategies = await _match_manual_close_strategies(
            selected, strategy_id=strategy_id, symbol=symbol, side=side
        )
        if strategies:
            return await _close_linked_strategies(selected, strategies)

    order = await selected.trading.close_position(
        symbol=symbol,
        position_side=side,
        volume=str(volume),
        strategy_id=body.get("strategy_id"),
        reason="manual_ui",
    )
    return {"local_order_id": order.local_order_id, "status": order.status.value}


__all__ = [
    "cancel_order",
    "close_position",
    "list_events",
    "list_orders",
    "list_positions",
]
