"""市场通用周期定义（纯公式，无 I/O）。"""

from __future__ import annotations

PERIOD_MS: dict[str, int] = {
    "1min": 60_000,
    "5min": 300_000,
    "15min": 900_000,
    "30min": 1_800_000,
    "60min": 3_600_000,
    "4hour": 14_400_000,
    "1day": 86_400_000,
    "1week": 604_800_000,
    "1mon": 2_592_000_000,
}


def period_ms(timeframe: str) -> int | None:
    """返回官方周期的毫秒宽度；未知周期返回 None。"""
    return PERIOD_MS.get(timeframe)


__all__ = ["PERIOD_MS", "period_ms"]
