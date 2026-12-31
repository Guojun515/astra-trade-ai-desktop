"""``TradingAccountService`` 风控预检、ATR 与网格参数推导混入。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import structlog

from astra_trade.backend.modules.trading.common import _occupied_maps
from astra_trade.backend.modules.trading.engine import MarketData, StrategyEngine, TradingEngine
from astra_trade.backend.modules.trading.engine.direct import build_direct_plan
from astra_trade.backend.modules.trading.engine.grid import calculate_grid, margin_requirement
from astra_trade.backend.modules.trading.service.risk_service import RiskManager
from astra_trade.backend.modules.trading.service.trading_account_helpers import (
    _contract_value,
    _decimal,
    _grid_leverage_for,
    _position_notional,
    _strategy_configs,
    _suggest_grid_band,
    _suggest_grid_quantity,
)
from astra_trade.common.domain.atr import MAX_STOP_ATR_MULTIPLE
from astra_trade.common.domain.risk import (
    RiskDecision,
    amount_text,
    margin_cap,
    margins_by_leverage,
    total_occupied_notional,
)
from astra_trade.common.domain.strategy import (
    GridConfig,
    GridMode,
    StrategyMode,
    StrategyValidationError,
    decimal_or_none,
)
from astra_trade.common.domain.trading import OrderRequest, OrderSide, OrderType, PositionSide
from astra_trade.common.utils.time import utc_now_ms

logger = structlog.get_logger(__name__)

# 行情断流导致预检拒绝时，提示模型的重试间隔；与 hub 的 REST 兜底节流同档。
_PREFLIGHT_RETRY_AFTER_MS = 5_000

# 反算每格建议张数时用的单位计划预算：只取「每张」的名义量，先给足避免被拒。
_UNIT_PLAN_BUDGET = Decimal("1000000000")


class TradingAccountPreflightMixin:
    """为 ``TradingAccountService`` 提供风控预检、ATR 与网格参数计算能力。"""

    if TYPE_CHECKING:
        _market: MarketData
        _trading: TradingEngine
        _strategies: StrategyEngine
        _risk: RiskManager

        async def _leverage_rate(self, symbol: str, fallback: int) -> int: ...
        async def _contract_rule(self, symbol: str) -> dict[str, Any]: ...

    async def _renew_stale_market(self, symbol: str) -> dict[str, Any]:
        """行情陈旧时主动 REST 续期一次，并返回新鲜度明细。"""
        guard = getattr(self._risk, "freshness", None)
        if guard is None:
            return {}
        detail: dict[str, Any] = {}
        if guard.is_stale(symbol):
            detail["stale_ms_before"] = guard.stale_duration_ms(symbol)
            renewed = False
            fetch = getattr(self._market, "ticker_snapshot", None) or getattr(
                self._market, "ticker", None
            )
            if fetch is not None:
                try:
                    await fetch(symbol)
                    guard.record_update(symbol, utc_now_ms())
                    renewed = True
                except Exception as exc:
                    logger.warning(
                        "worker.preflight_market_renew_failed", symbol=symbol, error=str(exc)
                    )
            detail["renewed"] = renewed
        detail["stale"] = guard.is_stale(symbol)
        detail["stale_ms"] = guard.stale_duration_ms(symbol)
        detail["max_stale_ms"] = guard.max_stale_ms
        return detail

    async def check_strategy_risk(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """在创建策略前预检 DIRECT 计划或 GRID 整体敞口。"""
        mode, symbol, direct, grid = _strategy_configs(
            params,
            await self._contract_rule(str(params.get("symbol") or "BTC-USDT")),
            await self._risk.config_for(str(params.get("symbol") or "BTC-USDT")),
        )
        risk_config = await self._risk.config_for(symbol)
        if direct is not None:
            fallback_leverage = direct.leverage
        else:
            assert grid is not None
            fallback_leverage = _grid_leverage_for(grid)
        leverage = await self._leverage_rate(symbol, fallback_leverage)
        if direct is not None:
            direct = replace(direct, leverage=leverage)
        market_detail = await self._renew_stale_market(symbol)
        account = await self._trading.account()
        positions = await self._trading.positions()
        active_strategies = await self._strategies.list_strategies()
        atr = await self._market.atr(symbol, risk_config.atr_timeframe, risk_config.atr_period)
        price = await self._market.price(symbol)
        existing = sum(
            (_position_notional(item) for item in positions if item.symbol == symbol),
            Decimal("0"),
        )
        adjusted: dict[str, Any] = {}
        plan_stop: Decimal | None = None
        if mode is StrategyMode.DIRECT:
            assert direct is not None
            try:
                direct_plan = build_direct_plan(
                    strategy_id="agent-preflight",
                    symbol=symbol,
                    config=direct,
                    entry_price=price,
                    atr=atr,
                    atr_multiplier=risk_config.atr_multiplier,
                    atr_timeframe=risk_config.atr_timeframe,
                    atr_period=risk_config.atr_period,
                )
            except StrategyValidationError as exc:
                checks = [("stop_distance_cap", False)]
                reason = str(exc)
                decision = RiskDecision(False, reason, tuple(checks))
                await self._risk.record_strategy_preflight(
                    symbol=symbol,
                    position_side=(
                        direct.direction if direct.direction in {"long", "short"} else "long"
                    ),
                    decision=decision,
                    checks=checks,
                    plan={
                        "stop_loss_price": (
                            str(direct.stop_loss_price)
                            if direct.stop_loss_price is not None
                            else None
                        ),
                        "atr": str(atr),
                        "max_stop_atr_multiple": str(MAX_STOP_ATR_MULTIPLE),
                    },
                    stop_loss_price=direct.stop_loss_price,
                    details=market_detail or None,
                )
                return {
                    "approved": False,
                    "reason": reason,
                    "checks": dict(checks),
                    "mode": mode.value,
                    "symbol": symbol,
                    "plan": {
                        "stop_loss_price": (
                            str(direct.stop_loss_price)
                            if direct.stop_loss_price is not None
                            else None
                        ),
                        "atr": str(atr),
                        "max_stop_atr_multiple": str(MAX_STOP_ATR_MULTIPLE),
                    },
                    "limits": {},
                    "risk": risk_config.to_dict(),
                }
            plan_volume = direct_plan.volume
            plan_notional = direct_plan.notional
            request = OrderRequest(
                symbol=symbol,
                side=OrderSide.BUY if direct_plan.side == "buy" else OrderSide.SELL,
                volume=plan_volume,
                order_type=OrderType.MARKET,
                position_side=PositionSide(direct_plan.position_side),
                reduce_only=False,
                strategy_id="agent-preflight",
                leverage=direct_plan.leverage,
                notional=plan_notional,
                stop_loss_price=direct_plan.stop_loss_price,
                metadata=dict(direct_plan.metadata),
            )
            decision = await self._risk.evaluate(
                request,
                account=account,
                positions=positions,
                active_strategies=active_strategies,
            )
            checks = list(decision.checks)
            summary = {
                "notional": str(plan_notional),
                "volume": str(plan_volume),
                "stop_loss_price": str(direct_plan.stop_loss_price),
                "leverage": direct_plan.leverage,
            }
            plan_stop = direct_plan.stop_loss_price
        else:
            assert grid is not None
            contract_size = grid.contract_size
            grid_plan = calculate_grid(grid, reference_price=price, atr=atr)
            level = max(
                grid_plan.levels,
                key=lambda item: abs(item.price * item.volume * contract_size),
            )
            grid_both_sides = grid.grid_mode is GridMode.NEUTRAL
            required_margin = margin_requirement(
                grid_plan.levels,
                contract_size,
                leverage,
                both_sides=grid_both_sides,
            )
            request = OrderRequest(
                symbol=symbol,
                side=OrderSide.BUY if level.side == "buy" else OrderSide.SELL,
                volume=level.volume,
                order_type=OrderType.LIMIT,
                price=level.price,
                position_side=PositionSide(level.position_side),
                reduce_only=False,
                strategy_id="agent-preflight",
                leverage=leverage,
                notional=grid_plan.max_exposure,
                metadata={
                    "grid_order": True,
                    "grid_overall_stop_price": str(grid_plan.overall_stop_price),
                    "grid_required_margin": str(required_margin),
                },
            )
            decision = await self._risk.evaluate(
                request,
                account=account,
                positions=positions,
                active_strategies=active_strategies,
            )
            checks = list(decision.checks)
            exposure_ok = (
                grid_plan.max_exposure <= grid.max_position_amount
                and grid.max_position_amount <= risk_config.max_position_amount
            )
            margin_ok = account is not None and account.available >= required_margin
            checks.extend(
                [
                    ("grid_max_exposure", exposure_ok),
                    ("grid_available_margin", margin_ok),
                ]
            )
            if decision.approved and not exposure_ok:
                decision = type(decision)(
                    False,
                    f"网格整体敞口 {grid_plan.max_exposure} 超过单策略最大名义仓位 "
                    f"{risk_config.max_position_amount}",
                    tuple(checks),
                )
            elif decision.approved and not margin_ok:
                decision = type(decision)(
                    False,
                    f"可用保证金不足，无法承接网格整体敞口：需要 {amount_text(required_margin)}，"
                    f"可用 {amount_text(account.available) if account is not None else '未知'}",
                    tuple(checks),
                )
            summary = {
                "max_exposure": str(grid_plan.max_exposure),
                "level_count": len(grid_plan.levels),
                "overall_stop_price": str(grid_plan.overall_stop_price),
                "leverage": leverage,
                "required_margin": amount_text(required_margin),
                "both_sides": grid_both_sides,
            }
            plan_stop = grid_plan.overall_stop_price
        pos_by_symbol, strat_by_symbol = _occupied_maps(positions, active_strategies)
        existing_total = total_occupied_notional(pos_by_symbol, strat_by_symbol)
        if mode is StrategyMode.DIRECT:
            assert direct is not None
            leverage = direct.leverage
        available = account.available if account is not None else None
        limits = {
            "max_position_amount": amount_text(risk_config.max_position_amount),
            "max_total_position_amount": amount_text(risk_config.max_total_position_amount),
            "current_total_notional": amount_text(existing_total),
            "max_leverage": risk_config.max_leverage,
            "leverage": leverage,
            "max_margin": amount_text(
                margin_cap(
                    risk_config,
                    leverage,
                    existing_notional=existing,
                    existing_total_notional=existing_total,
                    available_margin=available,
                )
            ),
        }
        limits["max_margin_by_leverage"] = margins_by_leverage(
            risk_config,
            existing_notional=existing,
            existing_total_notional=existing_total,
            available_margin=available,
        )
        if mode is StrategyMode.DIRECT:
            assert direct is not None
            limits["min_margin"] = amount_text(
                direct.min_volume * price * direct.contract_size / Decimal(leverage)
            )
        summary.update({"leverage": leverage, "max_margin": limits["max_margin"]})
        if adjusted:
            summary["adjusted"] = adjusted
        await self._risk.record_strategy_preflight(
            symbol=symbol,
            position_side=request.position_side.value,
            decision=decision,
            checks=checks,
            plan=summary,
            stop_loss_price=plan_stop,
            details=market_detail or None,
        )
        result: dict[str, Any] = {
            "approved": decision.approved,
            "reason": decision.reason,
            "checks": dict(checks),
            "mode": mode.value,
            "symbol": symbol,
            "plan": summary,
            "limits": limits,
            "risk": risk_config.to_dict(),
        }
        if adjusted:
            result["adjusted"] = adjusted
        if market_detail:
            result["market"] = market_detail
        if not decision.approved and any(
            name == "market_freshness" and not ok for name, ok in checks
        ):
            result["retry_after_ms"] = _PREFLIGHT_RETRY_AFTER_MS
        return result

    async def calculate_atr(self, symbol: str, timeframe: str, period: int) -> dict[str, Any]:
        """计算 ATR。"""
        value = await self._market.atr(symbol, timeframe, period)
        return {"symbol": symbol, "timeframe": timeframe, "period": period, "atr": str(value)}

    async def calculate_grid(self, symbol: str, **params: Any) -> dict[str, Any]:
        """计算网格参数；面值与步长取自交易所合约规则。"""
        risk_config = await self._risk.config_for(symbol)
        rule = await self._contract_rule(symbol)
        atr = await self._market.atr(symbol, risk_config.atr_timeframe, risk_config.atr_period)
        price = await self._market.price(symbol)
        price_tick = _contract_value(
            rule, "price_tick", _decimal(params.get("price_tick"), Decimal("0.01"))
        )
        stop_atr_multiplier = _decimal(
            params.get("stop_atr_multiplier"), risk_config.atr_multiplier
        )
        requested_lower = decimal_or_none(params.get("lower_price"))
        requested_upper = decimal_or_none(params.get("upper_price"))
        if requested_lower is None or requested_upper is None:
            if atr <= 0:
                raise StrategyValidationError(
                    "行情 ATR 无效，无法推导建议网格区间，请显式传入 lower_price 与 upper_price"
                )
            lower_price, upper_price = _suggest_grid_band(
                price=price,
                atr=atr,
                multiplier=stop_atr_multiplier,
                price_tick=price_tick,
            )
            band_source = "derived"
        else:
            lower_price, upper_price = requested_lower, requested_upper
            band_source = "requested"
        contract_size = _contract_value(
            rule, "contract_size", _decimal(params.get("contract_size"), Decimal("1"))
        )
        grid_mode = GridMode(str(params.get("grid_mode") or "NEUTRAL").upper())
        grid_count = int(params.get("grid_count") or 10)
        max_position_amount = _decimal(
            params.get("max_position_amount"), risk_config.max_position_amount
        )
        unit_config = GridConfig(
            grid_mode=grid_mode,
            lower_price=lower_price,
            upper_price=upper_price,
            grid_count=grid_count,
            quantity_per_grid=Decimal("1"),
            contract_size=contract_size,
            price_tick=price_tick,
            stop_atr_multiplier=stop_atr_multiplier,
            max_position_amount=_UNIT_PLAN_BUDGET,
        )
        unit_plan = calculate_grid(unit_config, reference_price=price, atr=atr)
        positions = await self._trading.positions()
        active_strategies = await self._strategies.list_strategies()
        pos_by_symbol, strat_by_symbol = _occupied_maps(positions, active_strategies)
        existing_symbol = pos_by_symbol.get(symbol, Decimal("0"))
        existing_total = total_occupied_notional(pos_by_symbol, strat_by_symbol)
        max_position_cap = min(max_position_amount, risk_config.max_position_amount)
        remaining_symbol = max(max_position_cap - existing_symbol, Decimal("0"))
        remaining_total = max(
            risk_config.max_total_position_amount - existing_total,
            Decimal("0"),
        )
        suggested_quantity = _suggest_grid_quantity(
            max_position_amount=min(remaining_symbol, remaining_total),
            unit_exposure=unit_plan.max_exposure,
        )
        config = GridConfig(
            grid_mode=grid_mode,
            lower_price=lower_price,
            upper_price=upper_price,
            grid_count=grid_count,
            quantity_per_grid=_decimal(params.get("quantity_per_grid"), Decimal("1")),
            contract_size=contract_size,
            price_tick=price_tick,
            stop_atr_multiplier=stop_atr_multiplier,
            max_position_amount=max_position_amount,
        )
        plan = calculate_grid(config, reference_price=price, atr=atr)
        leverage = await self._leverage_rate(symbol, _grid_leverage_for(config))
        level_notional = max(
            (abs(level.price * level.volume * config.contract_size) for level in plan.levels),
            default=Decimal("0"),
        )
        both_sides = config.grid_mode is GridMode.NEUTRAL
        if both_sides:
            both_side_exposure = sum(
                (abs(level.price * level.volume * config.contract_size) for level in plan.levels),
                Decimal("0"),
            )
        else:
            both_side_exposure = plan.max_exposure
        required_margin = margin_requirement(
            plan.levels,
            config.contract_size,
            leverage,
            both_sides=both_sides,
        )
        return {
            "symbol": symbol,
            "grid_mode": config.grid_mode.value,
            "reference_price": str(plan.reference_price),
            "lower_price": str(config.lower_price),
            "upper_price": str(config.upper_price),
            "grid_count": config.grid_count,
            "quantity_per_grid": str(config.quantity_per_grid),
            "suggested_quantity_per_grid": str(suggested_quantity),
            "max_position_amount": str(max_position_cap),
            "max_total_position_amount": str(risk_config.max_total_position_amount),
            "band_source": band_source,
            "spacing": str(plan.spacing),
            "overall_stop_price": str(plan.overall_stop_price),
            "max_exposure": str(plan.max_exposure),
            "both_side_exposure": str(both_side_exposure),
            "required_margin": str(required_margin),
            "level_notional": str(level_notional),
            "contract_size": str(config.contract_size),
            "price_tick": str(config.price_tick),
            "leverage": leverage,
            "levels": [
                {
                    "index": level.index,
                    "price": str(level.price),
                    "side": level.side,
                    "volume": str(level.volume),
                    "take_profit_price": str(level.take_profit_price),
                }
                for level in plan.levels
            ],
        }


__all__ = ["TradingAccountPreflightMixin"]
