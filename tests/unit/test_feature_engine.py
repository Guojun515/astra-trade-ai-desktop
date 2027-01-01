"""阶段 A 特征引擎、零未来函数不变量、市场状态分类与 K 线精简测试。"""

from __future__ import annotations

import math
from decimal import Decimal
from typing import Any

import numpy as np
import pytest

from astra_trade.backend.modules.agent.tools.builtin.builder import build_tool_registry
from astra_trade.backend.modules.market.engine.features import (
    BarFrame,
    DataBundle,
    MarketRegime,
    ScanProfileName,
    build_default_feature_registry,
    classify_regime,
    resolve_scan_profile,
    timeframe_ms,
)
from astra_trade.backend.modules.market.engine.features.providers.structure import (
    find_confirmed_swings,
)
from astra_trade.backend.modules.market.engine.indicators.summary import summarize_klines


def _make_wave_klines(
    count: int,
    *,
    timeframe: str,
    start_ms: int = 1_700_000_000_000,
    base: float = 100.0,
    drift: float = 0.25,
    amp: float = 4.0,
    period: float = 14.0,
) -> list[dict[str, Any]]:
    step = timeframe_ms(timeframe)
    assert step is not None
    rows: list[dict[str, Any]] = []
    for i in range(count):
        mid = base + drift * i + amp * math.sin(2.0 * math.pi * i / period)
        o = mid - 0.3
        c = mid + 0.3
        h = max(o, c) + 0.8
        lo = min(o, c) - 0.8
        rows.append(
            {
                "open_time_ms": start_ms + i * step,
                "open": f"{o:.4f}",
                "high": f"{h:.4f}",
                "low": f"{lo:.4f}",
                "close": f"{c:.4f}",
                "volume": str(1000.0 + (i % 7) * 50.0),
                "closed": True,
            }
        )
    return rows


def test_bar_frame_filters_unclosed_bar_and_deduplicates() -> None:
    """未收盘末根必须被剔除，避免盘中极小成交量污染 volume_ratio。"""
    bars = _make_wave_klines(40, timeframe="1d", drift=0.5, amp=1.0)
    # 追加一根盘中刚开盘的未收盘日线，成交量仅为均量的 10%。
    last_ts = int(bars[-1]["open_time_ms"])
    bars.append(
        {
            "open_time_ms": last_ts + 86_400_000,
            "open": "130.0",
            "high": "131.0",
            "low": "129.0",
            "close": "130.5",
            "volume": "100.0",
            "closed": False,
        }
    )
    frame = BarFrame.from_klines(bars, symbol="BTC-USDT", timeframe="1d")
    assert len(frame) == 40
    assert frame.unclosed_bar is not None
    assert frame.unclosed_bar["closed"] is False

    summary = summarize_klines(bars, timeframe="1d")
    assert summary["bars"] == 40
    # 剔除未收盘日线后，量比应接近 1.0，而非被 100.0 拉低到 ~0.1。
    assert summary["volume_ratio"] > 0.7


def test_scan_profile_presets_and_validation() -> None:
    """日内/波段/中长线预设与自定义层级校验。"""
    swing = resolve_scan_profile("swing")
    assert (swing.trend_tf, swing.structure_tf, swing.trigger_tf) == ("1d", "4h", "1h")

    intraday = resolve_scan_profile(ScanProfileName.INTRADAY)
    assert (intraday.trend_tf, intraday.structure_tf, intraday.trigger_tf) == ("4h", "1h", "15m")
    assert intraday.monitor_interval_seconds == 300

    custom = resolve_scan_profile(
        "custom", trend_tf="1d", structure_tf="1h", trigger_tf="15m", valid_bars=6
    )
    assert custom.trigger_tf == "15m"
    assert custom.valid_bars == 6

    with pytest.raises(ValueError, match="周期层级"):
        resolve_scan_profile("custom", trend_tf="4h", structure_tf="1h", trigger_tf="4h")


