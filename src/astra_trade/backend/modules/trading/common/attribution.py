"""策略离场归因字段（exit_cause / mfe_r / mae_r）计算与 MFE/MAE 跟踪。

所有策略退出路径（止盈止损监控、手动平仓、AI 提前退出、策略停止、网格退出）
统一复用本模块，保证写入 ``strategy_execution.payload_json`` 的离场事件
始终带有标准化的 ``exit_cause``、``mfe_r``、``mae_r`` 等字段。
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from astra_trade.common.domain.risk import StopProtection
from astra_trade.common.domain.trading import FillSnapshot
from astra_trade.common.utils.money import clean_decimal
from astra_trade.common.utils.time import utc_now_ms

_QUANT = Decimal("0.0001")

_EXCURSION_KEYS: tuple[str, ...] = (
    "mfe_atr",
    "mae_atr",
    "mfe_r",
    "mae_r",
    "mfe_price",
    "mae_price",
    "mfe_at_ms",
    "mae_at_ms",
)


def _moved_past_entry(protection: StopProtection) -> bool:
    """止损价是否已被推至开仓价之上（多单）或之下（空单），即移动止损/保本。"""
    if protection.entry_price <= 0:
        return False
    if protection.position_side == "long":
        return protection.stop_loss_price >= protection.entry_price
    if protection.position_side == "short":
        return protection.stop_loss_price <= protection.entry_price
    return False


def classify_exit_cause(
    reason: str,
    *,
    protection: StopProtection | None = None,
    trailing_tightened: bool = False,
) -> str:
    """把各类退出原因归一化为标准 ``exit_cause`` 枚举。"""
    raw = str(reason or "").strip()
    lower = raw.lower()
    if not lower:
        return "unknown"
    if lower.startswith("early_stop:") or lower.startswith("early_exit:"):
        return "agent_early_stop"
    if lower.startswith("take_profit"):
        return "take_profit"
    if lower.startswith("trailing_stop"):
        return "trailing_stop"
    if (
        lower == "stop_loss"
        or lower.startswith("stop_loss")
        or lower.startswith("grid_overall_stop")
    ):
        if protection is not None and (trailing_tightened or _moved_past_entry(protection)):
            return "trailing_stop"
        if trailing_tightened:
            return "trailing_stop"
        return "stop_loss"
    if lower.startswith("entry_"):
        return lower
    if lower in {
        "manual",
        "manual_ui",
        "manual_close",
        "manual_stop",
        "close:manual_ui",
        "close:manual",
        "stop:manual",
    }:
        return "manual"
    if lower.startswith("close:"):
        return classify_exit_cause(
            lower[len("close:") :],
            protection=protection,
            trailing_tightened=trailing_tightened,
        )
    if lower.startswith("stop:"):
        return classify_exit_cause(
            lower[len("stop:") :],
            protection=protection,
            trailing_tightened=trailing_tightened,
        )
    if "agent" in lower:
        if "exit" in lower or "early" in lower:
            return "agent_early_stop"
        if "close" in lower:
            return "agent_close"
        if "stop" in lower:
            return "agent_stop"
    return raw


class ExcursionTracker:
    """持仓期间 MFE/MAE 极值跟踪（按保护单 ID 记录，止盈止损监控与策略引擎共享）。"""

    def __init__(self) -> None:
        """初始化空的极值记录表。"""
        self._records: dict[str, dict[str, Any]] = {}

    @property
    def records(self) -> dict[str, dict[str, Any]]:
        """内部记录表（兼容旧代码直接读取 ``_excursions``）。"""
        return self._records

    def get(self, protection_id: str) -> dict[str, Any] | None:
        """读取指定保护单的极值记录。"""
        if not protection_id:
            return None
        return self._records.get(protection_id)

    def discard(self, protection_id: str) -> None:
        """移除已结束持仓的极值记录。"""
        self._records.pop(protection_id, None)

    def restore(self, protection: StopProtection) -> None:
        """从保护单扩展元数据恢复 MFE/MAE 极值记录（仅在内存中尚未存在时恢复）。"""
        if protection.protection_id in self._records or not protection.excursion:
            return
        raw = protection.excursion
        try:
            mfe_price = Decimal(str(raw["mfe_price"]))
            mae_price = Decimal(str(raw["mae_price"]))
        except (KeyError, TypeError, ValueError):
            return
        is_long = protection.position_side == "long"
        init_stop = (
            protection.initial_stop_loss_price
            if protection.initial_stop_loss_price is not None
            else protection.stop_loss_price
        )
        init_risk = abs(protection.entry_price - init_stop)
        atr = protection.atr
        mfe_fav = (
            mfe_price - protection.entry_price if is_long else protection.entry_price - mfe_price
        )
        raw_mae_adv = (
            protection.entry_price - mae_price if is_long else mae_price - protection.entry_price
        )
        mae_adv = max(Decimal("0"), raw_mae_adv)
        eff_mae_price = mae_price if raw_mae_adv > 0 else protection.entry_price
        self._records[protection.protection_id] = {
            "mfe_price": mfe_price,
            "mfe_fav": mfe_fav,
            "mfe_atr": mfe_fav / atr if atr > 0 else None,
            "mfe_r": mfe_fav / init_risk if init_risk > 0 else None,
            "mfe_at_ms": raw.get("mfe_at_ms"),
            "mae_price": eff_mae_price,
            "mae_adv": mae_adv,
            "mae_atr": mae_adv / atr if atr > 0 else None,
            "mae_r": mae_adv / init_risk if init_risk > 0 else None,
            "mae_at_ms": raw.get("mae_at_ms"),
        }

    def serialize(self, protection_id: str) -> dict[str, Any] | None:
        """序列化指定保护单的 MFE/MAE 极值供持久化。"""
        rec = self._records.get(protection_id)
        if rec is None:
            return None
        return {
            "mfe_price": str(rec["mfe_price"]),
            "mfe_at_ms": rec.get("mfe_at_ms"),
            "mae_price": str(rec["mae_price"]),
            "mae_at_ms": rec.get("mae_at_ms"),
        }

    def update(
        self,
        protection: StopProtection,
        price: Decimal,
        *,
        now_ms: int | None = None,
    ) -> dict[str, Any] | None:
        """按最新价格累计最大顺向/逆向波动（MFE/MAE，以 ATR 与初始风险 R 表示）。"""
        if protection.entry_price <= 0:
            return None
        ts = utc_now_ms() if now_ms is None else int(now_ms)
        is_long = protection.position_side == "long"
        fav = price - protection.entry_price if is_long else protection.entry_price - price
        adv = max(Decimal("0"), -fav)
        atr = protection.atr
        init_stop = (
            protection.initial_stop_loss_price
            if protection.initial_stop_loss_price is not None
            else protection.stop_loss_price
        )
        init_risk = abs(protection.entry_price - init_stop)
        fav_atr = fav / atr if atr > 0 else None
        adv_atr = adv / atr if atr > 0 else None
        fav_r = fav / init_risk if init_risk > 0 else None
        adv_r = adv / init_risk if init_risk > 0 else None
        rec = self._records.get(protection.protection_id)
        if rec is None:
            self._records[protection.protection_id] = {
                "mfe_price": price,
                "mfe_fav": fav,
                "mfe_atr": fav_atr,
                "mfe_r": fav_r,
                "mfe_at_ms": ts,
                "mae_price": price if adv > 0 else protection.entry_price,
                "mae_adv": adv,
                "mae_atr": adv_atr,
                "mae_r": adv_r,
                "mae_at_ms": ts,
            }
            return self._records[protection.protection_id]
        if fav > rec["mfe_fav"]:
            rec["mfe_fav"] = fav
            rec["mfe_price"] = price
            rec["mfe_atr"] = fav_atr
            rec["mfe_r"] = fav_r
            rec["mfe_at_ms"] = ts
        if adv > rec["mae_adv"]:
            rec["mae_adv"] = adv
            rec["mae_price"] = price
            rec["mae_atr"] = adv_atr
            rec["mae_r"] = adv_r
            rec["mae_at_ms"] = ts
        return rec


def _fmt(value: Any, *, quantize: bool = True) -> str | None:
    if value is None:
        return None
    dec = value if isinstance(value, Decimal) else Decimal(str(value))
    if quantize:
        dec = dec.quantize(_QUANT)
    return str(dec)


def build_excursion_fields(
    record: dict[str, Any] | None,
    *,
    protection: StopProtection | None = None,
    exit_price: Decimal | None = None,
) -> dict[str, Any]:
    """生成标准化 MFE/MAE 字段；无实时跟踪记录时用退出价与保护单兜底计算。"""
    fields: dict[str, Any] = {key: None for key in _EXCURSION_KEYS}
    if (
        record is None
        and protection is not None
        and exit_price is not None
        and protection.entry_price > 0
    ):
        is_long = protection.position_side == "long"
        fav = (
            exit_price - protection.entry_price
            if is_long
            else protection.entry_price - exit_price
        )
        adv = max(Decimal("0"), -fav)
        atr = protection.atr
        init_stop = (
            protection.initial_stop_loss_price
            if protection.initial_stop_loss_price is not None
            else protection.stop_loss_price
        )
        init_risk = abs(protection.entry_price - init_stop)
        ts = utc_now_ms()
        record = {
            "mfe_price": exit_price,
            "mfe_atr": fav / atr if atr > 0 else None,
            "mfe_r": fav / init_risk if init_risk > 0 else None,
            "mfe_at_ms": ts,
            "mae_price": exit_price if adv > 0 else protection.entry_price,
            "mae_atr": adv / atr if atr > 0 else None,
            "mae_r": adv / init_risk if init_risk > 0 else None,
            "mae_at_ms": ts,
        }
    if record is not None:
        fields["mfe_atr"] = _fmt(record.get("mfe_atr"))
        fields["mae_atr"] = _fmt(record.get("mae_atr"))
        fields["mfe_r"] = _fmt(record.get("mfe_r"))
        fields["mae_r"] = _fmt(record.get("mae_r"))
        mfe_price = record.get("mfe_price")
        mae_price = record.get("mae_price")
        fields["mfe_price"] = str(mfe_price) if mfe_price is not None else None
        fields["mae_price"] = str(mae_price) if mae_price is not None else None
        fields["mfe_at_ms"] = record.get("mfe_at_ms")
        fields["mae_at_ms"] = record.get("mae_at_ms")
    return fields


def summarize_fills(fills: Sequence[FillSnapshot]) -> dict[str, Any]:
    """汇总传入成交集合的手续费与已实现盈亏（无成交时返回 ``None``，绝不推测）。

    说明：在离场事件中传入单笔/本次平仓单成交时，得到的是**离场单口径**的
    ``fee`` 与 ``realized_pnl_net``（仅扣离场手续费）；如需包含开仓与平仓
    全部手续费的策略级口径，请使用 :func:`summarize_strategy_totals`。
    """
    if not fills:
        return {"fee": None, "fee_currency": None, "realized_pnl": None, "realized_pnl_net": None}
    total_fee = clean_decimal(sum((f.fee for f in fills), Decimal("0")))
    total_pnl = clean_decimal(sum((f.realized_pnl for f in fills), Decimal("0")))
    net_pnl = clean_decimal(total_pnl - total_fee)
    currency = next((f.fee_currency for f in fills if f.fee_currency), "")
    return {
        "fee": str(total_fee),
        "fee_currency": currency or None,
        "realized_pnl": str(total_pnl),
        "realized_pnl_net": str(net_pnl),
    }


def summarize_strategy_totals(fills: Sequence[FillSnapshot]) -> dict[str, Any]:
    """汇总策略全生命周期成交（开仓 + 平仓）的总手续费与净盈亏。

    与 ``trading_account_service`` 中的策略级 ``net_pnl`` 保持完全同一口径：
    ``total_fee`` 为全部成交手续费之和，``net_pnl = sum(realized_pnl) - total_fee``。
    """
    if not fills:
        return {"total_fee": None, "net_pnl": None}
    total_fee = clean_decimal(sum((f.fee for f in fills), Decimal("0")))
    total_pnl = clean_decimal(sum((f.realized_pnl for f in fills), Decimal("0")))
    net_pnl = clean_decimal(total_pnl - total_fee)
    return {
        "total_fee": str(total_fee),
        "net_pnl": str(net_pnl),
    }


__all__ = [
    "ExcursionTracker",
    "build_excursion_fields",
    "classify_exit_cause",
    "summarize_fills",
    "summarize_strategy_totals",
]
