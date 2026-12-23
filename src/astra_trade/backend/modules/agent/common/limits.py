"""Agent 风控上限计算与金额/数量收敛。

把 RiskConfig 的名义金额上限换算成 Agent 可直接使用的保证金上限表，
并在决策执行前自动收敛超限的金额与数量。
"""

from __future__ import annotations

import contextlib
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from typing import Any

import structlog

from astra_trade.backend.modules.agent.auto.common import AgentAction, AgentDecision
from astra_trade.common.domain.risk import (
    RiskConfig,
    amount_text,
    margin_cap,
    margins_by_leverage,
    total_occupied_notional,
)

logger = structlog.get_logger(__name__)


_MONEY_CHECKS = frozenset({"max_position_amount", "max_total_position_amount", "available_margin"})
# 反向研判前必须确认原策略已真正结束；这些状态视为仍在占用该交易对。
_ACTIVE_STRATEGY_STATUSES = frozenset(
    {"running", "starting", "pending_entry", "stopping", "paused"}
)
# 仅用于让 calculate_grid 预估完整计划，不参与风控；真实预算由预检校验。
_GRID_PLAN_BUDGET = Decimal("1000000000")
_GRID_DEFAULT_LEVERAGE = Decimal("3")
# 上调每格张数时的硬上限，避免单格张数被推到离谱量级。
_GRID_MAX_QUANTITY = Decimal("10000")


def _agent_idempotency_key(prefix: str, execution_id: str, decision_id: str) -> str:
    """构造 Agent 创建策略的幂等键。

    带上决策 ID，保证同一轮运行里若出现多次开仓决策，各自的幂等键互不冲突，
    不会因为键相同而静默复用上一条策略。

    Args:
        prefix: 幂等键前缀，区分常规开仓与反向开仓。
        execution_id: 所属运行 ID。
        decision_id: 所属决策 ID；为空时退化为仅运行 ID。

    Returns:
        形如 ``agent_reverse_<execution_id>_<decision_id>`` 的幂等键。
    """
    return "_".join(part for part in (prefix, execution_id, decision_id) if part)


def _reverse_rejection(
    decision: AgentDecision,
    *,
    symbol: str,
    expected: str,
    min_confidence: Decimal,
) -> str:
    """校验反向研判结果是否允许执行，返回拒绝原因；允许执行时返回空串。

    Args:
        decision: 反向研判产出的决策。
        symbol: 必须匹配的交易对。
        expected: 允许的反向方向。
        min_confidence: 风控要求的最低置信度。

    Returns:
        拒绝原因；通过全部校验时为空串。
    """
    if decision.action is not AgentAction.OPEN_DIRECT:
        if decision.action is AgentAction.HOLD:
            return "反向研判选择观望，不反手"
        return f"反向研判未给出开仓决策（{decision.action.value}）"
    if str(decision.symbol or "").strip().upper() != symbol:
        return f"反向研判交易对不一致: {decision.symbol}"
    direction = str(decision.direction or "").strip().lower()
    if direction != expected:
        return f"反向研判方向 {direction or '未知'} 不是反向（应为 {expected}）"
    confidence = _decimal_or_none(decision.confidence) or Decimal("0")
    if confidence < min_confidence:
        return f"反向研判置信度 {confidence} 低于风控阈值 {min_confidence}"
    return ""


def _clamp_direct_amount(params: dict[str, object], preflight: Mapping[str, Any]) -> Decimal | None:
    """预检只因金额类上限失败时，把保证金收敛到风控允许的最大值。

    Args:
        params: 最近一次提交给预检的策略参数，会就地更新 ``amount``。
        preflight: 预检返回结果。

    Returns:
        收敛后的保证金；无需收敛或额度不足以满足最小下单量时返回 None。
    """
    checks = preflight.get("checks")
    if not isinstance(checks, Mapping):
        return None
    failed = {str(name) for name, ok in checks.items() if ok is False}
    if not failed or not failed <= _MONEY_CHECKS:
        return None
    limits = preflight.get("limits")
    if not isinstance(limits, Mapping):
        return None
    cap = _decimal_or_none(limits.get("max_margin"))
    if cap is None or cap <= 0:
        return None
    minimum = _decimal_or_none(limits.get("min_margin"))
    # 额度只够一笔最小下单时不再收敛：金额按 8 位小数取整后可能差一点
    # 不足一张合约，反而会触发「低于最小下单量」。
    if minimum is not None and cap <= minimum:
        return None
    current = _decimal_or_none(params.get("amount"))
    if current is not None and cap >= current:
        return None
    adjusted = cap.quantize(Decimal("0.00000001"), rounding=ROUND_DOWN)
    if adjusted <= 0:
        return None
    params["amount"] = float(adjusted)
    return adjusted


