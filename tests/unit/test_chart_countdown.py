"""K 线收线倒计时的周期换算、边界计算与显示格式测试。"""

from __future__ import annotations

from datetime import UTC, datetime

from astra_trade.desktop.components.charts.countdown import (
    format_countdown,
    period_seconds,
    period_seconds_from_timestamps,
    remaining_seconds,
    supports_countdown,
)


def test_period_seconds_follows_htx_table() -> None:
    """周期标识按 HTX 口径换算为秒数，未知标识回退 1 分钟。"""
    assert period_seconds("1m") == 60
    assert period_seconds("5m") == 300
    assert period_seconds("15m") == 900
    assert period_seconds("30m") == 1_800
    assert period_seconds("1h") == 3_600
    assert period_seconds("4h") == 14_400
    assert period_seconds("1d") == 86_400
    # 大小写与首尾空格不敏感。
    assert period_seconds(" 15M ") == 900
    assert period_seconds("unknown") == 60


def test_period_seconds_supports_traditional_and_extended_periods() -> None:
    """新增小时级、周线与月线周期，并明确哪些周期展示倒计时。"""
    assert period_seconds("2h") == 7_200
    assert period_seconds("6h") == 21_600
    assert period_seconds("12h") == 43_200
    assert period_seconds("1w") == 604_800
    assert period_seconds("1M") == 2_592_000
    assert period_seconds(" 1m ") == 60
    assert supports_countdown(900) is True
    assert supports_countdown(86_400) is True
    assert supports_countdown(604_800) is False
    assert supports_countdown(2_592_000) is False


def test_period_seconds_from_timestamps_uses_median_step() -> None:
    """存在缺口时按中位间隔推断周期，数据不足时回退 1 分钟。"""
    assert period_seconds_from_timestamps([0, 900_000, 1_800_000]) == 900
    # 末尾补了一根跨度很大的历史缺口，中位数仍是 15 分钟。
    assert period_seconds_from_timestamps([0, 900_000, 1_800_000, 9_000_000]) == 900
    assert period_seconds_from_timestamps([0, 3_600_000, 7_200_000]) == 3_600
    assert period_seconds_from_timestamps([]) == 60
    assert period_seconds_from_timestamps([1_700_000_000_000]) == 60
    # 重复时间戳不算有效间隔。
    assert period_seconds_from_timestamps([0, 0, 0]) == 60


def test_remaining_seconds_prefers_last_bar_open() -> None:
    """优先按最新一根 K 线的开盘时间推算收线剩余秒数。"""
    # 15 分钟周期，K 线开盘后已过 300 秒。
    assert remaining_seconds(900, 1_000_000, now=1_000_300) == 600
    # 开盘时间略超前（时钟偏差）时严格按开盘时间加周期计算。
    assert remaining_seconds(900, 1_000_000, now=999_000) == 1_900


def test_remaining_seconds_falls_back_to_next_boundary() -> None:
    """推送延迟导致剩余非正时回退到下一个周期边界，不会卡在 0。"""
    # 最后一根 K 线已经过期：回退按当前时间对齐边界。
    assert remaining_seconds(900, 1_000_000, now=1_002_000) == 600
    # 缺少 K 线时间戳时直接按边界计算。
    assert remaining_seconds(900, None, now=1_002_000) == 600
    # 恰好落在周期边界上：给满一个周期，避免显示 00:00。
    assert remaining_seconds(900, None, now=1_000_800) == 900
    # 非法周期不抛异常。
    assert remaining_seconds(0, 1_000_000, now=1_000_300) == 0


def test_remaining_seconds_daily_aligns_to_timestamp_boundary() -> None:
    """日线回退严格按 Unix 时间戳对齐，不叠加时区偏移。"""
    # UTC 15:00 距离下一个 UTC 零点还有 9 小时。
    now = datetime(2026, 1, 1, 15, 0, tzinfo=UTC).timestamp()
    assert remaining_seconds(86_400, None, now=now) == 9 * 3_600
    # UTC 00:00 正好是边界：给满一个周期。
    boundary = datetime(2026, 1, 2, 0, 0, tzinfo=UTC).timestamp()
    assert remaining_seconds(86_400, None, now=boundary) == 86_400


def test_format_countdown_matches_htx_style() -> None:
    """小于 1 小时的周期用 MM:SS，其余用 HH:MM:SS。"""
    # 15m 周期在 20:10:27 时剩余 04:33。
    assert format_countdown(273, 900) == "04:33"
    assert format_countdown(900, 900) == "15:00"
    assert format_countdown(0, 900) == "00:00"
    assert format_countdown(59, 60) == "00:59"
    assert format_countdown(2_973, 3_600) == "00:49:33"
    assert format_countdown(3 * 3_600 + 49 * 60 + 33, 14_400) == "03:49:33"
    assert format_countdown(86_399, 86_400) == "23:59:59"
    # 负数按 0 处理，不出现负号。
    assert format_countdown(-5, 900) == "00:00"


def test_countdown_matches_htx_example_end_to_end() -> None:
    """15m 周期在 20:10:27 的倒计时就是 04:33。"""
    open_ts = int(datetime(2026, 1, 1, 20, 0, tzinfo=UTC).timestamp())
    now = open_ts + 10 * 60 + 27
    remaining = remaining_seconds(900, open_ts, now=now)
    assert format_countdown(remaining, 900) == "04:33"
