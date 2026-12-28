"""涨跌幅与 K 线开盘时间（24 小时制 / UTC 00:00 / UTC+8 00:00）单元测试。"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from astra_trade.backend.modules.agent.auto.job import due_symbols_at, next_bar_close_ms
from astra_trade.backend.modules.trading.service import TradingAccountService
from astra_trade.common.domain.kline_session import (
    DAY_MS,
    HOUR_MS,
    KlineSessionMode,
    compute_session_change_pct,
    day_bucket_open_ms,
    resample_daily_from_1h,
    session_offset_ms,
)
from astra_trade.desktop.stores.context import parse_ui_settings


def _make_1h_bars(start_ms: int, count: int) -> list[dict[str, Any]]:
    bars: list[dict[str, Any]] = []
    for idx in range(count):
        open_p = 100 + idx
        bars.append(
            {
                "open_time_ms": start_ms + idx * HOUR_MS,
                "open": str(open_p),
                "high": str(open_p + 2),
                "low": str(open_p - 1),
                "close": str(open_p + 1),
                "volume": "10",
                "closed": True,
            }
        )
    return bars


def test_resample_daily_from_1h_utc0_vs_utc8_and_zero_lookahead() -> None:
    """同一段 1h K 线在 UTC 00:00 与 UTC+8 00:00 下切分出不同日线桶并严格判定 closed。"""
    # 2023-11-14 00:00:00 UTC（整日起点）
    utc0_day = (1_700_000_000_000 // DAY_MS) * DAY_MS
    bars_1h = _make_1h_bars(utc0_day, 36)  # 横跨 UTC 00:00..次日 11:00

    # 1) UTC 00:00：第 1 桶 24 根（[0..23]），第 2 桶 12 根（[24..35]，未满 24h）。
    now_ms = utc0_day + 35 * HOUR_MS + 10_000
    daily_utc0 = resample_daily_from_1h(
        bars_1h, offset_ms=session_offset_ms(KlineSessionMode.UTC_0), now_ms=now_ms
    )
    assert len(daily_utc0) == 2
    assert daily_utc0[0]["open_time_ms"] == utc0_day
    assert daily_utc0[0]["open"] == "100"
    assert daily_utc0[0]["close"] == "124"
    assert daily_utc0[0]["volume"] == "240"
    assert daily_utc0[0]["closed"] is True
    assert daily_utc0[1]["open_time_ms"] == utc0_day + DAY_MS
    assert daily_utc0[1]["closed"] is False

    # 2) UTC+8 00:00：偏移 8h（前一天 16:00 UTC 起算），因此会切在 +16h 处。
    offset_8 = session_offset_ms(KlineSessionMode.UTC_8)
    assert offset_8 == 8 * HOUR_MS
    daily_utc8 = resample_daily_from_1h(bars_1h, offset_ms=offset_8, now_ms=now_ms)
    assert len(daily_utc8) == 2
    assert daily_utc8[0]["open_time_ms"] == day_bucket_open_ms(utc0_day, offset_8)
    assert daily_utc8[0]["volume"] == "160"  # 前 16 根（00:00..15:00 UTC = 08:00..23:00 UTC+8）
    assert daily_utc8[0]["closed"] is True
    assert daily_utc8[1]["open_time_ms"] == utc0_day + 16 * HOUR_MS
    assert daily_utc8[1]["open"] == "116"
    assert daily_utc8[1]["closed"] is False


def test_compute_session_change_pct_all_modes() -> None:
    """三种基准的涨跌幅计算逻辑应与语义严格一致。"""
    assert (
        compute_session_change_pct(
            "105",
            mode=KlineSessionMode.ROLLING_24H,
            ticker_change_24h="3.21",
            day_open="100",
        )
        == "3.21"
    )
    assert (
        compute_session_change_pct(
            "105",
            mode=KlineSessionMode.UTC_0,
            ticker_change_24h="3.21",
            day_open="100",
        )
        == "5.00"
    )
    assert (
        compute_session_change_pct(
            Decimal("95"),
            mode=KlineSessionMode.UTC_8,
            ticker_change_24h="3.21",
            day_open=Decimal("100"),
        )
        == "-5.00"
    )


def test_daily_scheduler_supports_utc8_offset() -> None:
    """1d 周期在 UTC+8 偏移下应于北京时间 00:00:20（16:00:20 UTC）触发。"""
    utc0_day = (1_700_000_000_000 // DAY_MS) * DAY_MS
    offset_8 = 8 * HOUR_MS
    utc8_midnight_in_utc = utc0_day + 16 * HOUR_MS

    # 在北京时间 23:59:50：下一个触发点就是 16:00:20 UTC（即 00:00:20 CST）
    nxt = next_bar_close_ms(utc8_midnight_in_utc - 10_000, DAY_MS, 20_000, offset_ms=offset_8)
    assert nxt == utc8_midnight_in_utc + 20_000

    # 到了 00:00:25 CST：due_symbols_at 应判定到期
    due = due_symbols_at(
        utc8_midnight_in_utc + 25_000,
        {"BTC-USDT": (DAY_MS, 20_000, offset_8)},
        {},
    )
    assert due == ["BTC-USDT"]


async def test_account_service_resamples_1d_when_utc0_selected() -> None:
    """TradingAccountService 在 utc_0 模式下请求 1d K 线应自动改为拉取 1h 并重采样聚合。"""
    utc0_day = (1_700_000_000_000 // DAY_MS) * DAY_MS
    hourly = _make_1h_bars(utc0_day, 48)
    calls: list[tuple[str, str, int]] = []

    class _FakeMarket:
        async def klines(self, symbol: str, timeframe: str, limit: int) -> list[dict[str, Any]]:
            calls.append((symbol, timeframe, limit))
            return hourly if timeframe == "1h" else []

    mode_holder = {"mode": "utc_0"}
    backend = TradingAccountService(
        market=_FakeMarket(),  # type: ignore[arg-type]
        trading=None,  # type: ignore[arg-type]
        strategies=None,  # type: ignore[arg-type]
        strategy_repository=None,  # type: ignore[arg-type]
        trading_repository=None,  # type: ignore[arg-type]
        risk=None,  # type: ignore[arg-type]
        kline_session_provider=lambda: mode_holder["mode"],
    )
    daily = await backend.get_kline("BTC-USDT", "1d", 2)
    assert calls[0][1] == "1h"
    assert len(daily) == 2
    assert daily[0]["open_time_ms"] == utc0_day
    assert daily[1]["open_time_ms"] == utc0_day + DAY_MS


def test_parse_ui_settings_parses_kline_session_mode() -> None:
    """UI 设置解析器应正确规范化 kline_session_mode 并对非法值兜底。"""
    assert parse_ui_settings({"kline_session_mode": "utc_0"})["kline_session_mode"] == "utc_0"
    assert (
        parse_ui_settings({"kline_session_mode": "rolling_24h"})["kline_session_mode"]
        == "rolling_24h"
    )
    assert parse_ui_settings({"kline_session_mode": "invalid"})["kline_session_mode"] == "utc_8"


async def test_account_service_prepends_native_1d_when_limit_exceeds_hourly_cap() -> None:
    """utc_0 模式下请求超过 1h 单次上限覆盖的日线根数时，应向前拼接更早原生 1d K 线。"""
    utc0_day = (1_700_000_000_000 // DAY_MS) * DAY_MS
    # 构造 48 小时（2 天）的重采样输入 + 120 天原生 1d 历史。
    hourly = _make_1h_bars(utc0_day + 118 * DAY_MS, 48)
    native_1d = [
        {
            "open_time_ms": utc0_day + i * DAY_MS,
            "open": "100",
            "high": "105",
            "low": "95",
            "close": "102",
            "volume": "10",
            "closed": True,
        }
        for i in range(120)
    ]
    calls: list[tuple[str, str, int]] = []

    class _FakeMarket:
        async def klines(self, symbol: str, timeframe: str, limit: int) -> list[dict[str, Any]]:
            calls.append((symbol, timeframe, limit))
            if timeframe == "1h":
                return hourly
            if timeframe == "1d":
                return native_1d
            return []

    backend = TradingAccountService(
        market=_FakeMarket(),  # type: ignore[arg-type]
        trading=None,  # type: ignore[arg-type]
        strategies=None,  # type: ignore[arg-type]
        strategy_repository=None,  # type: ignore[arg-type]
        trading_repository=None,  # type: ignore[arg-type]
        risk=None,  # type: ignore[arg-type]
        kline_session_provider=lambda: "utc_0",
    )
    daily = await backend.get_kline("BTC-USDT", "1d", 120)
    assert ("BTC-USDT", "1h", 2000) in calls
    assert ("BTC-USDT", "1d", 120) in calls
    assert len(daily) == 120
    assert daily[0]["open_time_ms"] == utc0_day
    assert daily[-1]["open_time_ms"] == utc0_day + 119 * DAY_MS
    # 严格升序且无重复时间戳
    ts_list = [int(item["open_time_ms"]) for item in daily]
    assert ts_list == sorted(set(ts_list))