def _apply_adjusted_params(params: dict[str, object], preflight: Mapping[str, Any]) -> None:
    """把预检返回的降额参数写回策略参数。

    Args:
        params: 即将提交给创建策略的参数，会就地更新。
        preflight: 预检返回结果。
    """
    adjusted = preflight.get("adjusted")
    if not isinstance(adjusted, Mapping):
        return
    for key in ("amount", "quantity_per_grid"):
        value = adjusted.get(key)
        if value is not None:
            params[key] = value


def _margin_hint(preflight: Mapping[str, Any]) -> str:
    """把预检返回的额度上限整理成可读提示。"""
    limits = preflight.get("limits")
    if not isinstance(limits, Mapping):
        return ""
    cap = limits.get("max_margin")
    return f"（当前杠杆下最大可用保证金约 {cap} USDT）" if cap is not None else ""


def _to_bool(value: object) -> bool:
    """把外部开关值转换为布尔；字符串按常见真值解析。"""
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _decimal_or_none(value: object) -> Decimal | None:
    """把外部数值转换为 Decimal；非法值返回 None。"""
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None


def _position_notional(item: Mapping[str, Any]) -> Decimal:
    """取单条持仓的名义金额，与 Worker 风控口径保持一致。

    优先用交易所口径的 ``notional``，其次用 ``initial_margin × leverage``
    反推，两者都缺失时才退回 ``volume × 价格``。

    ``volume`` 是「张数」，必须再乘合约面值 ``contract_size`` 才是名义金额；
    只有最后一步拿不到面值，是明确的降级路径，调用方应尽量提供前两个字段。
    """
    notional = _decimal_or_none(item.get("notional"))
    if notional is not None and notional > 0:
        return abs(notional)
    initial_margin = _decimal_or_none(item.get("initial_margin"))
    leverage = _decimal_or_none(item.get("leverage"))
    if initial_margin is not None and initial_margin > 0 and leverage is not None and leverage > 0:
        return abs(initial_margin * leverage)
    volume = _decimal_or_none(item.get("volume")) or Decimal("0")
    price = _decimal_or_none(item.get("mark_price") or item.get("entry_price")) or Decimal("0")
    contract_size = _decimal_or_none(item.get("contract_size"))
    if contract_size is not None and contract_size > 0:
        return abs(volume * price * contract_size)
    return abs(volume * price)


def _strategy_dict_notional(item: Mapping[str, Any]) -> Decimal:
    """估算字典形态策略占用的名义额度，优先读取 Worker 提供的 ``notional``。"""
    for key in ("notional", "max_position_amount", "budget"):
        val = _decimal_or_none(item.get(key))
        if val is not None and val > 0:
            return abs(val)
    return Decimal("0")


def _occupied_by_symbol(
    positions: list[dict[str, Any]],
    strategies: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Decimal], dict[str, Decimal], Decimal]:
    """按交易对汇总持仓与在运行策略名义占用，返回 ``(持仓表, 策略表, 总占用)``。"""
    existing_by_symbol: dict[str, Decimal] = {}
    for item in positions:
        symbol = str(item.get("symbol") or "").strip().upper()
        # 必须按名义金额累加：volume 是张数，直接乘价格会漏掉合约面值，
        # 在 BTC/ETH 这类 contract_size < 1 的币种上把已有持仓放大上百倍，
        # 使剩余仓位额度变成负数、每一档保证金上限都被算成 0。
        existing_by_symbol[symbol] = existing_by_symbol.get(
            symbol, Decimal("0")
        ) + _position_notional(item)
    strategy_by_symbol: dict[str, Decimal] = {}
    for strat in strategies or ():
        if str(strat.get("status") or "").strip().lower() not in _ACTIVE_STRATEGY_STATUSES:
            continue
        symbol = str(strat.get("symbol") or "").strip().upper()
        if not symbol:
            continue
        strategy_by_symbol[symbol] = strategy_by_symbol.get(
            symbol, Decimal("0")
        ) + _strategy_dict_notional(strat)
    total = total_occupied_notional(existing_by_symbol, strategy_by_symbol)
    return existing_by_symbol, strategy_by_symbol, total


