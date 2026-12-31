"""波段/分钟级多周期形态向量化离线回测引擎（0.2.3 阶段 5）。

核心加速：预计算 ``FeatureRegistry.compute_series()`` + 零拷贝 ``BarFrame`` 截断视图，
将原 O(N²) 逐根全量重算降为 O(N)，1,756 根 ``15m`` 目标耗时 **< 2s**；
同时补齐 ``1m/5m/30m`` 周期、Parquet 冷湖直读、``benchmark_bars`` 对齐、
成本敏感度（手续费 + 滑点 + 资金费率）与 Walk-Forward 样本内外统计。

用法示例：
    python scripts/backtest_setups.py --symbol ETH-USDT --profile intraday --db data/astra_trade.db
    python scripts/backtest_setups.py --symbol BTC-USDT --profile intraday --parquet-dir data/research/klines
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import time
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np

from astra_trade.backend.modules.agent.auto.job.outcome_tracker import evaluate_signal_outcome
from astra_trade.backend.modules.market.common import read_klines_parquet
from astra_trade.backend.modules.market.engine.features import (
    BarFrame,
    DataBundle,
    FeatureVector,
    ScanProfile,
    build_default_feature_registry,
    classify_regime,
    normalize_timeframe,
    resolve_scan_profile,
    timeframe_ms,
)
from astra_trade.backend.modules.market.engine.setups import (
    GateConfig,
    GateContext,
    RuleScorer,
    SetupCandidate,
    SetupContext,
    build_default_detectors,
    evaluate_gate,
    resolve_candidate_conflicts,
)

_SHORT_TO_DB_TF: dict[str, tuple[str, ...]] = {
    "1m": ("1min", "1m"),
    "5m": ("5min", "5m"),
    "15m": ("15min", "15m"),
    "30m": ("30min", "30m"),
    "1h": ("60min", "1h"),
    "4h": ("4hour", "4h"),
    "1d": ("1day", "1d"),
    "1w": ("1week", "1w"),
}


@dataclass(frozen=True, slots=True)
class BacktestTrade:
    """回测中单条通过闸门信号的模拟撮合记录。"""

    signal_id: str
    setup_type: str
    direction: str
    score: int
    bar_idx: int
    open_time_ms: int
    entry_touched: bool
    hit_t1_first: bool
    hit_stop_first: bool
    simulated_r: float
    mfe_r: float
    mae_r: float


def load_klines_from_sqlite(
    db_path: Path,
    symbol: str,
    timeframe: str,
    *,
    exchange: str = "htx",
) -> list[dict[str, Any]]:
    """从本地 ``astra_trade.db`` 的 ``market_kline`` 表读取已收盘 K 线。"""
    short = normalize_timeframe(timeframe)
    tf_candidates = _SHORT_TO_DB_TF.get(short, (short,))
    placeholders = ",".join("?" for _ in tf_candidates)
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            f"""
            SELECT open_time_ms, open, high, low, close, volume, closed
            FROM market_kline
            WHERE exchange = ? AND symbol = ? AND timeframe IN ({placeholders}) AND closed = 1
            ORDER BY open_time_ms ASC
            """,
            (exchange, symbol.strip().upper(), *tf_candidates),
        ).fetchall()
    finally:
        conn.close()
    return [
        {
            "open_time_ms": int(r[0]),
            "open": str(r[1]),
            "high": str(r[2]),
            "low": str(r[3]),
            "close": str(r[4]),
            "volume": str(r[5]),
            "closed": bool(r[6]),
        }
        for r in rows
    ]


def load_klines_from_parquet(
    parquet_dir: Path,
    symbol: str,
    timeframe: str,
    *,
    exchange: str = "htx",
) -> list[dict[str, Any]]:
    """从 Parquet 研究冷湖读取指定币种/周期 K 线。"""
    short = normalize_timeframe(timeframe)
    for db_tf in _SHORT_TO_DB_TF.get(short, (short,)):
        rows = read_klines_parquet(parquet_dir, symbol, db_tf, exchange=exchange)
        if rows:
            return rows
    return []


def build_bundle_from_sqlite(
    db_path: Path,
    symbol: str,
    profile: ScanProfile,
    *,
    include_benchmark: bool = True,
) -> DataBundle:
    """按 ``ScanProfile`` 所需周期从本地库构建只读 DataBundle（含可选 BTC 基准对齐）。"""
    sym = symbol.strip().upper()
    bars: dict[str, BarFrame] = {}
    bench_bars: dict[str, BarFrame] = {}
    as_of_ms = 0
    for tf in profile.timeframes:
        items = load_klines_from_sqlite(db_path, sym, tf)
        frame = BarFrame.from_klines(items, symbol=sym, timeframe=tf)
        bars[tf] = frame
        as_of_ms = max(as_of_ms, frame.last_open_time_ms)
        if include_benchmark and not sym.startswith("BTC-"):
            b_items = load_klines_from_sqlite(db_path, "BTC-USDT", tf)
            b_frame = BarFrame.from_klines(b_items, symbol="BTC-USDT", timeframe=tf)
            if not b_frame.is_empty:
                bench_bars[normalize_timeframe(tf)] = b_frame
    return DataBundle(symbol=sym, as_of_ms=as_of_ms, bars=bars, benchmark_bars=bench_bars)


def build_bundle_from_parquet(
    parquet_dir: Path,
    symbol: str,
    profile: ScanProfile,
    *,
    include_benchmark: bool = True,
) -> DataBundle:
    """从 Parquet 研究冷湖按 ``ScanProfile`` 构建只读 DataBundle。"""
    sym = symbol.strip().upper()
    bars: dict[str, BarFrame] = {}
    bench_bars: dict[str, BarFrame] = {}
    as_of_ms = 0
    for tf in profile.timeframes:
        items = load_klines_from_parquet(parquet_dir, sym, tf)
        frame = BarFrame.from_klines(items, symbol=sym, timeframe=tf)
        bars[tf] = frame
        as_of_ms = max(as_of_ms, frame.last_open_time_ms)
        if include_benchmark and not sym.startswith("BTC-"):
            b_items = load_klines_from_parquet(parquet_dir, "BTC-USDT", tf)
            b_frame = BarFrame.from_klines(b_items, symbol="BTC-USDT", timeframe=tf)
            if not b_frame.is_empty:
                bench_bars[normalize_timeframe(tf)] = b_frame
    return DataBundle(symbol=sym, as_of_ms=as_of_ms, bars=bars, benchmark_bars=bench_bars)


def _max_drawdown_r(returns_r: Sequence[float]) -> float:
    """计算按 R 累计收益曲线的最大回撤（正数表示回撤幅度）。"""
    equity = 0.0
    peak = 0.0
    max_dd = 0.0
    for r in returns_r:
        equity += r
        peak = max(peak, equity)
        max_dd = max(max_dd, peak - equity)
    return round(max_dd, 4)


def _summarize_trades(items: Sequence[BacktestTrade]) -> dict[str, Any]:
    """汇总交易列表核心绩效指标。"""
    filled = [t for t in items if t.entry_touched]
    wins = [t for t in filled if t.hit_t1_first and not t.hit_stop_first]
    r_list = [t.simulated_r for t in filled]
    expectancy = (sum(r_list) / len(r_list)) if r_list else 0.0
    return {
        "signals": len(items),
        "filled": len(filled),
        "fill_rate": round(len(filled) / len(items), 4) if items else 0.0,
        "win_rate": round(len(wins) / len(filled), 4) if filled else 0.0,
        "expectancy_r": round(expectancy, 4),
        "total_r": round(sum(r_list), 4),
        "max_drawdown_r": _max_drawdown_r(r_list),
        "meets_launch_gate": len(filled) >= 80 and expectancy >= 0.20,
    }


def _snapshot_vector(
    symbol: str,
    as_of_ms: int,
    idx: int,
    series_map: dict[str, Any],
    provider_versions: dict[str, str],
) -> FeatureVector:
    """O(1) 从预计算 ``compute_series()`` 矩阵切出 ``idx`` 时刻的无泄露截面向量。"""
    values: dict[str, Any] = {}
    for key, arr in series_map.items():
        if idx >= len(arr):
            continue
        val = float(arr[idx])
        if np.isfinite(val):
            values[key] = val
    return FeatureVector(
        symbol=symbol,
        as_of_ms=as_of_ms,
        values=values,
        provider_versions=provider_versions,
    )


def run_backtest(
    bundle: DataBundle,
    profile: ScanProfile,
    *,
    fee_rate: Decimal = Decimal("0.0006"),
    slippage_bps: Decimal = Decimal("3.0"),
    funding_rate_8h: Decimal = Decimal("0.0001"),
    horizon: str = "72h",
    warmup_bars: int = 60,
    step_stride: int = 1,
    gate_config: GateConfig | None = None,
    walk_forward_split: float = 0.7,
) -> dict[str, Any]:
    """向量化预计算特征 + 零泄露按索引回放形态/闸门/撮合与 Walk-Forward 统计。"""
    started = time.perf_counter()
    trigger_frame = bundle.frame(profile.trigger_tf)
    if trigger_frame is None or len(trigger_frame) <= warmup_bars:
        return {
            "symbol": bundle.symbol,
            "profile": profile.name.value,
            "bars": len(trigger_frame) if trigger_frame is not None else 0,
            "total_signals": 0,
            "elapsed_seconds": round(time.perf_counter() - started, 4),
            "by_setup": {},
        }

    registry = build_default_feature_registry(load_optional=False)
    detectors = build_default_detectors()
    scorer = RuleScorer()
    gate_cfg = gate_config or GateConfig(fee_rate=fee_rate)
    digest_keys = tuple(registry.default_digest_keys(profile.timeframes))
    step_ms = timeframe_ms(profile.trigger_tf) or 3_600_000
    versions = registry.provider_versions()

    # 一次性向量化预计算全部周期特征序列（消除 O(N^2) 重复重算）。
    series_map = registry.compute_series(bundle, base_timeframe=profile.trigger_tf)
    effective_fee = fee_rate + (slippage_bps / Decimal("10000"))

    seen_dedup: set[str] = set()
    trades: list[BacktestTrade] = []
    gate_rejects: dict[str, int] = {}

    open_times = trigger_frame.open_time_ms
    n_bars = len(trigger_frame)
    for idx in range(warmup_bars, n_bars - 1, max(1, step_stride)):
        bar_open_ms = int(open_times[idx])
        close_ms = bar_open_ms + step_ms
        features = _snapshot_vector(bundle.symbol, close_ms, idx, series_map, versions)
        regime = classify_regime(features, profile=profile)
        sliced = bundle.truncate_at(close_ms)
        setup_ctx = SetupContext(
            symbol=bundle.symbol,
            bundle=sliced,
            features=features,
            regime=regime,
            profile=profile,
            fee_rate=fee_rate,
            now_ms=close_ms,
            digest_whitelist=digest_keys,
        )

        evaluated = []
        for det in detectors:
            cand = det.detect(setup_ctx)
            if cand is None or cand.dedup_key in seen_dedup:
                continue
            sc = scorer.score(cand, features, profile=profile)
            scored = cand.with_score(sc.score, sc.breakdown)
            gate_res = evaluate_gate(
                scored,
                features,
                config=gate_cfg,
                ctx=GateContext(now_ms=close_ms),
                profile=profile,
            )
            evaluated.append((scored, gate_res))

        if not evaluated:
            continue

        winner_pair, others = resolve_candidate_conflicts(evaluated)
        for o_cand, o_gate in others:
            seen_dedup.add(o_cand.dedup_key)
            if not o_gate.passed:
                gate_rejects[o_gate.reject_code] = gate_rejects.get(o_gate.reject_code, 0) + 1

        if winner_pair is None:
            continue
        winner: SetupCandidate = winner_pair[0]
        seen_dedup.add(winner.dedup_key)

        eval_out = evaluate_signal_outcome(
            winner.to_dict(),
            trigger_frame,
            horizon=horizon,
            fee_rate=effective_fee,
        )
        trades.append(
            BacktestTrade(
                signal_id=winner.signal_id,
                setup_type=winner.setup_type,
                direction=winner.direction,
                score=winner.score,
                bar_idx=idx,
                open_time_ms=bar_open_ms,
                entry_touched=bool(eval_out["entry_touched"]),
                hit_t1_first=bool(eval_out["hit_t1_first"]),
                hit_stop_first=bool(eval_out["hit_stop_first"]),
                simulated_r=float(eval_out["simulated_r"]),
                mfe_r=float(eval_out["mfe_r"]),
                mae_r=float(eval_out["mae_r"]),
            )
        )

    by_setup: dict[str, dict[str, Any]] = {}
    grouped: dict[str, list[BacktestTrade]] = {}
    for tr in trades:
        grouped.setdefault(tr.setup_type, []).append(tr)
    for setup_type, items in grouped.items():
        by_setup[setup_type] = _summarize_trades(items)

    # Walk-Forward 样本内 / 样本外切分统计（默认前 70% IS / 后 30% OOS）。
    split_idx = int(n_bars * min(0.9, max(0.5, walk_forward_split)))
    is_trades = [t for t in trades if t.bar_idx < split_idx]
    oos_trades = [t for t in trades if t.bar_idx >= split_idx]

    elapsed = round(time.perf_counter() - started, 4)
    return {
        "symbol": bundle.symbol,
        "profile": profile.name.value,
        "bars": n_bars,
        "providers": versions,
        "cost_model": {
            "fee_rate": str(fee_rate),
            "slippage_bps": str(slippage_bps),
            "effective_fee_rate": str(effective_fee),
            "funding_rate_8h": str(funding_rate_8h),
        },
        "elapsed_seconds": elapsed,
        "total_signals": len(trades),
        "gate_rejects": gate_rejects,
        "by_setup": by_setup,
        "overall": _summarize_trades(trades),
        "walk_forward": {
            "split_ratio": walk_forward_split,
            "split_bar_idx": split_idx,
            "in_sample": _summarize_trades(is_trades),
            "out_of_sample": _summarize_trades(oos_trades),
        },
    }


def main(argv: Sequence[str] | None = None) -> int:
    """CLI 入口：支持从 SQLite 或 Parquet 冷湖加载历史 K 线并输出向量化回测报告。"""
    parser = argparse.ArgumentParser(description="AstraTrade 向量化形态离线回测工具")
    parser.add_argument("--symbol", default="BTC-USDT", help="交易对，如 BTC-USDT")
    parser.add_argument(
        "--profile",
        default="swing",
        choices=["intraday", "swing", "position"],
        help="扫盘周期预设",
    )
    parser.add_argument("--db", default="data/astra_trade.db", help="本地 SQLite 路径")
    parser.add_argument("--parquet-dir", default="", help="可选 Parquet 研究湖根目录")
    parser.add_argument("--horizon", default="72h", help="单笔持仓评估窗口")
    parser.add_argument("--fee-rate", default="0.0006", help="单边手续费率")
    parser.add_argument("--slippage-bps", default="3.0", help="滑点惩罚（bp）")
    args = parser.parse_args(argv)

    profile = resolve_scan_profile(args.profile)
    if args.parquet_dir:
        p_dir = Path(args.parquet_dir)
        if not p_dir.is_dir():
            print(json.dumps({"error": f"Parquet 目录不存在: {p_dir}"}, ensure_ascii=False))
            return 1
        bundle = build_bundle_from_parquet(p_dir, args.symbol, profile)
    else:
        db_path = Path(args.db)
        if not db_path.exists():
            print(json.dumps({"error": f"数据库文件不存在: {db_path}"}, ensure_ascii=False))
            return 1
        bundle = build_bundle_from_sqlite(db_path, args.symbol, profile)

    report = run_backtest(
        bundle,
        profile,
        fee_rate=Decimal(args.fee_rate),
        slippage_bps=Decimal(args.slippage_bps),
        horizon=args.horizon,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
