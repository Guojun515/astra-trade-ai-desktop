"""波段/多周期形态离线回测与撮合模拟引擎（阶段 B 完整版）。

复用与实盘完全一致的 ``FeatureRegistry``、``classify_regime``、S1/S2/S3 检测器、
``RuleScorer``、12 项 ``EntryGate`` 与悲观同根仲裁撮合器，输出各形态的样本数、
成交率、胜率、平均净 R、期望值与最大回撤。

用法示例：
    python scripts/backtest_setups.py --symbol BTC-USDT --profile swing --db data/astra_trade.db
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from astra_trade.backend.modules.agent.auto.job.outcome_tracker import evaluate_signal_outcome
from astra_trade.backend.modules.market.engine.features import (
    BarFrame,
    DataBundle,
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
    "15m": ("15min", "15m"),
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


def build_bundle_from_sqlite(
    db_path: Path,
    symbol: str,
    profile: ScanProfile,
) -> DataBundle:
    """按 ``ScanProfile`` 所需周期从本地库构建只读 DataBundle。"""
    bars: dict[str, BarFrame] = {}
    as_of_ms = 0
    for tf in profile.timeframes:
        items = load_klines_from_sqlite(db_path, symbol, tf)
        frame = BarFrame.from_klines(items, symbol=symbol, timeframe=tf)
        bars[tf] = frame
        as_of_ms = max(as_of_ms, frame.last_open_time_ms)
    return DataBundle(symbol=symbol.strip().upper(), as_of_ms=as_of_ms, bars=bars)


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


def run_backtest(
    bundle: DataBundle,
    profile: ScanProfile,
    *,
    fee_rate: Decimal = Decimal("0.0006"),
    horizon: str = "72h",
    warmup_bars: int = 60,
    step_stride: int = 1,
) -> dict[str, Any]:
    """逐根无泄露回放特征、形态、12 项闸门与限价撮合，输出分形态统计报告。"""
    trigger_frame = bundle.frame(profile.trigger_tf)
    if trigger_frame is None or len(trigger_frame) <= warmup_bars:
        return {
            "symbol": bundle.symbol,
            "profile": profile.name.value,
            "bars": len(trigger_frame) if trigger_frame is not None else 0,
            "total_signals": 0,
            "by_setup": {},
        }

    registry = build_default_feature_registry(load_optional=False)
    detectors = build_default_detectors()
    scorer = RuleScorer()
    gate_cfg = GateConfig(fee_rate=fee_rate)
    digest_keys = tuple(registry.default_digest_keys(profile.timeframes))
    step_ms = timeframe_ms(profile.trigger_tf) or 3_600_000

    seen_dedup: set[str] = set()
    trades: list[BacktestTrade] = []
    gate_rejects: dict[str, int] = {}

    for idx in range(warmup_bars, len(trigger_frame) - 1, max(1, step_stride)):
        close_ms = int(trigger_frame.open_time_ms[idx]) + step_ms
        sliced = bundle.truncate_at(close_ms)
        features = registry.compute(sliced)
        regime = classify_regime(features, profile=profile)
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

        # 叠加 0.03% 止损滑点惩罚计入评估费率。
        eval_out = evaluate_signal_outcome(
            winner.to_dict(),
            trigger_frame,
            horizon=horizon,
            fee_rate=fee_rate + Decimal("0.0003"),
        )
        trades.append(
            BacktestTrade(
                signal_id=winner.signal_id,
                setup_type=winner.setup_type,
                direction=winner.direction,
                score=winner.score,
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
        filled = [t for t in items if t.entry_touched]
        wins = [t for t in filled if t.hit_t1_first and not t.hit_stop_first]
        r_list = [t.simulated_r for t in filled]
        expectancy = (sum(r_list) / len(r_list)) if r_list else 0.0
        by_setup[setup_type] = {
            "signals": len(items),
            "filled": len(filled),
            "fill_rate": round(len(filled) / len(items), 4) if items else 0.0,
            "win_rate": round(len(wins) / len(filled), 4) if filled else 0.0,
            "expectancy_r": round(expectancy, 4),
            "total_r": round(sum(r_list), 4),
            "max_drawdown_r": _max_drawdown_r(r_list),
            "meets_launch_gate": len(filled) >= 80 and expectancy >= 0.20,
        }

    return {
        "symbol": bundle.symbol,
        "profile": profile.name.value,
        "bars": len(trigger_frame),
        "providers": registry.provider_versions(),
        "total_signals": len(trades),
        "gate_rejects": gate_rejects,
        "by_setup": by_setup,
    }


def main(argv: Sequence[str] | None = None) -> int:
    """CLI 入口：从本地数据库加载历史 K 线并输出完整回测报告。"""
    parser = argparse.ArgumentParser(description="AstraTrade 波段形态离线回测与撮合模拟工具")
    parser.add_argument("--symbol", default="BTC-USDT", help="交易对，如 BTC-USDT")
    parser.add_argument(
        "--profile",
        default="swing",
        choices=["intraday", "swing", "position"],
        help="扫盘周期预设",
    )
    parser.add_argument("--db", default="data/astra_trade.db", help="本地 SQLite 路径")
    parser.add_argument("--horizon", default="72h", help="单笔持仓评估窗口")
    args = parser.parse_args(argv)

    profile = resolve_scan_profile(args.profile)
    db_path = Path(args.db)
    if not db_path.exists():
        print(json.dumps({"error": f"数据库文件不存在: {db_path}"}, ensure_ascii=False))
        return 1

    bundle = build_bundle_from_sqlite(db_path, args.symbol, profile)
    report = run_backtest(bundle, profile, horizon=args.horizon)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