def _margin_limits_context(
    risk_config: Mapping[str, Any],
    positions: list[dict[str, Any]],
    account: dict[str, Any],
    symbols: list[str],
    strategies: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """把风控名义上限换算成 Agent 可直接使用的保证金上限与建议金额。"""
    if not risk_config:
        return {}
    try:
        config = RiskConfig.from_mapping(risk_config)
    except Exception as exc:
        logger.warning("agent.risk_limits_unavailable", error=str(exc))
        return {}
    scoped = [str(symbol).strip().upper() for symbol in symbols if str(symbol).strip()]
    overrides = risk_config.get("symbol_overrides")
    overrides = overrides if isinstance(overrides, Mapping) else {}
    existing_by_symbol, _strategy_by_symbol, existing_total = _occupied_by_symbol(
        positions, strategies
    )
    available = _decimal_or_none(account.get("available")) if account else None
    if available is not None and available <= 0:
        # 账户快照未刷新时后端会返回 0；上下文不据此封死额度，
        # 真正下单前 Worker 会刷新账户并由预检重新计算。
        available = None
    default_limits = _leverage_limits(
        config,
        existing_notional=Decimal("0"),
        existing_total_notional=existing_total,
        available_margin=available,
    )
    by_symbol: dict[str, Any] = {}
    for symbol in scoped:
        symbol_config = _config_with_override(config, overrides.get(symbol))
        by_symbol[symbol] = _leverage_limits(
            symbol_config,
            existing_notional=existing_by_symbol.get(symbol, Decimal("0")),
            existing_total_notional=existing_total,
            available_margin=available,
        )
    return {
        **default_limits,
        "by_symbol": by_symbol,
        "max_total_position_amount": amount_text(config.max_total_position_amount),
        "current_total_notional": amount_text(existing_total),
        "note": (
            "amount 是保证金；名义金额 = amount × leverage；"
            "单币种持仓合计必须 ≤ max_position_amount（单策略最大名义仓位），"
            "所有币种持仓名义合计必须 ≤ max_total_position_amount（总名义额度）。"
            "先定 leverage，再从 by_symbol[symbol].max_margin_by_leverage[str(leverage)]"
            "（缺失时用本级 max_margin_by_leverage）取上限 M，amount 不得超过 M；"
            "suggested_leverage 取风控 max_leverage，"
            "suggested_amount 是按该杠杆算出的建议保证金。"
        ),
    }


def _leverage_limits(
    config: RiskConfig,
    *,
    existing_notional: Decimal,
    existing_total_notional: Decimal,
    available_margin: Decimal | None,
) -> dict[str, Any]:
    """把单个风控配置换算成保证金上限与建议金额。

    建议杠杆取风控 ``max_leverage``：单笔名义上限固定时，杠杆越高所需保证金越少。

    Args:
        config: 当前账户或币种覆盖后的风控配置。
        existing_notional: 同一交易对已有持仓的名义金额。
        existing_total_notional: 账户下全部持仓的名义金额合计。
        available_margin: 账户可用保证金；为空时不做约束。

    Returns:
        建议杠杆、建议保证金与各档位保证金上限。
    """
    suggested = config.max_leverage
    return {
        "suggested_leverage": suggested,
        "suggested_amount": amount_text(
            margin_cap(
                config,
                suggested,
                existing_notional=existing_notional,
                existing_total_notional=existing_total_notional,
                available_margin=available_margin,
            )
        ),
        "max_margin_by_leverage": margins_by_leverage(
            config,
            existing_notional=existing_notional,
            existing_total_notional=existing_total_notional,
            available_margin=available_margin,
        ),
    }


def _config_with_override(base: RiskConfig, override: object) -> RiskConfig:
    """把按币种覆盖叠加到账户默认风控上；非法覆盖回退默认配置。"""
    if not isinstance(override, Mapping) or not override:
        return base
    data = base.to_dict()
    for key in ("max_position_amount", "take_profit", "atr_multiplier"):
        if override.get(key) is not None:
            data[key] = override[key]
    if override.get("atr_period") is not None:
        with contextlib.suppress(TypeError, ValueError):
            data["atr_period"] = int(str(override["atr_period"]))
    for key in ("atr_timeframe", "take_profit_mode"):
        if override.get(key):
            data[key] = str(override[key])
    try:
        return RiskConfig.from_mapping(data)
    except Exception:
        return base


@dataclass(frozen=True, slots=True)
class RiskSizingResult:
    """以损定仓计算结果。"""

    approved: bool
    volume: Decimal = Decimal("0")
    amount: Decimal = Decimal("0")
    notional: Decimal = Decimal("0")
    leverage: int = 3
    min_lot_clamped: bool = False
    reject_code: str = ""
    reason: str = ""


def compute_risk_position_size(
    *,
    equity: Decimal,
    available: Decimal,
    entry_price: Decimal,
    stop_price: Decimal,
    contract_size: Decimal,
    min_volume: Decimal,
    leverage: int,
    max_position_amount: Decimal,
    remaining_total_notional: Decimal,
    risk_per_trade_pct: Decimal | None = Decimal("0.01"),
    size_factor: Decimal = Decimal("1.0"),
    fee_rate: Decimal = Decimal("0.0006"),
    min_lot_risk_cap_multiple: Decimal = Decimal("1.5"),
) -> RiskSizingResult:
    """按单笔固定风险预算反算合约张数与保证金，并受最小张数风险上限与风控名义额度收敛。"""
    if equity <= 0 or entry_price <= 0 or stop_price <= 0 or contract_size <= 0 or min_volume <= 0:
        return RiskSizingResult(
            approved=False, reject_code="INVALID_PARAMS", reason="账户净值或合约规格非法"
        )
    stop_dist = abs(entry_price - stop_price)
    if stop_dist <= 0:
        return RiskSizingResult(
            approved=False, reject_code="INVALID_STOP", reason="止损距离必须大于 0"
        )

    factor = max(Decimal("0.25"), min(Decimal("1.0"), size_factor))
    step = min_volume
    per_lot_notional = entry_price * contract_size
    min_lot_clamped = False

    notional_cap = min(max_position_amount, max(Decimal("0"), remaining_total_notional))
    lev = max(1, int(leverage))
    avail_notional_cap = max(Decimal("0"), available) * Decimal("0.90") * Decimal(lev)
    effective_notional_cap = min(notional_cap, avail_notional_cap)
    cap_units = (effective_notional_cap / (per_lot_notional * step)).to_integral_value(
        rounding=ROUND_DOWN
    )
    v_cap = cap_units * step

    if risk_per_trade_pct is None:
        # 名义上限模式（方案 1）：与 check_strategy_risk 保持同一口径，仅按 size_factor 缩仓。
        scaled_cap = min(notional_cap * factor, avail_notional_cap)
        scaled_units = (scaled_cap / (per_lot_notional * step)).to_integral_value(
            rounding=ROUND_DOWN
        )
        final_vol = scaled_units * step
    else:
        base_risk_budget = equity * risk_per_trade_pct
        risk_budget = base_risk_budget * factor
        round_trip_cost = fee_rate * Decimal("2")
        loss_per_contract = (stop_dist + entry_price * round_trip_cost) * contract_size
        if loss_per_contract <= 0:
            return RiskSizingResult(
                approved=False, reject_code="INVALID_STOP", reason="单张止损额非法"
            )
        raw_units = (risk_budget / (loss_per_contract * step)).to_integral_value(
            rounding=ROUND_DOWN
        )
        v_risk = raw_units * step
        if v_risk < min_volume:
            min_lot_loss = min_volume * loss_per_contract
            cap = base_risk_budget * min_lot_risk_cap_multiple
            if min_lot_loss <= cap:
                v_risk = min_volume
                min_lot_clamped = True
            else:
                return RiskSizingResult(
                    approved=False,
                    reject_code="G12_MIN_LOT_RISK",
                    reason=f"最小张数止损额 {min_lot_loss:.4f} USDT 超过风险上限 {cap:.4f} USDT",
                )
        final_vol = min(v_risk, v_cap)
    if final_vol < min_volume:
        return RiskSizingResult(
            approved=False,
            reject_code="INSUFFICIENT_MARGIN",
            reason="剩余风控额度或可用保证金不足以开立最小张数",
        )

    final_notional = final_vol * per_lot_notional
    margin_amount = (final_notional / Decimal(lev)).quantize(Decimal("0.0001"), rounding=ROUND_DOWN)
    return RiskSizingResult(
        approved=True,
        volume=final_vol,
        amount=max(margin_amount, Decimal("0.0001")),
        notional=final_notional,
        leverage=lev,
        min_lot_clamped=min_lot_clamped,
    )


def _agent_monitored(item: Mapping[str, object]) -> bool:
    """判断策略是否纳入 Agent 监控。

    Worker 新版本会显式返回 ``agent_monitored``；兼容旧版 Worker 时，
    回退到策略止盈模式判断，``NONE`` 只能由人工策略使用且不纳入监控。
    """
    explicit = item.get("agent_monitored")
    if isinstance(explicit, bool):
        return explicit
    config = item.get("direct") or item.get("grid") or {}
    if isinstance(config, Mapping):
        mode = str(config.get("take_profit_mode") or "").upper()
        if mode:
            return mode != "NONE"
    mode = str(item.get("take_profit_mode") or "").upper()
    return bool(mode) and mode != "NONE"


__all__ = []
