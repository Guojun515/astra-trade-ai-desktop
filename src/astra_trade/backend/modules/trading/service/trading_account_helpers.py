"""``TradingAccountService`` 共用计算与序列化辅助函数。"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import ROUND_DOWN, Decimal
from typing import Any

from astra_trade.backend.modules.trading.common import _strategy_notional
from astra_trade.backend.modules.trading.engine.grid import round_to_tick
from astra_trade.common.domain.risk import TakeProfitMode
from astra_trade.common.domain.strategy import (
    DirectConfig,
    GridConfig,
    GridMode,
    StrategyMode,
    StrategySource,
    StrategyStatus,
)
from astra_trade.common.domain.trading import PositionSnapshot


def _decimal(value: Any, default: Decimal | None = None) -> Decimal:
    """把参数转换为 Decimal。"""
    if value is None:
        if default is None:
            raise ValueError("缺少数字参数")
        return default
    return Decimal(str(value))


def _contract_value(rule: Mapping[str, Any], key: str, default: Decimal) -> Decimal:
    """优先读取交易所合约规则，缺失时使用调用方提供的兜底值。"""
    value = rule.get(key)
    if value is None or value == "":
        return default
    return _decimal(value)


def _suggest_grid_band(
    *, price: Decimal, atr: Decimal, multiplier: Decimal, price_tick: Decimal
) -> tuple[Decimal, Decimal]:
    """按当前价 ± ``multiplier``×ATR 给出建议网格区间（对齐价格步长）。"""
    distance = atr * multiplier if multiplier > 0 else atr
    lower = round_to_tick(price - distance, price_tick)
    upper = round_to_tick(price + distance, price_tick, up=True)
    # 剧烈波动时 price - N×ATR 可能贴零甚至为负，下限兜底到当前价的一半。
    if lower <= 0 or lower >= price:
        lower = round_to_tick(price / Decimal("2"), price_tick, up=True)
    if upper <= price or upper <= lower:
        upper = round_to_tick(price + distance, price_tick, up=True)
    return lower, upper


def _suggest_grid_quantity(
    *,
    max_position_amount: Decimal,
    unit_exposure: Decimal,
) -> Decimal:
    """按单策略最大名义仓位反算每格建议张数。"""
    if unit_exposure <= 0 or max_position_amount <= 0:
        return Decimal("1")
    cap = (max_position_amount / unit_exposure).to_integral_value(rounding=ROUND_DOWN)
    return max(cap, Decimal("1"))


def _strategy_configs(
    params: Mapping[str, Any], rule: Mapping[str, Any], risk_config: Any
) -> tuple[StrategyMode, str, DirectConfig | None, GridConfig | None]:
    """按交易所合约规则构建策略配置，供创建与预检共用。"""
    mode = StrategyMode(str(params.get("mode") or "DIRECT").upper())
    symbol = str(params.get("symbol") or "BTC-USDT").upper()
    contract_size = _contract_value(
        rule, "contract_size", _decimal(params.get("contract_size"), Decimal("1"))
    )
    price_tick = _contract_value(
        rule, "price_tick", _decimal(params.get("price_tick"), Decimal("0.01"))
    )
    min_volume = _contract_value(
        rule, "min_volume", _decimal(params.get("min_volume"), Decimal("1"))
    )
    source = StrategySource(str(params.get("source") or StrategySource.MANUAL.value).upper())
    if source is StrategySource.AGENT:
        take_profit_mode = risk_config.take_profit_mode
        take_profit_distance = (
            risk_config.take_profit
            if risk_config.take_profit_mode is TakeProfitMode.MANUAL
            else None
        )
    else:
        take_profit_mode = TakeProfitMode(str(params.get("take_profit_mode") or "NONE"))
        take_profit_distance = (
            _decimal(params["take_profit_distance"])
            if params.get("take_profit_distance") is not None
            else None
        )
    if mode is StrategyMode.DIRECT:
        return (
            mode,
            symbol,
            DirectConfig(
                direction=str(params.get("direction") or "long"),
                amount=_decimal(params.get("amount"), Decimal("100")),
                leverage=int(params.get("leverage") or 3),
                contract_size=contract_size,
                take_profit_mode=take_profit_mode,
                take_profit_distance=take_profit_distance,
                price_tick=price_tick,
                min_volume=min_volume,
                entry_type=str(params.get("entry_type") or "market"),
                entry_price=(
                    _decimal(params["entry_price"])
                    if params.get("entry_price") is not None
                    else None
                ),
                stop_loss_price=(
                    _decimal(params["stop_loss_price"])
                    if params.get("stop_loss_price") is not None
                    else None
                ),
                target1_price=(
                    _decimal(params["target1_price"])
                    if params.get("target1_price") is not None
                    else None
                ),
                target2_price=(
                    _decimal(params["target2_price"])
                    if params.get("target2_price") is not None
                    else None
                ),
                expire_at_ms=(
                    int(params["expire_at_ms"]) if params.get("expire_at_ms") is not None else None
                ),
                entry_drift_ceiling=(
                    _decimal(params["entry_drift_ceiling"])
                    if params.get("entry_drift_ceiling") is not None
                    else None
                ),
                signal_id=str(params["signal_id"]) if params.get("signal_id") else None,
            ),
            None,
        )
    return (
        mode,
        symbol,
        None,
        GridConfig(
            grid_mode=GridMode(str(params.get("grid_mode") or "NEUTRAL").upper()),
            lower_price=_decimal(params.get("lower_price")),
            upper_price=_decimal(params.get("upper_price")),
            grid_count=int(params.get("grid_count") or 10),
            quantity_per_grid=_decimal(params.get("quantity_per_grid"), Decimal("1")),
            contract_size=contract_size,
            price_tick=price_tick,
            take_profit_mode=take_profit_mode,
            take_profit_distance=take_profit_distance,
            stop_atr_multiplier=_decimal(
                params.get("stop_atr_multiplier"), risk_config.atr_multiplier
            ),
            max_position_amount=_decimal(
                params.get("max_position_amount"), risk_config.max_position_amount
            ),
        ),
    )


def _grid_leverage_for(config: GridConfig) -> int:
    """网格默认杠杆；最终订单仍由 Trading Engine 再次校验。"""
    return 3


def _position_notional(position: PositionSnapshot) -> Decimal:
    """估算已有持仓名义金额，与风控检查使用同一口径。"""
    if position.notional > 0:
        return abs(position.notional)
    if position.initial_margin > 0 and position.leverage > 0:
        return abs(position.initial_margin * Decimal(position.leverage))
    price = position.mark_price or position.entry_price
    return abs(price * position.volume)


def _take_profit_params(
    params: Mapping[str, Any],
    current: DirectConfig | GridConfig,
    *,
    source: StrategySource,
    risk_config: Any,
) -> tuple[TakeProfitMode, Decimal | None]:
    """解析止盈参数；Agent 策略始终继承风控管理模式。"""
    if source is StrategySource.AGENT:
        return (
            risk_config.take_profit_mode,
            risk_config.take_profit
            if risk_config.take_profit_mode is TakeProfitMode.MANUAL
            else None,
        )
    mode = TakeProfitMode(
        str(params.get("take_profit_mode") or current.take_profit_mode.value).upper()
    )
    raw_distance = params.get("take_profit_distance")
    if raw_distance is None:
        distance = current.take_profit_distance if current.take_profit_mode is mode else None
    elif raw_distance == "":
        distance = None
    else:
        distance = _decimal(raw_distance)
    return mode, distance


def _strategy_health(strategy: Any, *, engine_loaded: bool | None = None) -> str:
    """返回策略可观测健康状态，区分数据库状态与引擎实际状态。"""
    if strategy.status is StrategyStatus.ERROR:
        return "error"
    if engine_loaded is False:
        return "unavailable"
    return "healthy"


def _strategy_dict(strategy: Any) -> dict[str, Any]:
    """把策略对象转换为工具返回值。"""
    return {
        "strategy_id": strategy.strategy_id,
        "name": strategy.name,
        "source": strategy.source.value,
        "source_execution_id": strategy.source_execution_id,
        "source_decision_id": strategy.source_decision_id,
        "agent_monitored": strategy.agent_monitored,
        "symbol": strategy.symbol,
        "mode": strategy.mode.value,
        "status": strategy.status.value,
        "budget": str(strategy.budget),
        "notional": str(_strategy_notional(strategy)),
        "error": strategy.error,
    }


__all__ = [
    "_contract_value",
    "_decimal",
    "_grid_leverage_for",
    "_position_notional",
    "_strategy_configs",
    "_strategy_dict",
    "_strategy_health",
    "_suggest_grid_band",
    "_suggest_grid_quantity",
    "_take_profit_params",
]
