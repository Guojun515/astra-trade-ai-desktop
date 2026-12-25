"""交易运行时查询与命令服务（从旧 Worker API 迁移的业务层实现）。"""
# mypy: disable-error-code="no-any-return"

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any

import structlog

from astra_trade.backend.modules.trading.service.account_runtime import AccountRuntime
from astra_trade.backend.modules.trading.service.runtime import runtime_summary
from astra_trade.backend.modules.trading.service.strategy_service import (
    create_strategy as create_strategy_command,
)
from astra_trade.backend.modules.trading.service.strategy_service import (
    edit_strategy as edit_strategy_command,
)
from astra_trade.backend.modules.trading.service.strategy_service import (
    migrate_strategy as migrate_strategy_command,
)
from astra_trade.common.domain.risk import ProtectionStatus, RiskConfig, RiskConfigError
from astra_trade.common.domain.strategy import (
    GridMode,
    StrategyDefinition,
    StrategyEventType,
    StrategyMode,
    StrategyStatus,
)
from astra_trade.common.domain.trading import FillSnapshot, PositionSide
from astra_trade.common.utils.money import clean_decimal
from astra_trade.common.utils.time import utc_now_ms

logger = structlog.get_logger(__name__)


class UnknownStrategyAction(LookupError):
    """策略操作名称未识别。"""


def _win_rate(wins: int, losses: int) -> float:
    """胜率：只统计有已实现盈亏的成交。"""
    decided = wins + losses
    return round(wins / decided, 4) if decided else 0.0


def _payload_items(body: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """从请求体提取杠杆条目，非对象元素直接丢弃。"""
    raw = body.get("items")
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, Mapping)]


