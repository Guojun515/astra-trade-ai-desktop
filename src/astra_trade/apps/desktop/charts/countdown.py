"""K 线收线倒计时：周期换算、周期边界计算与显示格式。

与 HTX / TradingView 的价签习惯一致：最新价标签的第二行显示的是「距离当前
K 线收线还剩多久」，而不是这根 K 线的开盘时刻。本模块只依赖标准库，不引入
PySide6 / pyqtgraph，便于直接做单元测试。

计算口径：

- 优先用最新一根 K 线的开盘时间戳推算收线时刻；
- 行情推送略有延迟导致结果非正时，回退为按当前时间对齐下一个周期边界，
  避免倒计时卡死在 ``00:00``；
- 回退统一按 Unix 时间戳对齐周期边界，与 HTX 的周期口径一致。
"""

from __future__ import annotations

import itertools
import time
from collections.abc import Sequence

# 行情中心支持的 K 线周期及其秒数（含小时级与周/月线；月线按 30 天近似）。
PERIOD_SECONDS: dict[str, int] = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "30m": 1_800,
    "1h": 3_600,
    "2h": 7_200,
    "4h": 14_400,
    "6h": 21_600,
    "12h": 43_200,
    "1d": 86_400,
    "1w": 604_800,
    "1M": 2_592_000,
}

# 数据不足两根 K 线时的兜底周期。
_DEFAULT_PERIOD_SECONDS = PERIOD_SECONDS["1m"]
# 显示格式分界：周期不小于 1 小时时用 HH:MM:SS，否则用 MM:SS。
_HOUR_SECONDS = 3_600
_DAY_SECONDS = 86_400


def period_seconds(interval: str) -> int:
    """把周期标识换算为秒数。

    Args:
        interval: 周期标识，例如 ``15m``；分时周期大小写不敏感，
            月线 ``1M`` 与分钟 ``1m`` 区分大小写。

    Returns:
        该周期的秒数；未知标识回退为 60 秒。
    """
    raw = str(interval).strip()
    if raw in PERIOD_SECONDS:
        return PERIOD_SECONDS[raw]
    return PERIOD_SECONDS.get(raw.lower(), _DEFAULT_PERIOD_SECONDS)


def supports_countdown(period: int) -> bool:
    """周期是否需要显示收线倒计时（超过日线隐藏倒计时）。"""
    return 0 < int(period) <= _DAY_SECONDS


def period_seconds_from_timestamps(timestamps: Sequence[int]) -> int:
    """按相邻 K 线时间戳的中位间隔推断周期秒数。

    历史数据可能存在缺口，取中位数比只看最后两根更稳。

    Args:
        timestamps: 按时间升序排列的 K 线开盘时间戳（毫秒）。

    Returns:
        周期秒数；不足两根或间隔非法时回退为 60 秒。
    """
    diffs = sorted(
        later - earlier for earlier, later in itertools.pairwise(timestamps) if later > earlier
    )
    if not diffs:
        return _DEFAULT_PERIOD_SECONDS
    seconds = round(diffs[len(diffs) // 2] / 1000)
    return seconds if seconds > 0 else _DEFAULT_PERIOD_SECONDS


def remaining_seconds(
    period: int,
    last_bar_open_ts: float | None = None,
    *,
    now: float | None = None,
) -> int:
    """计算距离当前 K 线收线的剩余秒数。

    优先按最新一根 K 线的开盘时间推算；结果非正（推送延迟、K 线未更新）时
    回退为对齐下一个周期边界，保证倒计时始终在 ``period`` 内循环递减。

    Args:
        period: 当前 K 线周期的秒数。
        last_bar_open_ts: 最新一根 K 线的开盘时间戳（UTC 秒）；缺省时直接按边界计算。
        now: 当前时间戳（UTC 秒）；缺省取系统时间，便于测试注入。

    Returns:
        剩余秒数，正常范围为 ``1..period``；K 线时间超前时可超过一个周期，
        周期非法时返回 0。
    """
    if period <= 0:
        return 0
    current = time.time() if now is None else now
    if last_bar_open_ts is not None and last_bar_open_ts > 0:
        remaining = int(last_bar_open_ts + period - current)
        if remaining > 0:
            return remaining
    return _next_boundary_remaining(period, current)


def _next_boundary_remaining(period: int, now: float) -> int:
    """按当前时间戳对齐下一个周期边界，返回剩余秒数。

    所有周期统一按 UTC 时间戳取模对齐，不额外叠加交易所时区偏移。

    Args:
        period: 当前 K 线周期的秒数。
        now: 当前时间戳（UTC 秒）。

    Returns:
        距离下一个周期边界的剩余秒数，取值范围 ``1..period``。
    """
    return period - (int(now) % period)


def format_countdown(remaining: int, period: int) -> str:
    """把剩余秒数格式化为倒计时文本。

    Args:
        remaining: 距离收线的剩余秒数。
        period: 当前 K 线周期的秒数，决定用 ``MM:SS`` 还是 ``HH:MM:SS``。

    Returns:
        周期不小于 1 小时时返回 ``HH:MM:SS``，否则返回 ``MM:SS``。
    """
    seconds = max(int(remaining), 0)
    if period >= _HOUR_SECONDS:
        hours, rest = divmod(seconds, _HOUR_SECONDS)
        minutes, secs = divmod(rest, 60)
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    minutes, secs = divmod(seconds, 60)
    return f"{minutes:02d}:{secs:02d}"


__all__ = [
    "PERIOD_SECONDS",
    "format_countdown",
    "period_seconds",
    "period_seconds_from_timestamps",
    "remaining_seconds",
    "supports_countdown",
]
