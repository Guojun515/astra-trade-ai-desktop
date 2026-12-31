"""阶段 5 单测：Parquet 冷湖归档校验、先归档后裁剪、向量化回测性能与分钟级因子显著性。"""

from __future__ import annotations

import importlib.util
import math
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from astra_trade.backend.infra.db import Base
from astra_trade.backend.modules.market.common import (
    compute_kline_quality_report,
    read_klines_parquet,
    verify_parquet_archive,
    write_klines_parquet,
)
from astra_trade.backend.modules.market.engine.features import (
    BarFrame,
    DataBundle,
    resolve_scan_profile,
)
from astra_trade.backend.modules.market.models.entity import MarketKline  # noqa: F401
from astra_trade.backend.modules.market.repository.market_repository import MarketKlineRepository
from astra_trade.backend.modules.system.job.cleanup import SystemCleanupJob

_ROOT = Path(__file__).resolve().parents[2]


def _load_script(name: str) -> Any:
    script_path = _ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


_backtest_mod = _load_script("backtest_setups")
_eval_mod = _load_script("evaluate_factors")
run_backtest = _backtest_mod.run_backtest
compute_factor_ic_stats = _eval_mod.compute_factor_ic_stats
detect_collinear_pairs = _eval_mod.detect_collinear_pairs


def test_parquet_store_roundtrip_verify_and_quality(tmp_path: Path) -> None:
    """验证 Parquet 按月分区幂等写入、回读校验与质量报告（缺口/零振幅）。"""
    base_ms = 1_700_000_000_000
    rows = [
        {
            "exchange": "htx",
            "symbol": "BTC-USDT",
            "timeframe": "1min",
            "open_time_ms": base_ms,
            "open": "50000",
            "high": "50100",
            "low": "49900",
            "close": "50050",
            "volume": "10",
            "closed": True,
        },
        {
            "exchange": "htx",
            "symbol": "BTC-USDT",
            "timeframe": "1min",
            "open_time_ms": base_ms + 180_000,  # 故意跳过 2 根形成缺口
            "open": "50050",
            "high": "50050",  # 零振幅
            "low": "50050",
            "close": "50050",
            "volume": "0",
            "closed": True,
        },
    ]
    info = write_klines_parquet(tmp_path, rows)
    assert info["rows_written"] == 2

    ok, err = verify_parquet_archive(tmp_path, rows)
    assert ok is True and err == ""

    # 校验缺失记录时必须返回 False
    missing_ok, missing_err = verify_parquet_archive(
        tmp_path,
        [*rows, {**rows[0], "open_time_ms": base_ms + 60_000}],
    )
    assert missing_ok is False and "缺失" in missing_err

    loaded = read_klines_parquet(tmp_path, "BTC-USDT", "1min")
    assert len(loaded) == 2

    report = compute_kline_quality_report(loaded, step_ms=60_000)
    assert report["bar_count"] == 2
    assert report["gap_count"] == 2
    assert report["flat_bar_count"] == 1
    assert report["flat_bar_ratio"] == 0.5


