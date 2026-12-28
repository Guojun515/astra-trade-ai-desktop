"""阶段 B 形态检测器（S1/S2/S3）、RuleScorer 与 12 项硬性入场闸门单元测试。"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from astra_trade.backend.modules.market.engine.features.bundle import (
    BarFrame,
    DataBundle,
    timeframe_ms,
)
from astra_trade.backend.modules.market.engine.features.profile import resolve_scan_profile
from astra_trade.backend.modules.market.engine.features.providers.structure import (
    PriceZone,
    SwingPoint,
    _cluster_zones,
)
from astra_trade.backend.modules.market.engine.features.regime import MarketRegime, classify_regime
from astra_trade.backend.modules.market.engine.features.vector import FeatureVector
from astra_trade.backend.modules.market.engine.setups.base import (
    SetupCandidate,
    SetupContext,
    compute_net_rr,
)
from astra_trade.backend.modules.market.engine.setups.breakout_retest import BreakoutRetestDetector
from astra_trade.backend.modules.market.engine.setups.gate import (
    ALL_GATE_CODES,
    DEFAULT_ENABLED_GATES,
    GateConfig,
    GateContext,
    evaluate_gate,
    resolve_candidate_conflicts,
)
from astra_trade.backend.modules.market.engine.setups.range_reversion import RangeReversionDetector
from astra_trade.backend.modules.market.engine.setups.scorer import RuleScorer
from astra_trade.backend.modules.market.engine.setups.trend_pullback import TrendPullbackDetector


def _baseline_candidate(**overrides: Any) -> SetupCandidate:
    base: dict[str, Any] = {
        "signal_id": "sig-base",
        "dedup_key": "BTC-USDT:trend_pullback:long:100",
        "symbol": "BTC-USDT",
        "setup_type": "trend_pullback",
        "direction": "long",
        "regime": MarketRegime.TREND_UP,
        "entry_low": Decimal("99.5"),
        "entry_high": Decimal("100.5"),
        "suggested_entry": Decimal("100"),
        "stop_price": Decimal("98"),
        "target1": Decimal("106"),
        "target2": Decimal("109"),
        "rr_t1": compute_net_rr(
            entry=Decimal("100"),
            stop=Decimal("98"),
            target=Decimal("106"),
            direction="long",
        ),
        "score": 72,
        "created_at_ms": 1_700_000_000_000,
        "valid_until_ms": 1_700_010_800_000,
    }
    base.update(overrides)
    return SetupCandidate(**base)


def _baseline_features(**overrides: Any) -> FeatureVector:
    vals: dict[str, Any] = {
        "1d.talib.close": 100.0,
        "1d.talib.ema20": 95.0,
        "1d.talib.ema50": 90.0,
        "4h.talib.ema20": 99.5,
        "4h.talib.atr14": 2.0,
        "4h.talib.range_position_pct": 52.0,
        "4h.structure.state": "HH_HL",
        "4h.structure.supports": [],
        "4h.structure.resistances": [],
        "1h.talib.rsi14": 54.0,
        "1h.talib.volume_ratio": 1.4,
        "sym.crypto.funding_rate": -0.0001,
        "sym.crypto.funding_pctl_30d": 0.40,
    }
    vals.update(overrides)
    return FeatureVector(symbol="BTC-USDT", as_of_ms=1_700_000_000_000, values=vals)


def test_entry_gate_default_only_enforces_configurable_gates() -> None:
    """默认配置启用核心防追与风控闸门（含 G1_POSITION），未默认启用的 G8_NEWS_COOL 暂不拦截。"""
    cand = _baseline_candidate()
    # 1) 仅触发 G8_NEWS_COOL（非默认启用）：默认配置仍应放行。
    fv_ok = _baseline_features()
    ctx = GateContext(
        now_ms=1_700_000_000_000,
        recent_high_impact_news_ms=1_700_000_000_000 - 5 * 60_000,
    )
    res_ok = evaluate_gate(cand, fv_ok, config=GateConfig(), ctx=ctx)
    assert res_ok.passed is True
    assert {c.code for c in res_ok.checks} == DEFAULT_ENABLED_GATES

    # 2) 触发 G1_POSITION（区间 92% 高位追多）：默认配置必须拦截。
    fv_chase = _baseline_features(**{"4h.talib.range_position_pct": 92.0})
    res_block = evaluate_gate(cand, fv_chase, config=GateConfig(), ctx=ctx)
    assert res_block.passed is False
    assert res_block.reject_code == "G1_POSITION"


def test_entry_gate_baseline_passes_all_12_checks() -> None:
    """开启全部闸门时，标准健康回踩候选必须 100% 通过全部 13 项检查。"""
    cand = _baseline_candidate()
    fv = _baseline_features()
    ctx = GateContext(
        live_price=Decimal("100.2"),
        now_ms=1_700_000_000_000,
        account_equity=Decimal("10000"),
        contract_size=Decimal("1"),
        min_volume=Decimal("1"),
    )
    res = evaluate_gate(cand, fv, config=GateConfig(enabled_gates=ALL_GATE_CODES), ctx=ctx)
    assert res.passed is True
    assert res.reject_code == ""
    assert len(res.checks) == 13  # G0 + G1..G12


@pytest.mark.parametrize(
    ("expected_code", "cand_kw", "feat_kw", "ctx_kw"),
    [
        ("G0_SCORE", {"score": 45}, {}, {}),
        ("G1_POSITION", {}, {"4h.talib.range_position_pct": 85.0}, {}),
        ("G2_EXTENSION", {}, {"4h.talib.ema20": 95.0, "4h.talib.atr14": 2.0}, {}),
        ("G2_EXTENSION", {}, {"1h.talib.rsi14": 74.0}, {}),
        ("G3_NET_RR", {"target1": Decimal("102.5")}, {}, {}),
        (
            "G4_FEE_RATIO",
            {
                "suggested_entry": Decimal("100"),
                "stop_price": Decimal("99.7"),
                "target1": Decimal("100.7"),
            },
            {"4h.talib.atr14": 0.3, "4h.talib.ema20": 99.9},
            {},
        ),
        ("G5_STOP_WIDTH", {"stop_price": Decimal("99.5")}, {"4h.talib.atr14": 2.0}, {}),
        ("G5_STOP_WIDTH", {"stop_price": Decimal("90.0")}, {"4h.talib.atr14": 2.0}, {}),
        (
            "G6_HEADROOM",
            {},
            {
                "4h.structure.resistances": [
                    PriceZone(
                        center=102.0,
                        band_low=101.8,
                        band_high=102.2,
                        touches=3,
                        last_index=40,
                        role_flipped=False,
                    )
                ]
            },
            {},
        ),
        ("G7_CROWDING", {}, {"sym.crypto.funding_pctl_30d": 0.95}, {}),
        ("G8_NEWS_COOL", {}, {}, {"recent_high_impact_news_ms": 1_700_000_000_000 - 15 * 60_000}),
        ("G9_ANTI_REVENGE", {}, {}, {"last_same_side_stop_ms": 1_700_000_000_000 - 2 * 3_600_000}),
        (
            "G9_ANTI_REVENGE",
            {},
            {},
            {"consecutive_losses": 3, "last_loss_ms": 1_700_000_000_000 - 1000},
        ),
        ("G10_PRICE_DRIFT", {}, {}, {"live_price": Decimal("101.5")}),
        ("G11_CORR_EXP", {}, {}, {"active_same_direction_count": 2}),
        (
            "G12_MIN_LOT_RISK",
            {},
            {},
            {
                "account_equity": Decimal("100"),
                "contract_size": Decimal("1"),
                "min_volume": Decimal("1"),
            },
        ),
    ],
)
def test_entry_gate_rejects_each_violation(
    expected_code: str,
    cand_kw: dict[str, Any],
    feat_kw: dict[str, Any],
    ctx_kw: dict[str, Any],
) -> None:
    """表驱动验证全部 12 项闸门在违规时均能精确拒绝并返回对应错误码。"""
    cand = _baseline_candidate(**cand_kw)
    fv = _baseline_features(**feat_kw)
    ctx_args: dict[str, Any] = {"now_ms": 1_700_000_000_000}
    ctx_args.update(ctx_kw)
    res = evaluate_gate(
        cand,
        fv,
        config=GateConfig(enabled_gates=ALL_GATE_CODES),
        ctx=GateContext(**ctx_args),
    )
    assert res.passed is False
    failed_codes = [c.code for c in res.checks if not c.passed]
    assert expected_code in failed_codes


def test_breakout_retest_never_chases_first_bar_and_triggers_on_retest() -> None:
    """S2 突破回踩：首根刚突破时严禁追单；回踩不破并由 1h 二次收回时精准触发。"""
    step_4h = timeframe_ms("4h")
    step_1h = timeframe_ms("1h")
    assert step_4h is not None and step_1h is not None
    t0 = 1_700_000_000_000

    # 1) 构造 30 根 4h 箱体 [98, 102]，第 30 根放量突破至 104（无回踩）-> 必须返回 None。
    box_4h = [
        {
            "open_time_ms": t0 + i * step_4h,
            "open": "100.0",
            "high": "102.0",
            "low": "98.0",
            "close": "100.5",
            "volume": "1000",
            "closed": True,
        }
        for i in range(30)
    ]
    breakout_bar = {
        "open_time_ms": t0 + 30 * step_4h,
        "open": "101.0",
        "high": "104.5",
        "low": "100.8",
        "close": "104.2",
        "volume": "2500",
        "closed": True,
    }
    bars_1h = [
        {
            "open_time_ms": t0 + i * step_1h,
            "open": "102.0",
            "high": "103.5",
            "low": "101.8",
            "close": "103.3",
            "volume": "500",
            "closed": True,
        }
        for i in range(20)
    ]

    det = BreakoutRetestDetector()
    profile = resolve_scan_profile("swing")
    fv = FeatureVector(
        symbol="BTC-USDT",
        as_of_ms=t0 + 31 * step_4h,
        values={"4h.talib.atr14": 2.0, "1h.talib.close": 103.3, "1h.talib.close_location": 0.88},
    )

    first_bar_bundle = DataBundle(
        symbol="BTC-USDT",
        as_of_ms=t0 + 31 * step_4h,
        bars={
            "4h": BarFrame.from_klines([*box_4h, breakout_bar], timeframe="4h"),
            "1h": BarFrame.from_klines(bars_1h, timeframe="1h"),
        },
    )
    assert (
        det.detect(
            SetupContext(
                symbol="BTC-USDT",
                bundle=first_bar_bundle,
                features=fv,
                regime=MarketRegime.TREND_UP,
                profile=profile,
            )
        )
        is None
    )

    # 2) 追加一根回踩 102.0 不破的 4h K 线 -> 应成功产出 S2 候选。
    retest_bar = {
        "open_time_ms": t0 + 31 * step_4h,
        "open": "104.0",
        "high": "104.1",
        "low": "102.1",
        "close": "103.2",
        "volume": "1100",
        "closed": True,
    }
    retest_bundle = DataBundle(
        symbol="BTC-USDT",
        as_of_ms=t0 + 32 * step_4h,
        bars={
            "4h": BarFrame.from_klines([*box_4h, breakout_bar, retest_bar], timeframe="4h"),
            "1h": BarFrame.from_klines(bars_1h, timeframe="1h"),
        },
    )
    cand = det.detect(
        SetupContext(
            symbol="BTC-USDT",
            bundle=retest_bundle,
            features=fv,
            regime=MarketRegime.TREND_UP,
            profile=profile,
        )
    )
    assert cand is not None
    assert cand.setup_type == "breakout_retest"
    assert cand.direction == "long"
    assert cand.stop_price < cand.suggested_entry < cand.target1


def test_range_reversion_only_in_range_and_scorer_conflict_resolution() -> None:
    """S3 仅在 RANGE 下触发；趋势市禁止抄底；冲突消解按分数与优先级排序。"""
    step_4h = timeframe_ms("4h")
    step_1h = timeframe_ms("1h")
    assert step_4h is not None and step_1h is not None
    t0 = 1_700_000_000_000

    bars_4h = [
        {
            "open_time_ms": t0 + i * step_4h,
            "open": "105.0",
            "high": "112.0" if i % 2 == 0 else "106.0",
            "low": "96.0" if i % 5 == 0 else "100.0",
            "close": "103.0",
            "volume": "1000",
            "closed": True,
        }
        for i in range(40)
    ]
    bars_4h[-1]["low"] = "96.1"
    bars_4h[-1]["close"] = "98.0"
    bars_1h = [
        {
            "open_time_ms": t0 + i * step_1h,
            "open": "97.5",
            "high": "98.5",
            "low": "96.5",
            "close": "98.0",
            "volume": "500",
            "closed": True,
        }
        for i in range(20)
    ]
    bundle = DataBundle(
        symbol="BTC-USDT",
        as_of_ms=t0 + 40 * step_4h,
        bars={
            "4h": BarFrame.from_klines(bars_4h, timeframe="4h"),
            "1h": BarFrame.from_klines(bars_1h, timeframe="1h"),
        },
    )
    fv = FeatureVector(
        symbol="BTC-USDT",
        as_of_ms=t0 + 40 * step_4h,
        values={
            "4h.talib.atr14": 2.0,
            "4h.talib.rsi14": 31.0,
            "4h.talib.range_position_pct": 12.0,
            "4h.talib.pin_bar_bull": True,
            "1h.talib.close": 98.0,
            "1h.talib.volume_ratio": 1.3,
        },
    )
    s3 = RangeReversionDetector()
    # 趋势市严禁触发 S3。
    assert (
        s3.detect(
            SetupContext(
                symbol="BTC-USDT",
                bundle=bundle,
                features=fv,
                regime=MarketRegime.TREND_DOWN,
            )
        )
        is None
    )
    cand = s3.detect(
        SetupContext(
            symbol="BTC-USDT",
            bundle=bundle,
            features=fv,
            regime=MarketRegime.RANGE,
        )
    )
    assert cand is not None
    assert cand.setup_type == "range_reversion"
    assert cand.direction == "long"

    # RuleScorer 与冲突消解测试。
    scorer = RuleScorer()
    score_res = scorer.score(_baseline_candidate(), _baseline_features())
    assert score_res.score >= 70
    assert "trend_alignment" in score_res.breakdown

    c_s1 = _baseline_candidate(signal_id="sig-s1", setup_type="trend_pullback", score=75)
    c_s2 = _baseline_candidate(signal_id="sig-s2", setup_type="breakout_retest", score=75)
    g_ok = evaluate_gate(c_s1, _baseline_features())
    winner, others = resolve_candidate_conflicts([(c_s2, g_ok), (c_s1, g_ok)])
    assert winner is not None
    assert winner[0].signal_id == "sig-s1"
    assert len(others) == 1

    # TrendPullbackDetector 在非趋势市不触发。
    assert (
        TrendPullbackDetector().detect(
            SetupContext(
                symbol="BTC-USDT",
                bundle=bundle,
                features=fv,
                regime=MarketRegime.RANGE,
            )
        )
        is None
    )


def test_intraday_regime_follows_1h_trend_while_swing_stays_strict() -> None:
    """日内模式下允许 1h 主导日内趋势（逆 4h 不锁死），波段模式保持双周期硬共振。"""
    swing = resolve_scan_profile("swing")
    intraday = resolve_scan_profile("intraday")

    # 场景：4h(波段结构/日内大势) 在 EMA50 下方，1h(日内主结构) 已多头排列且 ADX>=20。
    fv_swing = FeatureVector(
        symbol="BTC-USDT",
        as_of_ms=1_700_000_000_000,
        values={
            "1d.talib.close": 90.0,
            "1d.talib.ema50": 100.0,
            "1d.talib.ema50_slope": -0.05,
            "4h.talib.close": 105.0,
            "4h.talib.ema20": 102.0,
            "4h.talib.ema50": 100.0,
            "4h.talib.ema50_slope": 0.05,
            "4h.talib.adx14": 25.0,
            "4h.structure.state": "HH_HL",
        },
    )
    assert classify_regime(fv_swing, profile=swing) is MarketRegime.TRANSITION

    fv_intraday = FeatureVector(
        symbol="BTC-USDT",
        as_of_ms=1_700_000_000_000,
        values={
            "4h.talib.close": 95.0,
            "4h.talib.ema20": 100.0,
            "4h.talib.ema50": 105.0,
            "4h.talib.ema50_slope": -0.05,
            "1h.talib.close": 103.0,
            "1h.talib.ema20": 101.0,
            "1h.talib.ema50": 99.0,
            "1h.talib.ema50_slope": 0.06,
            "1h.talib.adx14": 24.0,
            "1h.structure.state": "MIXED",
        },
    )
    assert classify_regime(fv_intraday, profile=intraday) is MarketRegime.TREND_UP

    # RuleScorer 在日内逆 4h 时仅扣 -5 分，波段逆大势扣 -15 分。
    scorer = RuleScorer()
    cand = _baseline_candidate(direction="long")
    s_intraday = scorer.score(cand, fv_intraday, profile=intraday)
    assert s_intraday.breakdown.get("trend_headwind") == -5


def test_fee_rate_calibration_allows_09pct_move() -> None:
    """校准 fee_rate=0.0004（往返 0.08%）后，0.9% 目标空间可通过 G4_FEE_RATIO（>=0.80%）。"""
    cand = _baseline_candidate(
        suggested_entry=Decimal("100"),
        stop_price=Decimal("99.7"),
        target1=Decimal("100.9"),
    )
    fv = _baseline_features(**{"4h.talib.atr14": 0.3, "4h.talib.ema20": 99.9})
    res = evaluate_gate(cand, fv, config=GateConfig())
    g4 = next(item for item in res.checks if item.code == "G4_FEE_RATIO")
    assert g4.passed is True
    assert g4.threshold == ">=0.80%"


def test_cluster_zones_filters_stale_and_chopped_bands() -> None:
    """_cluster_zones 应剔除陈旧(>96根)和被收盘反复穿越(>=3次)的失效带，保留干净双顶。"""
    import numpy as np

    n = 150
    closes = np.full(n, 99.0, dtype=np.float64)
    # 110 附近干净双顶（仅出现在 120 与 135 根，后续收盘始终在其下方）
    clean_highs = [
        SwingPoint(index=120, open_time_ms=120, price=110.0, rsi=65.0, kind="high"),
        SwingPoint(index=135, open_time_ms=135, price=110.2, rsi=63.0, kind="high"),
    ]
    # 120 附近的陈旧双顶（超过 96 根）
    stale_highs = [
        SwingPoint(index=10, open_time_ms=10, price=120.0, rsi=66.0, kind="high"),
        SwingPoint(index=20, open_time_ms=20, price=120.1, rsi=64.0, kind="high"),
    ]
    # 103 附近的失效横盘带（last_index=130 后被收盘价反复双向穿越 >=3 次）
    choppy_highs = [
        SwingPoint(index=122, open_time_ms=122, price=103.0, rsi=55.0, kind="high"),
        SwingPoint(index=130, open_time_ms=130, price=103.1, rsi=54.0, kind="high"),
    ]
    closes[130] = 102.0
    closes[132] = 104.0  # cross 1
    closes[134] = 101.0  # cross 2
    closes[136] = 105.0  # cross 3
    closes[149] = 99.0

    _, resistances = _cluster_zones(
        [*stale_highs, *clean_highs, *choppy_highs],
        [],
        close=99.0,
        atr=1.0,
        closes=closes,
        up_to_index=149,
        max_age_bars=96,
        max_crosses=3,
    )
    assert len(resistances) == 1
    assert abs(resistances[0].center - 110.1) < 0.2
    assert resistances[0].touches == 2