def test_fractal_swings_strictly_delayed_by_three_bars() -> None:
    """分形高低点在时刻 t 最多只能确认到 t-3，严禁提前泄露。"""
    bars = _make_wave_klines(30, timeframe="4h", drift=0.0, amp=5.0, period=12.0)
    frame = BarFrame.from_klines(bars, symbol="BTC-USDT", timeframe="4h")
    rsi = np.full(len(frame), 50.0, dtype=np.float64)
    highs, lows = find_confirmed_swings(frame, rsi, up_to_index=20, n=3)
    assert all(pt.index <= 17 for pt in highs)
    assert all(pt.index <= 17 for pt in lows)


def test_zero_lookahead_invariant_across_all_providers() -> None:
    """零未来函数核心不变量：截断 compute 与全量 compute_series 逐时刻严格相等。"""
    start_ms = 1_700_000_000_000
    # 对齐多周期：120 根 1d、360 根 4h、600 根 1h（从同一终点往前覆盖）。
    end_ms = start_ms + 600 * 3_600_000
    bars_1h = _make_wave_klines(600, timeframe="1h", start_ms=start_ms, drift=0.05, amp=3.0)
    bars_4h = _make_wave_klines(
        200, timeframe="4h", start_ms=end_ms - 200 * 14_400_000, drift=0.2, amp=5.0
    )
    bars_1d = _make_wave_klines(
        90, timeframe="1d", start_ms=end_ms - 90 * 86_400_000, drift=0.8, amp=8.0
    )
    full_bundle = DataBundle(
        symbol="BTC-USDT",
        as_of_ms=end_ms,
        bars={
            "1d": BarFrame.from_klines(bars_1d, symbol="BTC-USDT", timeframe="1d"),
            "4h": BarFrame.from_klines(bars_4h, symbol="BTC-USDT", timeframe="4h"),
            "1h": BarFrame.from_klines(bars_1h, symbol="BTC-USDT", timeframe="1h"),
        },
        derivatives={
            "funding_rate": "0.0002",
            "open_interest": "100000",
            "changes_24h": {"open_interest": "5000"},
            "percentiles_30d": {"funding_rate": "0.65", "open_interest": "0.70"},
            "elite_position_ls": "1.12",
        },
    )
    registry = build_default_feature_registry(load_optional=False)
    series = registry.compute_series(full_bundle, base_timeframe="1h")
    base_frame = full_bundle.frame("1h")
    assert base_frame is not None

    # 抽检多个历史时刻，验证不存在任何未来数据泄露。
    for idx in (250, 400, 550, 599):
        close_ms = int(base_frame.open_time_ms[idx]) + 3_600_000
        truncated = full_bundle.truncate_at(close_ms)
        vec = registry.compute(truncated)
        for key, arr in series.items():
            s_val = float(arr[idx])
            if key.startswith("sym.crypto."):
                # 仅传入静态最新快照 derivatives 而无历史 derivative_series 时，
                # compute_series() 必须返回 NaN 以避免未来函数泄露。
                assert math.isnan(s_val), f"{key} at idx={idx} 不应广播最新静态快照: {s_val}"
                continue
            c_raw = vec.get(key)
            if isinstance(c_raw, bool):
                c_val = 1.0 if c_raw else 0.0
            elif c_raw == "bullish":
                c_val = 1.0
            elif c_raw == "bearish":
                c_val = -1.0
            elif c_raw in {"sideways", "mixed", "neutral"}:
                c_val = 0.0
            elif c_raw is None:
                c_val = float("nan")
            else:
                c_val = float(c_raw)
            if math.isnan(s_val):
                assert math.isnan(c_val), f"{key} at idx={idx}: series=nan, compute={c_val}"
            else:
                assert abs(s_val - c_val) < 1e-8, (
                    f"未来函数泄露! {key} at idx={idx}: series={s_val}, compute={c_val}"
                )


