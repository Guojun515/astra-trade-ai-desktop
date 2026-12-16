"""基于已完成 K 线序列的轻量技术指标摘要（供 Agent 决策与工具直接读取）。

底层统一委托 ``BarFrame``（严格剔除 ``closed=False`` 未收盘 K 线）
以及 ``TaLibFeatureProvider`` / ``StructureFeatureProvider`` 计算，
避免盘中形成中 K 线污染量比、RSI 与均线乖离率。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from astra_trade.libs.market.features.bundle import BarFrame, DataBundle, normalize_timeframe
from astra_trade.libs.market.features.providers.structure import StructureFeatureProvider
from astra_trade.libs.market.features.providers.talib_provider import (
    RANGE_LOOKBACK_BY_TF,
    TaLibFeatureProvider,
)

_TALIB_PROVIDER = TaLibFeatureProvider()
_STRUCTURE_PROVIDER = StructureFeatureProvider()


def summarize_klines(
    items: Sequence[Mapping[str, Any]],
    *,
    timeframe: str = "1h",
    now_ms: int | None = None,
) -> dict[str, Any]:
    """从已完成 K 线列表计算 EMA、RSI、ADX、ATR 乖离率、结构与区间位置摘要。"""
    if not items:
        return {}
    tf = normalize_timeframe(timeframe)
    frame = BarFrame.from_klines(items, timeframe=tf, now_ms=now_ms)
    if frame.is_empty:
        return {}

    bundle = DataBundle(symbol="", as_of_ms=frame.last_open_time_ms, bars={tf: frame})
    ta_vals = _TALIB_PROVIDER.compute(bundle)
    st_vals = _STRUCTURE_PROVIDER.compute(bundle)

    def _ta(name: str) -> Any:
        return ta_vals.get(f"{tf}.talib.{name}")

    def _st(name: str) -> Any:
        return st_vals.get(f"{tf}.structure.{name}")

    lookback = min(len(frame), RANGE_LOOKBACK_BY_TF.get(tf, 90))
    latest_close = float(_ta("close"))
    range_high = float(_ta("range_high"))
    range_low = float(_ta("range_low"))
    range_pos_pct = float(_ta("range_position_pct"))

    summary: dict[str, Any] = {
        "bars": len(frame),
        "latest_close": round(latest_close, 8),
        "range_lookback": lookback,
        "range_high": round(range_high, 8),
        "range_low": round(range_low, 8),
        "range_position_pct": round(range_pos_pct, 1),
    }

    for field_name, digits in (
        ("ema20", 8),
        ("ema50", 8),
        ("ema200", 8),
        ("ema20_slope", 4),
        ("ema50_slope", 4),
        ("atr14", 8),
        ("ema20_deviation_atr", 2),
        ("rsi14", 1),
        ("adx14", 1),
        ("volume_ratio", 2),
        ("close_location", 2),
    ):
        val = _ta(field_name)
        if val is not None:
            summary[field_name] = round(float(val), digits)

    trend = _ta("trend")
    if trend is not None:
        summary["trend"] = str(trend)

    struct_state = _st("state")
    if struct_state is not None:
        summary["structure"] = str(struct_state)
    for field_name in ("dist_to_support_atr", "dist_to_resistance_atr"):
        val = _st(field_name)
        if val is not None:
            summary[field_name] = round(float(val), 2)
    for field_name in ("rsi_bull_div", "rsi_bear_div"):
        val = _st(field_name)
        if val is not None:
            summary[field_name] = bool(val)

    return summary


__all__ = ["summarize_klines"]
