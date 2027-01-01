"""阶段 A 信号域仓储（SignalRepository）与 Alembic 双向迁移测试。"""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.modules.agent.repository.signal_repository import SignalRepository
from astra_trade.common.config.settings import get_settings


def _sample_signal(
    signal_id: str,
    *,
    dedup_key: str,
    status: str = "candidate",
    setup_type: str = "trend_pullback",
) -> dict[str, object]:
    return {
        "signal_id": signal_id,
        "dedup_key": dedup_key,
        "symbol": "BTC-USDT",
        "setup_type": setup_type,
        "direction": "long",
        "regime": "TREND_UP",
        "score": 76,
        "entry_low": "44100",
        "entry_high": "44300",
        "suggested_entry": "44200",
        "stop_price": "43300",
        "target1": "46400",
        "target2": "48000",
        "rr_t1": "2.35",
        "status": status,
        "reasons": ["4h 回踩 EMA20", "1h 阳线收复"],
        "score_breakdown": {"base": 50, "1d_alignment": 10},
        "gate": [{"code": "G1_POSITION", "passed": True}],
        "features": {"4h": {"rsi14": 46.2}},
        "feature_set": {"talib": "1.0.0", "structure": "1.0.0", "crypto": "1.0.0"},
        "anchor_open_time_ms": 1_700_000_000_000,
        "created_at_ms": 1_700_003_600_000,
        "valid_until_ms": 1_700_014_400_000,
    }


