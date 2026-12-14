"""Pure helpers for risk evaluation."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from astra_trade.common.money import money_text
from astra_trade.market.indicators.atr import stop_distance
from astra_trade.trading.domain import OrderRequest, PositionSnapshot
from astra_trade.trading.risk.config import RiskConfig, RiskDecision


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


def stop_distance_for_config(atr: Decimal, config: RiskConfig) -> Decimal:
    return stop_distance(atr, config.atr_multiplier)


__all__ = [
    "_adjustment_payload",
    "_grid_overall_stop",
    "_min_volume",
    "_position_notional",
    "_request_notional",
    "_required_margin",
    "money_text",
    "stop_distance_for_config",
]