def test_classify_regime_trend_and_range() -> None:
    """验证多头趋势、空头趋势与震荡市分类。"""
    registry = build_default_feature_registry(load_optional=False)
    profile = resolve_scan_profile("swing")

    # 1. 多头趋势
    up_bundle = DataBundle(
        symbol="BTC-USDT",
        as_of_ms=0,
        bars={
            "1d": BarFrame.from_klines(
                _make_wave_klines(80, timeframe="1d", base=100.0, drift=1.5, amp=2.0),
                timeframe="1d",
            ),
            "4h": BarFrame.from_klines(
                _make_wave_klines(120, timeframe="4h", base=100.0, drift=1.0, amp=3.0),
                timeframe="4h",
            ),
            "1h": BarFrame.from_klines(
                _make_wave_klines(120, timeframe="1h", base=200.0, drift=0.2, amp=1.0),
                timeframe="1h",
            ),
        },
    )
    assert classify_regime(registry.compute(up_bundle), profile=profile) is MarketRegime.TREND_UP

    # 2. 空头趋势
    down_bundle = DataBundle(
        symbol="BTC-USDT",
        as_of_ms=0,
        bars={
            "1d": BarFrame.from_klines(
                _make_wave_klines(80, timeframe="1d", base=500.0, drift=-1.5, amp=2.0),
                timeframe="1d",
            ),
            "4h": BarFrame.from_klines(
                _make_wave_klines(120, timeframe="4h", base=500.0, drift=-1.0, amp=3.0),
                timeframe="4h",
            ),
            "1h": BarFrame.from_klines(
                _make_wave_klines(120, timeframe="1h", base=350.0, drift=-0.2, amp=1.0),
                timeframe="1h",
            ),
        },
    )
    assert (
        classify_regime(registry.compute(down_bundle), profile=profile) is MarketRegime.TREND_DOWN
    )

    # 3. 震荡箱体（零斜率正弦波，低 ADX 且箱体宽度 >= 4*ATR）
    range_bundle = DataBundle(
        symbol="BTC-USDT",
        as_of_ms=0,
        bars={
            "1d": BarFrame.from_klines(
                _make_wave_klines(80, timeframe="1d", base=100.0, drift=0.0, amp=6.0, period=16.0),
                timeframe="1d",
            ),
            "4h": BarFrame.from_klines(
                _make_wave_klines(120, timeframe="4h", base=100.0, drift=0.0, amp=6.0, period=16.0),
                timeframe="4h",
            ),
            "1h": BarFrame.from_klines(
                _make_wave_klines(120, timeframe="1h", base=100.0, drift=0.0, amp=2.0, period=16.0),
                timeframe="1h",
            ),
        },
    )
    assert classify_regime(registry.compute(range_bundle), profile=profile) is MarketRegime.RANGE


def test_registry_validates_missing_requirements() -> None:
    """依赖声明校验能准确报告未安装的可选因子键。"""
    registry = build_default_feature_registry(load_optional=False)
    missing = registry.validate_requirements(
        {"4h.talib.adx14", "4h.structure.state", "sym.crypto.funding_pctl_30d", "1h.alpha158.kmid"},
        timeframes=("1d", "4h", "1h"),
    )
    assert missing == ["1h.alpha158.kmid"]


async def test_agent_get_kline_tool_returns_slim_closed_items() -> None:
    """Agent 侧面向 LLM 的 get_kline 工具只返回最近 10 根已收盘 K 线，但指标基于全量计算。"""
    raw_bars = _make_wave_klines(80, timeframe="1h", drift=0.4, amp=1.0)
    raw_bars.append(
        {
            "open_time_ms": int(raw_bars[-1]["open_time_ms"]) + 3_600_000,
            "open": "150.0",
            "high": "151.0",
            "low": "149.0",
            "close": "150.5",
            "volume": "10.0",
            "closed": False,
        }
    )

    class _DummyBackend:
        async def get_kline(self, symbol: str, timeframe: str, limit: int) -> list[dict[str, Any]]:
            return raw_bars

        def __getattr__(self, name: str) -> Any:
            async def _noop(*args: Any, **kwargs: Any) -> Any:
                return {}

            return _noop

    registry = build_tool_registry(_DummyBackend())  # type: ignore[arg-type]
    result = await registry.call(
        "get_kline", {"symbol": "BTC-USDT", "timeframe": "1h", "limit": 80}
    )
    assert result.ok is True
    assert result.data is not None
    assert result.data["closed_bars_used"] == 80
    assert len(result.data["items"]) == 10
    assert all(item["closed"] is True for item in result.data["items"])
    assert result.data["indicators"]["bars"] == 80
    assert Decimal(str(result.data["indicators"]["ema50"])) > 0