def _pnl_analysis(
    fills: Sequence[FillSnapshot],
    days: int,
) -> dict[str, Any]:
    """汇总已实现盈亏、手续费与胜率。

    盈亏分析只统计成交，不依赖当前持仓：持仓浮动盈亏属于「当前持仓」页签，
    账户权益变化属于仪表盘，避免无持仓时整页变成 0。

    Args:
        fills: 统计区间内的成交。
        days: 统计区间天数。

    Returns:
        可直接 JSON 序列化的盈亏分析结果。
    """
    realized = sum((fill.realized_pnl for fill in fills), Decimal("0"))
    fees = sum((fill.fee for fill in fills), Decimal("0"))
    wins = sum(1 for fill in fills if fill.realized_pnl > 0)
    losses = sum(1 for fill in fills if fill.realized_pnl < 0)

    symbols: dict[str, dict[str, Any]] = {}
    daily: dict[str, dict[str, Any]] = {}
    for fill in fills:
        symbol_row = symbols.setdefault(
            fill.symbol,
            {
                "symbol": fill.symbol,
                "realized_pnl": Decimal("0"),
                "fees": Decimal("0"),
                "fill_count": 0,
                "win_count": 0,
                "loss_count": 0,
            },
        )
        day_key = datetime.fromtimestamp(fill.created_at_ms / 1000).strftime("%m-%d")
        day_row = daily.setdefault(
            day_key,
            {
                "date": day_key,
                "realized_pnl": Decimal("0"),
                "fees": Decimal("0"),
                "fill_count": 0,
                "win_count": 0,
                "loss_count": 0,
                "symbols": {},
            },
        )
        day_symbol_row = day_row["symbols"].setdefault(
            fill.symbol,
            {
                "symbol": fill.symbol,
                "realized_pnl": Decimal("0"),
                "fees": Decimal("0"),
                "fill_count": 0,
                "win_count": 0,
                "loss_count": 0,
            },
        )
        for row in (symbol_row, day_row):
            row["realized_pnl"] += fill.realized_pnl
            row["fees"] += fill.fee
            row["fill_count"] += 1
        for row in (day_symbol_row,):
            row["realized_pnl"] += fill.realized_pnl
            row["fees"] += fill.fee
            row["fill_count"] += 1
        if fill.realized_pnl > 0:
            symbol_row["win_count"] += 1
            day_row["win_count"] += 1
            day_symbol_row["win_count"] += 1
        elif fill.realized_pnl < 0:
            symbol_row["loss_count"] += 1
            day_row["loss_count"] += 1
            day_symbol_row["loss_count"] += 1

    def _symbol_rows(bucket: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        """把逐日交易对桶转为按盈亏降序的可序列化列表。"""
        return [
            {
                "symbol": row["symbol"],
                "realized_pnl": str(row["realized_pnl"]),
                "fees": str(row["fees"]),
                "fill_count": row["fill_count"],
                "win_count": row["win_count"],
                "loss_count": row["loss_count"],
            }
            for row in sorted(bucket.values(), key=lambda item: item["realized_pnl"], reverse=True)
        ]

    # 持仓维度：无（盈亏分析只看成交）。
    return {
        "days": days,
        "summary": {
            "realized_pnl": str(realized),
            "fees": str(fees),
            "fill_count": len(fills),
            "win_count": wins,
            "loss_count": losses,
            "win_rate": _win_rate(wins, losses),
        },
        "symbols": [
            {
                "symbol": row["symbol"],
                "realized_pnl": str(row["realized_pnl"]),
                "fees": str(row["fees"]),
                "fill_count": row["fill_count"],
                "win_count": row["win_count"],
                "loss_count": row["loss_count"],
                "win_rate": _win_rate(row["win_count"], row["loss_count"]),
            }
            for row in sorted(symbols.values(), key=lambda item: item["realized_pnl"], reverse=True)
        ],
        "daily": [
            {
                "date": row["date"],
                "realized_pnl": str(row["realized_pnl"]),
                "fees": str(row["fees"]),
                "fill_count": row["fill_count"],
                "win_count": row["win_count"],
                "loss_count": row["loss_count"],
                "win_rate": _win_rate(row["win_count"], row["loss_count"]),
                "symbols": _symbol_rows(row["symbols"]),
            }
            for row in sorted(daily.values(), key=lambda item: item["date"], reverse=True)
        ],
    }


def list_accounts(runtime: Any) -> list[dict[str, Any]]:
    """列出已加载的交易所账户。"""
    return [item.summary() for item in runtime.accounts.values()]


def runtime_state(runtime: Any) -> dict[str, Any]:
    """运行状态摘要。"""
    return runtime_summary(runtime)


async def reload_runtime(runtime: Any) -> dict[str, Any]:
    """重新加载交易所账户配置并返回最新状态摘要。"""
    await runtime.reload()
    return runtime_summary(runtime)


async def get_account_snapshot(runtime: Any, account: str | None = None) -> dict[str, Any]:
    """最新账户快照。"""
    selected = runtime.account(account)
    snapshot = await selected.trading.account()
    if snapshot is None:
        return {}
    return {
        "exchange_id": snapshot.exchange_id,
        "account_id": snapshot.account_id,
        "currency": snapshot.currency,
        "equity": str(snapshot.equity),
        "available": str(snapshot.available),
        "margin": str(snapshot.margin),
        "unrealized_pnl": str(snapshot.unrealized_pnl),
        "updated_at_ms": snapshot.updated_at_ms,
    }


async def get_account_pnl(
    runtime: Any,
    account: str | None,
    start_ms: int,
) -> dict[str, Any]:
    """区间盈亏与累计盈亏都按成交汇总计算。

    Note:
        两者都不能用权益差值：权益里含本金，充入或划出资金会被算成盈亏。
        成交口径的已实现盈亏与资金划转无关，因此区间盈亏取 ``start_ms``
        之后的成交汇总，累计盈亏取全历史成交汇总，两者都扣除手续费。
        权益快照只用于展示最新权益，不再参与盈亏计算。
    """
    selected = runtime.account(account)
    repository = selected.trading_repository
    # 最新权益优先取内存快照，保证仪表盘与账户卡片同步刷新。
    latest = await selected.trading.account()
    if latest is None:
        latest = await repository.latest_account()
    # 权益为 0 的快照视为异常读数（旧版逐仓解析会读成 0），不当作有效权益展示。
    latest_equity = latest.equity if latest is not None else None
    if latest_equity is not None and latest_equity <= 0:
        latest_equity = None
    # 区间盈亏：只汇总区间内的成交，与期间的资金划转无关。
    realized, fees, fill_count = await repository.realized_pnl_totals(start_ms)
    range_pnl: str | None = None
    if fill_count > 0:
        range_pnl = str(clean_decimal(realized - fees))
    # 累计盈亏：全历史成交的已实现盈亏扣除手续费。
    realized_all, fees_all, fill_count_all = await repository.realized_pnl_totals()
    total_pnl: str | None = None
    fee_wear_pct: str | None = None
    if fill_count_all > 0:
        total_pnl = str(clean_decimal(realized_all - fees_all))
        if realized_all > 0:
            fee_wear_pct = str((fees_all / realized_all * Decimal("100")).quantize(Decimal("0.1")))
    return {
        "range_pnl": range_pnl,
        "total_pnl": total_pnl,
        "gross_pnl_all": str(clean_decimal(realized_all)) if fill_count_all > 0 else None,
        "total_fees_all": str(clean_decimal(fees_all)) if fill_count_all > 0 else None,
        "fee_wear_pct": fee_wear_pct,
        "latest_equity": str(latest_equity) if latest_equity is not None else None,
        "updated_at_ms": latest.updated_at_ms if latest is not None else None,
    }


async def get_pnl_analysis(runtime: Any, account: str | None, days: int) -> dict[str, Any]:
    """盈亏分析：区间成交汇总（与当前持仓无关）。"""
    selected = runtime.account(account)
    since_ms = utc_now_ms() - days * 86_400_000
    fills = await selected.trading_repository.list_fills_since(since_ms)
    return _pnl_analysis(fills, days)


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


_MANUAL_CLOSE_LINKED_STATUSES = frozenset(
    {
        StrategyStatus.RUNNING,
        StrategyStatus.PAUSED,
        StrategyStatus.PENDING_ENTRY,
    }
)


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


async def _exposure_snapshot(selected: AccountRuntime) -> dict[str, Any]:
    """读取当前持仓、挂单与网格计划，用于计算策略名义占用。"""
    return {
        "positions": await selected.trading.positions(),
        "orders": await selected.trading_repository.list_open_orders(),
        "plans": selected.strategies.grid.plans,
    }


def _occupied_notional(item: Any, snapshot: dict[str, Any]) -> tuple[Decimal, str]:
    """计算策略名义占用（USDT）及来源。

    DIRECT 运行中优先使用持仓与挂单的实际名义额，未运行时使用
    ``amount × leverage`` 的计划额；GRID 优先使用已加载计划的最大敞口。

    Args:
        item: 策略定义。
        snapshot: :func:`_exposure_snapshot` 的结果。

    Returns:
        ``(名义占用, 来源)``；来源为 ``position`` / ``plan`` / ``config`` / ``none``。
    """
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
            # ——那条路径漏了合约面值，会把 BTC/ETH 的敞口放大上百倍。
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


def _leverage_sides(position_mode: str) -> tuple[str, ...]:
    """杠杆下发的持仓方向：双向持仓需分别设置多空两侧。"""
    return ("long", "short") if position_mode == "dual_side" else ("both",)


async def _sync_strategy_budgets(selected: Any) -> None:
    """按交易对把策略预算同步为风控单策略最大名义仓位。"""
    try:
        strategies = await selected.strategy_repository.list_strategies()
        budgets: dict[str, Any] = {}
        for item in strategies:
            config = await selected.risk.config_for(item.symbol)
            budgets[item.symbol] = config.max_position_amount
        if budgets:
            await selected.strategy_repository.sync_budget(budgets)
    except Exception as exc:
        logger.warning("worker.strategy_budget_sync_failed", error=str(exc))


async def _sync_leverage_ceiling(selected: Any) -> None:
    """把风控最大杠杆同步为杠杆表最大值，避免本地校验与账户配置不一致。"""
    derived = await selected.leverage_repository.max_rate()
    if derived <= 0:
        return
    current = await selected.risk.config()
    if current.max_leverage == derived:
        return
    try:
        merged = dict(current.to_dict())
        merged["max_leverage"] = derived
        await selected.risk.update_config(RiskConfig.from_mapping(merged), updated_by="leverage")
    except (RiskConfigError, ValueError) as exc:
        logger.warning("worker.leverage_ceiling_sync_failed", error=str(exc))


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


async def get_risk_config(runtime: Any, account: str | None = None) -> dict[str, Any]:
    """当前风控配置；附带按币种覆盖与参数生效标注以便界面与 Agent 审计。"""
    selected = runtime.account(account)
    payload = (await selected.risk.config()).to_dict()
    payload["symbol_overrides"] = await selected.risk.symbol_overrides()
    reverse_enabled = bool(payload.get("reverse_probe_enabled"))
    payload["effective_flags"] = {
        "reverse_min_confidence": {
            "effective": reverse_enabled,
            "disabled_by": None if reverse_enabled else "reverse_probe_enabled",
        },
        "reverse_cooldown_seconds": {
            "effective": reverse_enabled,
            "disabled_by": None if reverse_enabled else "reverse_probe_enabled",
        },
    }
    return payload


async def save_risk_override(
    runtime: Any,
    account: str | None,
    symbol: str,
    body: Mapping[str, Any],
) -> dict[str, Any]:
    """保存币种覆盖；字段为空即继承账户默认，全部为空则删除覆盖。"""
    selected = runtime.account(account)
    result = await selected.risk_repository.save_override(symbol, dict(body))
    await _sync_strategy_budgets(selected)
    return dict(result)


async def delete_risk_override(
    runtime: Any,
    account: str | None,
    symbol: str,
) -> dict[str, Any]:
    """删除币种覆盖，回到账户默认。"""
    selected = runtime.account(account)
    deleted = await selected.risk_repository.delete_override(symbol)
    await _sync_strategy_budgets(selected)
    return {"symbol": symbol.strip().upper(), "deleted": deleted}


async def list_leverage(
    runtime: Any,
    account: str | None = None,
    *,
    refresh: bool = False,
) -> dict[str, Any]:
    """账户-合约杠杆配置；``refresh`` 为真时回读交易所实际值。"""
    selected = runtime.account(account)
    rows = await selected.leverage_repository.ensure(
        list(selected.config.exchange.symbols),
        margin_mode=selected.config.margin_mode,
        position_side="both",
    )
    getter = getattr(selected.adapter, "get_leverage", None)
    actuals: dict[str, int] = {}
    read_error = ""
    if refresh:
        # 优先一次拿全：逐合约 GET 会把等待时间放大到 N 倍。
        batch = getattr(selected.adapter, "get_leverages", None)
        if batch is not None:
            try:
                actuals = await batch(margin_mode=selected.config.margin_mode)
            except Exception as exc:
                read_error = str(exc)
        elif getter is not None:
            for row in rows:
                try:
                    actual = await getter(
                        symbol=row["symbol"],
                        margin_mode=row["margin_mode"],
                        position_side=row["position_side"],
                    )
                except Exception as exc:
                    read_error = str(exc)
                    continue
                if actual is not None:
                    actuals[row["symbol"]] = actual
    items: list[dict[str, Any]] = [
        {
            **row,
            "actual_lever_rate": actuals.get(row["symbol"]),
            "actual_error": read_error if refresh and not actuals else "",
        }
        for row in rows
    ]
    return {
        "account_id": selected.config.account_id,
        "exchange_id": selected.config.exchange_id,
        "margin_mode": selected.config.margin_mode,
        "position_mode": selected.config.position_mode,
        "trading_enabled": selected.config.trading_enabled,
        "items": items,
    }


async def save_leverage(
    runtime: Any,
    account: str | None,
    body: Mapping[str, Any],
) -> dict[str, Any]:
    """保存期望杠杆；只落库，不下发交易所。"""
    selected = runtime.account(account)
    items = _payload_items(body)
    rows = await selected.leverage_repository.save(items)
    await _sync_leverage_ceiling(selected)
    return {"items": rows}


async def sync_leverage(
    runtime: Any,
    account: str | None,
    body: Mapping[str, Any],
) -> dict[str, Any]:
    """保存并下发杠杆到交易所。

    有持仓或挂单的合约默认跳过（改杠杆会改变强平价），``force`` 为真时
    才真正下发；逐合约返回 ``synced`` / ``skipped`` / ``failed``。
    """
    selected = runtime.account(account)
    raw_items = body.get("items")
    items = _payload_items(body) if raw_items is not None else None
    if items is not None:
        await selected.leverage_repository.save(items)
    force = bool(body.get("force"))
    raw_symbols = body.get("symbols")
    wanted = (
        {str(item).strip().upper() for item in raw_symbols if str(item).strip()}
        if isinstance(raw_symbols, list) and raw_symbols
        else None
    )
    rows = await selected.leverage_repository.list()
    positions = await selected.trading.positions()
    open_orders = await selected.trading_repository.list_open_orders()
    sides = _leverage_sides(selected.config.position_mode)
    getter = getattr(selected.adapter, "get_leverage", None)
    results: list[dict[str, Any]] = []
    for row in rows:
        symbol = row["symbol"]
        if wanted is not None and symbol not in wanted:
            continue
        if not selected.config.trading_enabled and not selected.config.demo:
            message = "账户未开启允许交易，无法设置交易所杠杆"
            await selected.leverage_repository.mark_sync(symbol, status="failed", message=message)
            results.append({"symbol": symbol, "status": "failed", "message": message})
            continue
        holding = any(item.symbol == symbol and item.volume > 0 for item in positions)
        pending = any(item.symbol == symbol for item in open_orders)
        if (holding or pending) and not force:
            message = "存在持仓或挂单，需确认风险后手动下发"
            await selected.leverage_repository.mark_sync(symbol, status="skipped", message=message)
            results.append({"symbol": symbol, "status": "skipped", "message": message})
            continue
        try:
            for side in sides:
                await selected.trading.ensure_leverage(
                    symbol=symbol,
                    leverage=row["lever_rate"],
                    margin_mode=row["margin_mode"],
                    position_side=side,
                )
        except Exception as exc:
            await selected.leverage_repository.mark_sync(symbol, status="failed", message=str(exc))
            results.append({"symbol": symbol, "status": "failed", "message": str(exc)})
            continue
        actual = row["lever_rate"]
        if getter is not None:
            try:
                actual = (
                    await getter(
                        symbol=symbol,
                        margin_mode=row["margin_mode"],
                        position_side=sides[0],
                    )
                    or actual
                )
            except Exception as exc:
                logger.warning("worker.leverage_readback_failed", symbol=symbol, error=str(exc))
        await selected.leverage_repository.mark_sync(symbol, status="synced", actual=actual)
        results.append(
            {
                "symbol": symbol,
                "status": "synced",
                "lever_rate": row["lever_rate"],
                "actual_lever_rate": actual,
                "message": "",
            }
        )
    await _sync_leverage_ceiling(selected)
    return {"items": results, "rows": await selected.leverage_repository.list()}


async def test_exchange(runtime: Any, account: str | None = None) -> dict[str, Any]:
    """测试 HTX 私有连接与权限。"""
    try:
        snapshot = await runtime.account(account).adapter.get_balance()
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    return {
        "ok": True,
        "currency": snapshot.currency,
        "equity": str(snapshot.equity),
        "available": str(snapshot.available),
    }


async def update_risk_config(
    runtime: Any,
    account: str | None,
    body: Mapping[str, Any],
) -> dict[str, Any]:
    """更新风控配置；未提供的字段保留当前值。

    杠杆已改为账户-合约配置，``max_leverage`` 不再接受页面写入，
    而是同步为杠杆表中的最大值，保持本地校验与交易所一致。
    """
    selected = runtime.account(account)
    current = await selected.risk.config()
    merged = current.to_dict()
    merged.update({key: value for key, value in body.items() if key != "max_leverage"})
    derived = await selected.leverage_repository.max_rate()
    if derived > 0:
        merged["max_leverage"] = derived
    config = RiskConfig.from_mapping(merged)
    saved = await selected.risk.update_config(config, updated_by="ui")
    await _sync_strategy_budgets(selected)
    return dict(saved.to_dict())


async def set_kill_switch(
    runtime: Any,
    account: str | None,
    body: Mapping[str, Any],
) -> dict[str, Any]:
    """全局停止/恢复新开仓。"""
    enabled = bool(body.get("enabled"))
    config = await runtime.account(account).risk.set_global_stop(
        enabled, reason=str(body.get("reason") or "ui")
    )
    return dict(config.to_dict())


async def list_risk_records(
    runtime: Any,
    account: str | None = None,
    *,
    strategy_id: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """风控记录。"""
    return await runtime.account(account).risk_repository.list_records(
        strategy_id=strategy_id, limit=limit
    )


__all__ = [
    "UnknownStrategyAction",
    "_occupied_notional",
    "cancel_order",
    "close_position",
    "create_strategy_from_runtime",
    "delete_risk_override",
    "edit_strategy_from_runtime",
    "get_account_pnl",
    "get_account_snapshot",
    "get_pnl_analysis",
    "get_risk_config",
    "get_strategy_detail",
    "list_accounts",
    "list_events",
    "list_leverage",
    "list_orders",
    "list_positions",
    "list_risk_records",
    "list_strategies",
    "migrate_strategy_from_runtime",
    "reload_runtime",
    "run_strategy_action",
    "runtime_state",
    "save_leverage",
    "save_risk_override",
    "set_kill_switch",
    "strategy_payload",
    "sync_leverage",
    "test_exchange",
    "update_risk_config",
]
