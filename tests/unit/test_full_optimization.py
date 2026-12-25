"""全量优化回归测试：429 分类、止损失败重试、15m 非整点回测、过热惩罚与新正交因子。"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import numpy as np
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.modules.agent.auto.job.outcome_tracker import evaluate_signal_outcome
from astra_trade.backend.modules.llm.http_errors import describe_http_error
from astra_trade.backend.modules.market.engine.features import (
    BarFrame,
    DataBundle,
    build_default_feature_registry,
)
from astra_trade.backend.modules.market.engine.features.regime import MarketRegime
from astra_trade.backend.modules.market.engine.features.vector import FeatureVector
from astra_trade.backend.modules.market.engine.setups.base import SetupCandidate
from astra_trade.backend.modules.market.engine.setups.scorer import RuleScorer
from astra_trade.backend.modules.trading.job.stop_loss_monitor import StopLossMonitor
from astra_trade.backend.modules.trading.repository.risk_repository import RiskRepository
from astra_trade.backend.modules.trading.service.risk_service import RiskManager
from astra_trade.common.domain.risk import ProtectionStatus, RiskConfig
from astra_trade.common.domain.trading import PositionSide, PositionSnapshot


def test_http_429_with_code_4011_not_misclassified_as_auth_error() -> None:
    """HTTP 429 且响应体含 code=4011 时不得误判为 API Key 认证失败。"""
    msg = describe_http_error(
        429,
        '{"code":4011,"message":"We\'re sorry, your requests have exceeded the rate limit"}',
    )
    assert "请求过于频繁" in msg
    assert "认证失败" not in msg


def test_outcome_tracker_includes_in_progress_bar_for_mid_hour_signal() -> None:
    """15m 信号在 xx:15 生成时，当前 1h K 线剩余行情必须纳入回测窗口。"""
    t_hour = 1_700_000_400_000
    t_sig = t_hour + 15 * 60_000  # xx:15 生成
    frame = BarFrame.from_klines(
        [
            {
                "open_time_ms": t_hour,
                "open": "100",
                "high": "101",
                "low": "99.5",
                "close": "100.8",
                "volume": "500",
                "closed": True,
            },
            {
                "open_time_ms": t_hour + 3_600_000,
                "open": "100.8",
                "high": "106",
                "low": "100.5",
                "close": "105.5",
                "volume": "800",
                "closed": True,
            },
        ],
        timeframe="1h",
    )
    sig = {
        "signal_id": "sig_mid",
        "direction": "long",
        "suggested_entry": "100",
        "stop_price": "98",
        "target1": "104",
        "created_at_ms": t_sig,
        "valid_until_ms": t_sig + 30 * 60_000,
    }
    res = evaluate_signal_outcome(sig, frame, horizon="4h")
    assert res["entry_touched"] is True
    assert res["hit_t1_first"] is True


def test_rule_scorer_applies_overheat_penalty_and_drops_rr_bonus() -> None:
    """主结构 ADX 过热且乖离偏大时应扣分，且不再发放负相关的 rr_bonus。"""
    cand = SetupCandidate(
        signal_id="sig_ovh",
        dedup_key="BTC:trend_pullback:long:1",
        symbol="BTC-USDT",
        setup_type="trend_pullback",
        direction="long",
        regime=MarketRegime.TREND_UP,
        entry_low=Decimal("99"),
        entry_high=Decimal("101"),
        suggested_entry=Decimal("100"),
        stop_price=Decimal("98"),
        target1=Decimal("108"),
        target2=Decimal("112"),
        rr_t1=Decimal("3.8"),
        reasons=[],
        features_digest={},
        anchor_open_time_ms=1,
        created_at_ms=1,
        valid_until_ms=2,
    )
    fv = FeatureVector(
        symbol="BTC-USDT",
        as_of_ms=1,
        values={
            "1d.talib.close": 100.0,
            "1d.talib.ema20": 98.0,
            "1d.talib.ema50": 95.0,
            "4h.structure.state": "HH_HL",
            "4h.talib.adx14": 40.0,
            "4h.talib.ema20_deviation_atr": 1.3,
            "1h.talib.close_location": 0.85,
        },
    )
    res = RuleScorer().score(cand, fv)
    assert "rr_bonus" not in res.breakdown
    assert res.breakdown.get("trend_overheat") == -15
    assert res.breakdown.get("trigger_close_strength") == 5


async def test_stop_loss_monitor_retries_after_transient_close_failure(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """止损平仓遇瞬时异常时不得永久放弃保护，必须保持 ACTIVE 并在退避后重试。"""
    risk_repo = RiskRepository(session_factory)
    risk_mgr = RiskManager(risk_repo)
    await risk_mgr.update_config(RiskConfig(enable_trading=True))
    prot = await risk_mgr.create_protection(
        strategy_id="str_retry",
        symbol="BTC-USDT",
        position_side="long",
        entry_price=Decimal("100"),
        atr=Decimal("2"),
        stop_loss_price_value=Decimal("98"),
    )
    await risk_mgr.confirm_protection(prot.protection_id)

    class _FlakyEngine:
        def __init__(self) -> None:
            self.calls = 0

        async def positions(self) -> list[PositionSnapshot]:
            return [
                PositionSnapshot(
                    symbol="BTC-USDT",
                    position_side=PositionSide.LONG,
                    margin_mode="cross",
                    direction="long",
                    volume=Decimal("1"),
                    available=Decimal("1"),
                    entry_price=Decimal("100"),
                    mark_price=Decimal("97"),
                    unrealized_pnl=Decimal("-3"),
                    leverage=5,
                    liquidation_price=None,
                    updated_at_ms=0,
                )
            ]

        async def close_position(self, **kwargs: Any) -> Any:
            self.calls += 1
            raise RuntimeError("transient timeout")

    class _LowPrice:
        async def price(self, symbol: str) -> Decimal:
            return Decimal("97")

    eng = _FlakyEngine()
    mon = StopLossMonitor(eng, risk_mgr, _LowPrice())
    await mon.check_once()
    assert eng.calls == 1
    active = await risk_mgr.active_protections()
    assert len(active) == 1
    assert active[0].status is ProtectionStatus.ACTIVE
    assert "重试" in active[0].note


def test_new_orthogonal_factors_vwap_squeeze_and_benchmark_rs() -> None:
    """验证新增 VWAP、BB-KC 挤压、ATR 分位与 BTC 相对强弱插件正常产出特征。"""
    n = 120
    t0 = 1_700_000_000_000
    step = 3_600_000
    rng = np.random.default_rng(42)
    btc_close = 100.0 + np.cumsum(rng.normal(0.05, 0.4, n))
    eth_close = 100.0 + np.cumsum(rng.normal(0.12, 0.5, n))

    def _bars(sym: str, c: np.ndarray) -> BarFrame:
        return BarFrame(
            symbol=sym,
            timeframe="1h",
            open_time_ms=np.arange(n, dtype=np.int64) * step + t0,
            open=c - 0.1,
            high=c + 0.5,
            low=c - 0.5,
            close=c,
            volume=np.full(n, 1000.0, dtype=np.float64),
        )

    bundle = DataBundle(
        symbol="ETH-USDT",
        as_of_ms=t0 + n * step,
        bars={"1h": _bars("ETH-USDT", eth_close), "4h": _bars("ETH-USDT", eth_close)},
        benchmark_bars={"1h": _bars("BTC-USDT", btc_close), "4h": _bars("BTC-USDT", btc_close)},
    )
    reg = build_default_feature_registry(load_optional=False)
    vec = reg.compute(bundle)
    assert vec.get_float("1h.talib.vwap20") is not None
    assert vec.get_float("1h.talib.vwap20_dev_atr") is not None
    assert vec.get_float("1h.talib.bb_width_pct") is not None
    assert isinstance(vec.get("1h.talib.squeeze_on"), bool)
    assert vec.get_float("1h.talib.atr_pctl_60") is not None
    assert vec.get_float("sym.bench.rs_vs_btc_4h") is not None
    assert vec.get_float("sym.bench.rs_vs_btc_24h") is not None
    assert vec.get_float("sym.bench.btc_trend_dir") in {-1.0, 0.0, 1.0}
