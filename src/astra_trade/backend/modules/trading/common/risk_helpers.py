"""风控评估的纯辅助函数。"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from decimal import Decimal, InvalidOperation
from typing import Any

from astra_trade.common.domain.atr import stop_distance
from astra_trade.common.domain.risk import RiskConfig, RiskDecision, total_occupied_notional
from astra_trade.common.domain.trading import OrderRequest, PositionSnapshot
from astra_trade.common.utils.money import money_text

ACTIVE_STRATEGY_STATUSES = frozenset({"running", "starting", "stopping", "paused"})


def _request_notional(request: OrderRequest) -> Decimal | None:
    if request.notional is not None:
        return request.notional
    if request.price is not None:
        return request.price * request.volume
    metadata_notional = request.metadata.get("notional")
    if metadata_notional is not None:
        return Decimal(str(metadata_notional))
    return None


def _grid_overall_stop(request: OrderRequest) -> Decimal | None:
    if not request.metadata.get("grid_order"):
        return None
    raw = request.metadata.get("grid_overall_stop_price")
    if raw is None or raw == "":
        return None
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return value if value > 0 else None


def _min_volume(request: OrderRequest) -> Decimal:
    raw = request.metadata.get("min_volume")
    if raw is None:
        return Decimal("1")
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("1")
    return value if value > 0 else Decimal("1")


def _required_margin(request: OrderRequest, notional: Decimal, leverage: int) -> Decimal:
    if leverage <= 0:
        return Decimal("0")
    raw = request.metadata.get("grid_required_margin")
    if request.metadata.get("grid_order") and raw is not None and raw != "":
        try:
            value = Decimal(str(raw))
        except (InvalidOperation, TypeError, ValueError):
            value = None
        if value is not None and value > 0:
            return value
    return notional / Decimal(leverage)


def _adjustment_payload(request: OrderRequest, decision: RiskDecision) -> dict[str, Any]:
    adjusted = decision.adjusted_request
    if adjusted is None:
        return {}
    return {
        "order_volume_requested": str(request.volume),
        "order_volume_effective": str(adjusted.volume),
        "order_notional_requested": str(_request_notional(request)),
        "order_notional_effective": str(adjusted.notional),
    }


def _position_notional(position: PositionSnapshot) -> Decimal:
    if position.notional > 0:
        return abs(position.notional)
    if position.initial_margin > 0 and position.leverage > 0:
        return abs(position.initial_margin * Decimal(position.leverage))
    price = position.mark_price or position.entry_price
    return abs(price * position.volume)


def _strategy_status_value(strategy: Any) -> str:
    """提取策略状态小写文本，兼容领域对象与字典。"""
    raw = (
        strategy.get("status") if isinstance(strategy, Mapping) else getattr(strategy, "status", "")
    )
    value = getattr(raw, "value", raw)
    return str(value or "").strip().lower()


def _strategy_notional(strategy: Any) -> Decimal:
    """估算单个策略占用的名义额度。

    DIRECT 策略取 ``amount * leverage``；GRID 策略取 ``grid.max_position_amount``；
    缺失细节时回退 ``budget``。
    """
    if isinstance(strategy, Mapping):
        for key in ("notional", "max_position_amount", "budget"):
            raw = strategy.get(key)
            if raw is not None and raw != "":
                try:
                    val = Decimal(str(raw))
                except (InvalidOperation, TypeError, ValueError):
                    continue
                if val > 0:
                    return val
        return Decimal("0")
    direct = getattr(strategy, "direct", None)
    if direct is not None:
        return abs(Decimal(direct.amount) * Decimal(direct.leverage))
    grid = getattr(strategy, "grid", None)
    if grid is not None:
        return abs(Decimal(grid.max_position_amount))
    budget = getattr(strategy, "budget", None)
    return abs(Decimal(budget)) if budget is not None else Decimal("0")


def _occupied_maps(
    positions: Iterable[PositionSnapshot],
    active_strategies: Iterable[Any] | None = None,
    *,
    exclude_strategy_id: str | None = None,
) -> tuple[dict[str, Decimal], dict[str, Decimal]]:
    """按交易对汇总持仓名义与在运行策略名义。"""
    pos_by_symbol: dict[str, Decimal] = {}
    for item in positions:
        sym = str(item.symbol or "").strip().upper()
        pos_by_symbol[sym] = pos_by_symbol.get(sym, Decimal("0")) + _position_notional(item)
    strat_by_symbol: dict[str, Decimal] = {}
    for strat in active_strategies or ():
        status = _strategy_status_value(strat)
        if status not in ACTIVE_STRATEGY_STATUSES:
            continue
        sid = (
            strat.get("strategy_id")
            if isinstance(strat, Mapping)
            else getattr(strat, "strategy_id", None)
        )
        if exclude_strategy_id and sid == exclude_strategy_id:
            continue
        sym_raw = (
            strat.get("symbol") if isinstance(strat, Mapping) else getattr(strat, "symbol", "")
        )
        sym = str(sym_raw or "").strip().upper()
        if not sym:
            continue
        is_direct = (
            str(strat.get("mode") or "").upper() == "DIRECT"
            if isinstance(strat, Mapping)
            else getattr(strat, "direct", None) is not None
        )
        if (
            is_direct
            and status in {"running", "paused"}
            and pos_by_symbol.get(sym, Decimal("0")) > 0
        ):
            # DIRECT 已成交持仓时，实际名义敞口以持仓为准，避免张数向下取整后的计划余额虚高总敞口。
            continue
        strat_by_symbol[sym] = strat_by_symbol.get(sym, Decimal("0")) + _strategy_notional(strat)
    return pos_by_symbol, strat_by_symbol


def stop_distance_for_config(atr: Decimal, config: RiskConfig) -> Decimal:
    return stop_distance(atr, config.atr_multiplier)


__all__ = [
    "ACTIVE_STRATEGY_STATUSES",
    "_adjustment_payload",
    "_grid_overall_stop",
    "_min_volume",
    "_occupied_maps",
    "_position_notional",
    "_request_notional",
    "_required_margin",
    "_strategy_notional",
    "money_text",
    "stop_distance_for_config",
    "total_occupied_notional",
]
