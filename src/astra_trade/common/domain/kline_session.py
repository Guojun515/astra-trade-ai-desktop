"""K 线时区与涨跌幅基准计算（24 小时制 / UTC 00:00 / UTC+8 00:00）。

底层存储与交易所原始小时线保持 ``1h`` 单一事实源；当切换到非交易所原生
日线基准时，由 ``1h`` K 线零未来函数无损重采样聚合 ``1d`` 日线并计算当日涨跌幅。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal
from enum import StrEnum
from typing import Any

from astra_trade.common.utils.time import utc_now_ms

DAY_MS = 86_400_000
HOUR_MS = 3_600_000


class KlineSessionMode(StrEnum):
    """涨跌幅与 K 线开盘时间基准模式。"""

    ROLLING_24H = "rolling_24h"
    UTC_0 = "utc_0"
    UTC_8 = "utc_8"


DEFAULT_KLINE_SESSION_MODE = KlineSessionMode.UTC_8

KLINE_SESSION_OPTIONS: tuple[tuple[str, str, str, str], ...] = (
    (
        KlineSessionMode.ROLLING_24H.value,
        "24 小时制",
        "24H",
        "涨跌幅与过去 24 小时比较，K 线开盘价从 UTC 00:00 开始计算",
    ),
    (
        KlineSessionMode.UTC_0.value,
        "UTC 00:00",
        "UTC 00:00",
        "涨跌幅和 K 线开盘价从 UTC 00:00 开始计算",
    ),
    (
        KlineSessionMode.UTC_8.value,
        "UTC+8 00:00",
        "UTC+8",
        "涨跌幅和 K 线开盘价从 00:00 (UTC+8) 开始计算",
    ),
)


def normalize_kline_session_mode(value: object) -> KlineSessionMode:
    """规范化 K 线与涨跌幅基准模式，未知值回退至默认 ``utc_8``。"""
    text = str(value or "").strip().lower()
    for mode in KlineSessionMode:
        if mode.value == text:
            return mode
    return DEFAULT_KLINE_SESSION_MODE


def session_offset_ms(mode: KlineSessionMode | str) -> int:
    """返回指定模式下日线切分相对于 UTC 00:00 的毫秒偏移量。"""
    normalized = normalize_kline_session_mode(mode)
    if normalized is KlineSessionMode.UTC_8:
        return 8 * HOUR_MS
    return 0


def day_bucket_open_ms(ts_ms: int, offset_ms: int = 0) -> int:
    """计算时间戳 ``ts_ms`` 所属日线桶的开盘 UTC 毫秒时间戳。"""
    return ((ts_ms + offset_ms) // DAY_MS) * DAY_MS - offset_ms


def resample_daily_from_1h(
    klines_1h: Sequence[Mapping[str, Any]],
    *,
    offset_ms: int = 0,
    now_ms: int | None = None,
) -> list[dict[str, Any]]:
    """从升序 ``1h`` K 线序列零未来函数重采样聚合为指定时区的 ``1d`` K 线。

    当 ``now_ms`` 提供时，仅当 ``day_open_ms + DAY_MS <= now_ms`` 时标记 ``closed=True``。
    """
    current_ms = now_ms if now_ms is not None else utc_now_ms()
    sorted_bars = sorted(
        (bar for bar in klines_1h if int(bar.get("open_time_ms") or 0) > 0),
        key=lambda bar: int(bar["open_time_ms"]),
    )
    if not sorted_bars:
        return []

    buckets: dict[int, list[Mapping[str, Any]]] = {}
    for bar in sorted_bars:
        open_ms = int(bar["open_time_ms"])
        bucket_ms = day_bucket_open_ms(open_ms, offset_ms)
        buckets.setdefault(bucket_ms, []).append(bar)

    result: list[dict[str, Any]] = []
    for bucket_ms in sorted(buckets):
        group = buckets[bucket_ms]
        high_val = max(Decimal(str(item["high"])) for item in group)
        low_val = min(Decimal(str(item["low"])) for item in group)
        vol_val = sum((Decimal(str(item["volume"])) for item in group), Decimal("0"))
        result.append(
            {
                "open_time_ms": bucket_ms,
                "open": str(group[0]["open"]),
                "high": str(high_val),
                "low": str(low_val),
                "close": str(group[-1]["close"]),
                "volume": str(vol_val),
                "closed": (bucket_ms + DAY_MS) <= current_ms,
            }
        )
    return result


def compute_session_change_pct(
    last_price: Decimal | str | float | None,
    *,
    mode: KlineSessionMode | str,
    ticker_change_24h: Decimal | str | float | None = None,
    day_open: Decimal | str | float | None = None,
) -> str | None:
    """按选定基准计算涨跌幅百分比文本；数据不足时返回 ``None`` 以便调用方保留原值。"""
    normalized = normalize_kline_session_mode(mode)
    if normalized is KlineSessionMode.ROLLING_24H:
        if ticker_change_24h in (None, ""):
            return None
        return str(ticker_change_24h)
    if last_price in (None, "") or day_open in (None, ""):
        return None
    try:
        last_dec = Decimal(str(last_price))
        open_dec = Decimal(str(day_open))
    except Exception:
        return None
    if open_dec <= 0:
        return None
    pct = ((last_dec - open_dec) / open_dec) * Decimal("100")
    return f"{pct:.2f}"


__all__ = [
    "DAY_MS",
    "DEFAULT_KLINE_SESSION_MODE",
    "HOUR_MS",
    "KLINE_SESSION_OPTIONS",
    "KlineSessionMode",
    "compute_session_change_pct",
    "day_bucket_open_ms",
    "normalize_kline_session_mode",
    "resample_daily_from_1h",
    "session_offset_ms",
]