@pytest.mark.asyncio
async def test_cleanup_aborts_prune_when_archive_fails() -> None:
    """归档失败或抛异常时严禁调用热表裁剪回调。"""
    pruned = 0

    async def _fail_archive(_cutoff: int) -> tuple[bool, int, str]:
        return False, 0, "disk full"

    async def _raise_archive(_cutoff: int) -> tuple[bool, int, str]:
        raise OSError("io error")

    async def _ok_archive(_cutoff: int) -> tuple[bool, int, str]:
        return True, 10, ""

    async def _prune(_cutoff: int) -> int:
        nonlocal pruned
        pruned += 1
        return 10

    async def _noop() -> None:
        return None

    job_fail = SystemCleanupJob(
        market_history_archiver=_fail_archive,
        market_history_pruner=_prune,
        memory_shrinker=_noop,
    )
    res_fail = await job_fail.run_once(now_ms=10**13)
    assert res_fail.archived_before_prune is False
    assert res_fail.deleted_market_klines == 0
    assert "disk full" in res_fail.archive_error
    assert pruned == 0

    job_err = SystemCleanupJob(
        market_history_archiver=_raise_archive,
        market_history_pruner=_prune,
        memory_shrinker=_noop,
    )
    res_err = await job_err.run_once(now_ms=10**13)
    assert res_err.deleted_market_klines == 0
    assert pruned == 0

    job_ok = SystemCleanupJob(
        market_history_archiver=_ok_archive,
        market_history_pruner=_prune,
        memory_shrinker=_noop,
    )
    res_ok = await job_ok.run_once(now_ms=10**13)
    assert res_ok.archived_before_prune is True
    assert res_ok.deleted_market_klines == 10
    assert pruned == 1


@pytest.mark.asyncio
async def test_market_repo_list_closed_before_honors_min_keep() -> None:
    """list_closed_before 应与 prune_closed 保持相同的序列保底截断语义。"""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sf = async_sessionmaker(engine, expire_on_commit=False)
    repo = MarketKlineRepository(sf)

    bars = [
        {
            "exchange": "htx",
            "symbol": "ETH-USDT",
            "timeframe": "15min",
            "open_time_ms": 1_700_000_000_000 + i * 900_000,
            "open": "2000",
            "high": "2010",
            "low": "1990",
            "close": "2005",
            "volume": "5",
            "closed": True,
        }
        for i in range(10)
    ]
    await repo.upsert_many(bars)

    candidates = await repo.list_closed_before(
        1_700_000_000_000 + 20 * 900_000, min_keep_per_series=6
    )
    assert len(candidates) == 4
    await engine.dispose()


def test_vectorized_backtest_and_factor_significance() -> None:
    """验证向量化回测输出结构、Walk-Forward 切分，以及因子 IC t-stat/p-value 与共线性检测。"""
    n = 180
    base_ms = 1_700_000_000_000
    klines: list[dict[str, Any]] = []
    price = 2000.0
    for i in range(n):
        price *= 1.0 + 0.002 * math.sin(i / 8.0) + 0.0005
        klines.append(
            {
                "open_time_ms": base_ms + i * 900_000,
                "open": f"{price * 0.999:.4f}",
                "high": f"{price * 1.003:.4f}",
                "low": f"{price * 0.997:.4f}",
                "close": f"{price:.4f}",
                "volume": "100",
                "closed": True,
            }
        )
    profile = resolve_scan_profile("intraday")
    bars = {
        tf: BarFrame.from_klines(klines, symbol="ETH-USDT", timeframe=tf)
        for tf in profile.timeframes
    }
    bundle = DataBundle(symbol="ETH-USDT", as_of_ms=int(klines[-1]["open_time_ms"]), bars=bars)

    report = run_backtest(bundle, profile, warmup_bars=60)
    assert report["bars"] == n
    assert "cost_model" in report
    assert "walk_forward" in report
    assert "in_sample" in report["walk_forward"]
    assert "out_of_sample" in report["walk_forward"]
    assert report["elapsed_seconds"] < 5.0

    # 因子显著性与共线性
    rng = np.random.default_rng(42)
    x = rng.normal(size=200)
    y = 0.6 * x + rng.normal(scale=0.5, size=200)
    stats = compute_factor_ic_stats(x, y)
    assert float(stats["t_stat"]) > 5.0
    assert float(stats["p_value"]) < 0.001

    collinear = detect_collinear_pairs(
        {"a": x, "b": x * 2.0 + 1.0, "c": rng.normal(size=200)},
        ["a", "b", "c"],
        threshold=0.85,
    )
    assert len(collinear) == 1
    assert {collinear[0]["factor_a"], collinear[0]["factor_b"]} == {"a", "b"}