async def test_signal_repository_lifecycle_and_performance(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证信号落库、去重、原子状态迁移、结果回填与期望 R 聚合。"""
    repo = SignalRepository(session_factory)

    created = await repo.create_signal(
        _sample_signal("sig-1", dedup_key="BTC-USDT:trend_pullback:long:100")
    )
    assert created["signal_id"] == "sig-1"
    assert created["feature_set"]["talib"] == "1.0.0"
    assert await repo.exists_dedup_key("BTC-USDT:trend_pullback:long:100") is True
    assert await repo.exists_dedup_key("BTC-USDT:trend_pullback:long:999") is False

    # 前置状态不匹配时原子迁移必须返回 False。
    assert (
        await repo.transition_status(
            "sig-1", new_status="filled", expected_statuses=["pending_entry"]
        )
        is False
    )
    assert (
        await repo.transition_status(
            "sig-1",
            new_status="approved",
            expected_statuses=["candidate"],
            decision_id="dec-1",
            llm_confidence=0.82,
            size_factor=0.75,
        )
        is True
    )
    fetched = await repo.get_signal("sig-1")
    assert fetched is not None
    assert fetched["status"] == "approved"
    assert fetched["decision_id"] == "dec-1"
    assert fetched["size_factor"] == "0.75"

    # 再插入一条被 LLM 否决的信号与一条被闸门拒绝的信号，验证归因聚合。
    await repo.create_signal(
        _sample_signal("sig-2", dedup_key="BTC-USDT:trend_pullback:long:200", status="vetoed")
    )
    await repo.create_signal(
        _sample_signal(
            "sig-3",
            dedup_key="BTC-USDT:breakout_retest:long:300",
            status="gate_rejected",
            setup_type="breakout_retest",
        )
    )

    needing = await repo.list_signals_needing_outcome(
        horizon="24h", created_before_ms=1_700_090_000_000
    )
    assert {item["signal_id"] for item in needing} == {"sig-1", "sig-2", "sig-3"}

    await repo.upsert_outcome(
        {
            "signal_id": "sig-1",
            "horizon": "24h",
            "entry_touched": True,
            "mfe_r": "2.6",
            "mae_r": "0.3",
            "hit_t1_first": True,
            "hit_stop_first": False,
            "simulated_r": "2.1",
        }
    )
    await repo.upsert_outcome(
        {
            "signal_id": "sig-2",
            "horizon": "24h",
            "entry_touched": True,
            "mfe_r": "0.2",
            "mae_r": "1.1",
            "hit_t1_first": False,
            "hit_stop_first": True,
            "simulated_r": "-1.0",
        }
    )
    await repo.upsert_outcome(
        {
            "signal_id": "sig-3",
            "horizon": "24h",
            "entry_touched": True,
            "mfe_r": "0.1",
            "mae_r": "1.2",
            "hit_t1_first": False,
            "hit_stop_first": True,
            "simulated_r": "-1.0",
        }
    )

    assert (
        await repo.list_signals_needing_outcome(horizon="24h", created_before_ms=1_700_090_000_000)
        == []
    )
    perf = await repo.summarize_performance(horizon="24h")
    assert perf["total_evaluated"] == 3
    assert perf["llm_vetoed_count"] == 1
    assert perf["llm_vetoed_avg_r"] == -1.0
    assert perf["gate_rejected_count"] == 1
    assert perf["by_setup"]["trend_pullback"]["win_rate"] == 0.5


async def test_setup_config_and_factor_report(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证扫盘配置默认波段影子模式、可自定义更新与因子报告写入。"""
    repo = SignalRepository(session_factory)
    cfg = await repo.get_setup_config()
    assert cfg["mode"] == "off"
    assert cfg["scan_profile"] == "swing"
    assert cfg["trigger_timeframe"] == "1h"

    updated = await repo.update_setup_config(
        {
            "mode": "live",
            "scan_profile": "intraday",
            "trend_timeframe": "4h",
            "structure_timeframe": "1h",
            "trigger_timeframe": "15m",
            "min_score": 65,
            "symbols": ["btc-usdt", "ETH-USDT", "BTC-USDT"],
            "symbol_overrides": {"DOGE-USDT": {"scan_profile": "intraday"}},
        }
    )
    assert updated["mode"] == "live"
    assert updated["trigger_timeframe"] == "15m"
    assert updated["symbols"] == ["BTC-USDT", "ETH-USDT"]
    assert updated["symbol_overrides"]["DOGE-USDT"]["scan_profile"] == "intraday"

    await repo.update_setup_config(
        {"symbols": ["ETH-USDT", "SOL-USDT"]},
        exchange_id=1,
        account_id=2,
    )
    assert await repo.list_watched_symbols() == ["BTC-USDT", "ETH-USDT", "SOL-USDT"]

    await repo.add_factor_report(
        {
            "provider_namespace": "talib",
            "feature_key": "4h.talib.adx14",
            "symbol": "BTC-USDT",
            "horizon": "24h",
            "sample_size": 120,
            "ic_mean": "0.085",
            "rank_ic_mean": "0.091",
            "ic_ir": "1.25",
            "top_bottom_spread_r": "0.42",
        }
    )


def test_alembic_upgrade_and_downgrade_swing_signals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证新 Alembic 迁移 c2e4a6f8b013 支持平滑升级与完整回滚。"""
    monkeypatch.setenv("ASTRA_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    db_file = tmp_path / "astra_trade.db"
    cfg = Config("alembic.ini")
    cfg.attributes["configure_logger"] = False
    try:
        command.upgrade(cfg, "head")
        engine = create_engine(f"sqlite:///{db_file.as_posix()}")
        try:
            insp = inspect(engine)
            tables = set(insp.get_table_names())
            assert {"market_signal", "signal_outcome", "setup_config", "factor_report"} <= tables
            risk_cols = {col["name"] for col in insp.get_columns("risk_config")}
            assert "risk_per_trade_pct" not in risk_cols
            direct_cols = {col["name"] for col in insp.get_columns("strategy_direct_config")}
            assert {"entry_type", "entry_price", "stop_loss_price", "signal_id"} <= direct_cols
            setup_cols = {col["name"] for col in insp.get_columns("setup_config")}
            assert "symbols_json" in setup_cols
        finally:
            engine.dispose()

        command.downgrade(cfg, "b1d3e5f7a902")
        command.upgrade(cfg, "head")
    finally:
        get_settings.cache_clear()
