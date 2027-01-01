"""波段/分钟级多周期形态向量化离线回测引擎（0.2.3 §4.4 / 阶段 5）。

核心特性：
- 预计算 ``FeatureRegistry.compute_series()`` + ``compute_structure_snapshots()``，
  消除逐根全量重算与 per-bar ``bundle.truncate_at()``，1,756 根 ``15m`` 目标耗时 **< 2s**；
- 支持 ``--trend-tf / --structure-tf / --trigger-tf`` 自定义周期与 GateConfig JSON/DB 加载；
- 真实成本模型：Maker/Taker 双边费率、止损滑点（bp）与每 8h 资金费率结算；
- 扩展绩效指标：``profit_factor``、``fee_share``、``funding_pnl``、``net_sharpe`` 与 Walk-Forward；
- 报告 JSON + 成交明细 Parquet 自动保存至 ``<report-dir>/reports/backtests/``。
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np

from astra_trade.backend.modules.market.common import (
    DEFAULT_RESEARCH_ROOT,
    read_klines_parquet,
    write_backtest_report,
)
from astra_trade.backend.modules.market.engine.features import (
    BarFrame,
    DataBundle,
    FeatureVector,
    ScanProfile,
    build_default_feature_registry,
    classify_regime,
    compute_structure_snapshots,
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

_HORIZON_MS: dict[str, int] = {
    "1h": 3_600_000,
    "4h": 14_400_000,
    "24h": 86_400_000,
    "72h": 259_200_000,
    "168h": 604_800_000,
}

_FUNDING_INTERVAL_MS = 8 * 3_600_000
_TREND_NUM_TO_LABEL: dict[float, str] = {1.0: "bullish", -1.0: "bearish", 0.0: "mixed"}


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
    gross_r: float
    fee_r: float
    funding_pnl_r: float
    simulated_r: float
    mfe_r: float
    mae_r: float
    exit_reason: str = ""
    funding_events: int = 0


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
    """从 Parquet 研究冷湖读取指定币种/周期 K 线（支持 ``tf=<short>`` 分区）。"""
    return read_klines_parquet(parquet_dir, symbol, timeframe, exchange=exchange)


def load_gate_config_from_json(path: Path, *, fee_rate: Decimal) -> GateConfig:
    """从 JSON 文件加载 ``GateConfig``（支持闸门行列表或字段字典）。"""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        return GateConfig.from_gate_rows(raw, fee_rate=fee_rate)
    if isinstance(raw, Mapping) and isinstance(raw.get("gates"), list):
        return GateConfig.from_gate_rows(raw["gates"], fee_rate=fee_rate)
    if isinstance(raw, Mapping):
        allowed: dict[str, Callable[[Any], Any]] = {
            "min_score": int,
            "max_position_pct": float,
            "max_range_edge_pct": float,
            "max_ema20_dev_atr": float,
            "max_trigger_rsi_long": float,
            "min_trigger_rsi_short": float,
            "min_rr": lambda v: Decimal(str(v)),
            "min_fee_coverage_multiple": lambda v: Decimal(str(v)),
            "min_stop_atr": float,
            "max_stop_atr": float,
            "min_headroom_r": float,
            "max_funding_pctl_long": float,
            "min_funding_pctl_short": float,
            "news_cooldown_minutes": int,
            "same_side_stop_cooldown_hours": int,
            "loss_streak_cooldown_hours": int,
            "max_consecutive_losses": int,
            "max_drift_atr": float,
            "max_same_direction": int,
            "risk_per_trade_pct": lambda v: Decimal(str(v)),
            "min_lot_risk_cap_multiple": lambda v: Decimal(str(v)),
        }
        kwargs: dict[str, Any] = {"fee_rate": fee_rate}
        for key, caster in allowed.items():
            if key in raw and raw[key] is not None:
                kwargs[key] = caster(raw[key])
        if isinstance(raw.get("enabled_gates"), list):
            kwargs["enabled_gates"] = frozenset(str(c) for c in raw["enabled_gates"])
        return GateConfig(**kwargs)
    return GateConfig(fee_rate=fee_rate)


def load_gate_config_from_sqlite(
    db_path: Path,
    *,
    fee_rate: Decimal,
    profile_id: int | None = None,
) -> GateConfig:
    """从本地 SQLite ``gate_config`` 表加载启用闸门配置。"""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(gate_config)").fetchall()}
        if not cols:
            return GateConfig(fee_rate=fee_rate)
        if profile_id is not None and "profile_id" in cols:
            rows = conn.execute(
                "SELECT gate_code, enabled, priority_order, params_json "
                "FROM gate_config WHERE profile_id = ? ORDER BY priority_order ASC",
                (profile_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT gate_code, enabled, priority_order, params_json "
                "FROM gate_config ORDER BY priority_order ASC"
            ).fetchall()
    finally:
        conn.close()
    parsed: list[dict[str, Any]] = []
    for code, enabled, priority_order, params_json in rows:
        params: dict[str, Any] = {}
        if isinstance(params_json, str) and params_json:
            try:
                loaded = json.loads(params_json)
                if isinstance(loaded, dict):
                    params = loaded
            except ValueError:
                params = {}
        parsed.append(
            {
                "gate_code": str(code),
                "enabled": bool(enabled),
                "priority_order": int(priority_order) if priority_order is not None else None,
                "params": params,
            }
        )
    return (
        GateConfig.from_gate_rows(parsed, fee_rate=fee_rate)
        if parsed
        else GateConfig(fee_rate=fee_rate)
    )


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


def _count_funding_settlements(start_ms: int, end_ms: int) -> int:
    """统计 ``(start_ms, end_ms]`` 区间内跨越 UTC 00/08/16 点的资金费率结算次数。"""
    if end_ms <= start_ms:
        return 0
    return (end_ms // _FUNDING_INTERVAL_MS) - (start_ms // _FUNDING_INTERVAL_MS)


def _simulate_trade_with_costs(
    candidate: SetupCandidate,
    frame: BarFrame,
    *,
    horizon: str,
    maker_fee_rate: Decimal,
    taker_fee_rate: Decimal,
    sl_slippage_bps: Decimal,
    funding_rate_8h: Decimal,
) -> dict[str, Any]:
    """按悲观同根仲裁撮合单笔信号并施加 Maker/Taker 双边费率、止损滑点与 8h 资金费。"""
    created_ms = candidate.created_at_ms
    valid_until_ms = candidate.valid_until_ms
    horizon_ms = _HORIZON_MS.get(horizon, 259_200_000)
    end_ms = created_ms + horizon_ms

    is_long = candidate.direction == "long"
    entry = float(candidate.suggested_entry)
    stop = float(candidate.stop_price)
    t1 = float(candidate.target1)
    t2 = float(candidate.target2) if candidate.target2 is not None else None
    maker_fee = float(maker_fee_rate)
    taker_fee = float(taker_fee_rate)
    sl_slip = float(sl_slippage_bps) / 10_000.0
    fr_8h = float(funding_rate_8h)
    risk = abs(entry - stop)
    if risk <= 1e-12 or frame.is_empty:
        return {
            "entry_touched": False,
            "hit_t1_first": False,
            "hit_stop_first": False,
            "gross_r": 0.0,
            "fee_r": 0.0,
            "funding_pnl_r": 0.0,
            "simulated_r": 0.0,
            "mfe_r": 0.0,
            "mae_r": 0.0,
            "exit_reason": "invalid_risk",
            "funding_events": 0,
        }

    step_ms = timeframe_ms(frame.timeframe) or 3_600_000
    lo_idx = int(np.searchsorted(frame.open_time_ms, created_ms - step_ms, side="right"))
    hi_idx = int(np.searchsorted(frame.open_time_ms, end_ms, side="left"))
    if lo_idx >= hi_idx:
        return {
            "entry_touched": False,
            "hit_t1_first": False,
            "hit_stop_first": False,
            "gross_r": 0.0,
            "fee_r": 0.0,
            "funding_pnl_r": 0.0,
            "simulated_r": 0.0,
            "mfe_r": 0.0,
            "mae_r": 0.0,
            "exit_reason": "no_bars",
            "funding_events": 0,
        }

    # 1. 有效期内限价入场检测（Maker 入场）。
    fill_idx: int | None = None
    for i in range(lo_idx, hi_idx):
        ts = int(frame.open_time_ms[i])
        if ts >= valid_until_ms:
            break
        o = float(frame.open[i])
        h = float(frame.high[i])
        lo = float(frame.low[i])
        if is_long:
            if o <= stop:
                break
            if lo <= entry <= h or o <= entry:
                fill_idx = i
                break
        else:
            if o >= stop:
                break
            if lo <= entry <= h or o >= entry:
                fill_idx = i
                break

    if fill_idx is None:
        return {
            "entry_touched": False,
            "hit_t1_first": False,
            "hit_stop_first": False,
            "gross_r": 0.0,
            "fee_r": 0.0,
            "funding_pnl_r": 0.0,
            "simulated_r": 0.0,
            "mfe_r": 0.0,
            "mae_r": 0.0,
            "exit_reason": "unfilled",
            "funding_events": 0,
        }

    # 2. 成交后逐根扫描：止损 Taker+滑点、止盈 Maker、8h 资金费按剩余仓位结算。
    mfe = 0.0
    mae = 0.0
    hit_t1_first = False
    hit_stop_first = False
    t1_done = False
    active_stop = stop
    be_stop = (
        entry * (1.0 + maker_fee + taker_fee) if is_long else entry * (1.0 - maker_fee - taker_fee)
    )
    rem_weight = 1.0
    gross_r = 0.0
    fee_r = (entry * maker_fee) / risk  # 入场 Maker 手续费
    funding_pnl_r = 0.0
    funding_events = 0
    last_ts = int(frame.open_time_ms[fill_idx])
    exit_reason = "horizon_close"

    def _apply_funding(bar_end_ms: int) -> None:
        nonlocal funding_pnl_r, funding_events, last_ts
        events = _count_funding_settlements(last_ts, bar_end_ms)
        if events > 0:
            # 正资金费率：多头支付（负 PnL），空头收取（正 PnL）。
            signed_rate = -fr_8h if is_long else fr_8h
            funding_pnl_r += events * signed_rate * (entry / risk) * rem_weight
            funding_events += events
        last_ts = max(last_ts, bar_end_ms)

    for i in range(fill_idx, hi_idx):
        bar_open_ms = int(frame.open_time_ms[i])
        bar_end_ms = bar_open_ms + step_ms
        _apply_funding(bar_end_ms)
        h = float(frame.high[i])
        lo = float(frame.low[i])
        if is_long:
            fav = max(0.0, (h - entry) / risk)
            adv = max(0.0, (entry - lo) / risk)
            touched_stop = lo <= active_stop
            touched_t1 = (not t1_done) and (h >= t1)
            touched_t2 = t1_done and (t2 is not None) and (h >= t2)
        else:
            fav = max(0.0, (entry - lo) / risk)
            adv = max(0.0, (h - entry) / risk)
            touched_stop = h >= active_stop
            touched_t1 = (not t1_done) and (lo <= t1)
            touched_t2 = t1_done and (t2 is not None) and (lo <= t2)
        mfe = max(mfe, fav)
        mae = max(mae, adv)

        if touched_stop:
            exec_price = active_stop * (1.0 - sl_slip) if is_long else active_stop * (1.0 + sl_slip)
            pnl = (exec_price - entry) if is_long else (entry - exec_price)
            gross_r += rem_weight * (pnl / risk)
            fee_r += rem_weight * (exec_price * taker_fee) / risk
            if not t1_done:
                hit_stop_first = True
                exit_reason = "stop_loss"
            else:
                exit_reason = "breakeven_stop"
            rem_weight = 0.0
            break

        if touched_t1:
            hit_t1_first = True
            t1_done = True
            part = 1.0 if t2 is None else 0.5
            pnl = (t1 - entry) if is_long else (entry - t1)
            gross_r += part * (pnl / risk)
            fee_r += part * (t1 * maker_fee) / risk
            rem_weight -= part
            active_stop = max(active_stop, be_stop) if is_long else min(active_stop, be_stop)
            if t2 is None:
                exit_reason = "target1"
                break

        if touched_t2 and t2 is not None:
            pnl = (t2 - entry) if is_long else (entry - t2)
            gross_r += rem_weight * (pnl / risk)
            fee_r += rem_weight * (t2 * maker_fee) / risk
            rem_weight = 0.0
            exit_reason = "target2"
            break

    if rem_weight > 0.0:
        last_close = float(frame.close[hi_idx - 1])
        pnl = (last_close - entry) if is_long else (entry - last_close)
        gross_r += rem_weight * (pnl / risk)
        fee_r += rem_weight * (last_close * taker_fee) / risk

    net_r = gross_r - fee_r + funding_pnl_r
    return {
        "entry_touched": True,
        "hit_t1_first": hit_t1_first,
        "hit_stop_first": hit_stop_first,
        "gross_r": round(gross_r, 6),
        "fee_r": round(fee_r, 6),
        "funding_pnl_r": round(funding_pnl_r, 6),
        "simulated_r": round(net_r, 6),
        "mfe_r": round(mfe, 4),
        "mae_r": round(mae, 4),
        "exit_reason": exit_reason,
        "funding_events": funding_events,
    }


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
    """汇总交易列表核心绩效指标（含利润因子、手续费占比、资金费与净夏普）。"""
    filled = [t for t in items if t.entry_touched]
    wins = [t for t in filled if t.hit_t1_first and not t.hit_stop_first]
    r_list = [t.simulated_r for t in filled]
    total_r = sum(r_list)
    expectancy = (total_r / len(r_list)) if r_list else 0.0

    gross_profit = sum(r for r in r_list if r > 0.0)
    gross_loss = abs(sum(r for r in r_list if r < 0.0))
    if gross_loss > 1e-12:
        profit_factor: float | None = round(gross_profit / gross_loss, 4)
    else:
        profit_factor = None

    total_fee_r = sum(t.fee_r for t in filled)
    total_gross_abs = sum(abs(t.gross_r) for t in filled)
    fee_share = round(total_fee_r / total_gross_abs, 4) if total_gross_abs > 1e-12 else 0.0
    funding_pnl = round(sum(t.funding_pnl_r for t in filled), 4)

    if len(r_list) >= 2:
        arr = np.asarray(r_list, dtype=np.float64)
        std = float(np.std(arr, ddof=1))
        net_sharpe = (
            round((float(np.mean(arr)) / std) * math.sqrt(len(r_list)), 4) if std > 1e-12 else 0.0
        )
    else:
        net_sharpe = 0.0

    return {
        "signals": len(items),
        "filled": len(filled),
        "fill_rate": round(len(filled) / len(items), 4) if items else 0.0,
        "win_rate": round(len(wins) / len(filled), 4) if filled else 0.0,
        "expectancy_r": round(expectancy, 4),
        "total_r": round(total_r, 4),
        "max_drawdown_r": _max_drawdown_r(r_list),
        "profit_factor": profit_factor,
        "fee_share": fee_share,
        "funding_pnl": funding_pnl,
        "net_sharpe": net_sharpe,
        "meets_launch_gate": len(filled) >= 80 and expectancy >= 0.20,
    }


def _snapshot_vector(
    symbol: str,
    as_of_ms: int,
    idx: int,
    series_map: dict[str, Any],
    struct_snaps: Mapping[str, list[dict[str, Any] | None]],
    provider_versions: dict[str, str],
) -> FeatureVector:
    """O(1) 从预计算特征矩阵与结构快照中组装 ``idx`` 时刻的无泄露截面向量。"""
    values: dict[str, Any] = {}
    for key, arr in series_map.items():
        if idx >= len(arr):
            continue
        val = float(arr[idx])
        if not np.isfinite(val):
            continue
        if key.endswith(".talib.trend"):
            values[key] = _TREND_NUM_TO_LABEL.get(val, "mixed")
        else:
            values[key] = val
    for tf, snaps in struct_snaps.items():
        if idx >= len(snaps):
            continue
        snap = snaps[idx]
        if snap is None:
            continue
        for s_key, s_val in snap.items():
            values[f"{tf}.structure.{s_key}"] = s_val
    return FeatureVector(
        symbol=symbol,
        as_of_ms=as_of_ms,
        values=values,
        provider_versions=provider_versions,
    )


def _slice_bundle_by_close(bundle: DataBundle, close_ms: int) -> DataBundle:
    """零拷贝切分多周期 BarFrame（仅使用 ``np.searchsorted``，不重建衍生品字典）。"""
    sliced_bars = {tf: frame.slice_closed_at(close_ms) for tf, frame in bundle.bars.items()}
    return DataBundle(
        symbol=bundle.symbol,
        as_of_ms=close_ms,
        bars=sliced_bars,
        benchmark_bars=bundle.benchmark_bars,
    )


def run_backtest(
    bundle: DataBundle,
    profile: ScanProfile,
    *,
    maker_fee_rate: Decimal = Decimal("0.0002"),
    taker_fee_rate: Decimal = Decimal("0.0006"),
    sl_slippage_bps: Decimal = Decimal("3.0"),
    funding_rate_8h: Decimal = Decimal("0.0001"),
    horizon: str = "72h",
    warmup_bars: int = 60,
    step_stride: int = 1,
    gate_config: GateConfig | None = None,
    walk_forward_split: float = 0.7,
) -> dict[str, Any]:
    """向量化预计算特征与结构快照 + 零泄露按索引回放形态/闸门/撮合。"""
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
            "overall": _summarize_trades([]),
        }

    registry = build_default_feature_registry(load_optional=False)
    detectors = build_default_detectors()
    scorer = RuleScorer()
    gate_cfg = gate_config or GateConfig(fee_rate=taker_fee_rate)
    digest_keys = tuple(registry.default_digest_keys(profile.timeframes))
    step_ms = timeframe_ms(profile.trigger_tf) or 3_600_000
    versions = registry.provider_versions()

    # 一次性向量化预计算全部周期数值序列与完整结构快照（O(N) 零未来函数）。
    series_map = registry.compute_series(bundle, base_timeframe=profile.trigger_tf)
    struct_snaps = compute_structure_snapshots(bundle, base_timeframe=profile.trigger_tf)

    seen_dedup: set[str] = set()
    trades: list[BacktestTrade] = []
    gate_rejects: dict[str, int] = {}

    open_times = trigger_frame.open_time_ms
    n_bars = len(trigger_frame)
    for idx in range(warmup_bars, n_bars - 1, max(1, step_stride)):
        bar_open_ms = int(open_times[idx])
        close_ms = bar_open_ms + step_ms
        features = _snapshot_vector(
            bundle.symbol, close_ms, idx, series_map, struct_snaps, versions
        )
        regime = classify_regime(features, profile=profile)
        sliced = _slice_bundle_by_close(bundle, close_ms)
        setup_ctx = SetupContext(
            symbol=bundle.symbol,
            bundle=sliced,
            features=features,
            regime=regime,
            profile=profile,
            fee_rate=taker_fee_rate,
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

        eval_out = _simulate_trade_with_costs(
            winner,
            trigger_frame,
            horizon=horizon,
            maker_fee_rate=maker_fee_rate,
            taker_fee_rate=taker_fee_rate,
            sl_slippage_bps=sl_slippage_bps,
            funding_rate_8h=funding_rate_8h,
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
                gross_r=float(eval_out["gross_r"]),
                fee_r=float(eval_out["fee_r"]),
                funding_pnl_r=float(eval_out["funding_pnl_r"]),
                simulated_r=float(eval_out["simulated_r"]),
                mfe_r=float(eval_out["mfe_r"]),
                mae_r=float(eval_out["mae_r"]),
                exit_reason=str(eval_out["exit_reason"]),
                funding_events=int(eval_out["funding_events"]),
            )
        )

    by_setup: dict[str, dict[str, Any]] = {}
    grouped: dict[str, list[BacktestTrade]] = {}
    for tr in trades:
        grouped.setdefault(tr.setup_type, []).append(tr)
    for setup_type, items in grouped.items():
        by_setup[setup_type] = _summarize_trades(items)

    split_idx = int(n_bars * min(0.9, max(0.5, walk_forward_split)))
    is_trades = [t for t in trades if t.bar_idx < split_idx]
    oos_trades = [t for t in trades if t.bar_idx >= split_idx]

    elapsed = round(time.perf_counter() - started, 4)
    return {
        "symbol": bundle.symbol,
        "profile": profile.name.value,
        "timeframes": {
            "trend_tf": profile.trend_tf,
            "structure_tf": profile.structure_tf,
            "trigger_tf": profile.trigger_tf,
        },
        "bars": n_bars,
        "providers": versions,
        "cost_model": {
            "maker_fee_rate": str(maker_fee_rate),
            "taker_fee_rate": str(taker_fee_rate),
            "sl_slippage_bps": str(sl_slippage_bps),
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
        "_trades": [asdict(t) for t in trades],
    }


def main(argv: Sequence[str] | None = None) -> int:
    """CLI 入口：从 SQLite 或 Parquet 冷湖执行向量化回测并保存报告。"""
    parser = argparse.ArgumentParser(description="AstraTrade 向量化形态离线回测工具")
    parser.add_argument("--symbol", default="BTC-USDT", help="交易对，如 BTC-USDT")
    parser.add_argument(
        "--profile",
        default="swing",
        choices=["intraday", "swing", "position", "custom"],
        help="扫盘周期预设",
    )
    parser.add_argument("--trend-tf", default="", help="覆盖大势周期，如 4h")
    parser.add_argument("--structure-tf", default="", help="覆盖结构周期，如 1h")
    parser.add_argument("--trigger-tf", default="", help="覆盖触发周期，如 15m")
    parser.add_argument("--db", default="data/astra_trade.db", help="本地 SQLite 路径")
    parser.add_argument("--parquet-dir", default="", help="可选 Parquet 研究湖根目录")
    parser.add_argument("--gate-config", default="", help="可选 GateConfig JSON 文件路径")
    parser.add_argument(
        "--use-db-gates", action="store_true", help="从 SQLite gate_config 加载闸门"
    )
    parser.add_argument(
        "--gate-profile-id", type=int, default=None, help="可选 gate_config profile_id"
    )
    parser.add_argument("--horizon", default="72h", help="单笔持仓评估窗口")
    parser.add_argument("--maker-fee-rate", default="0.0002", help="Maker 单边手续费率")
    parser.add_argument("--taker-fee-rate", default="0.0006", help="Taker 单边手续费率")
    parser.add_argument("--sl-slippage-bps", default="3.0", help="止损单滑点惩罚（bp）")
    parser.add_argument("--funding-rate-8h", default="0.0001", help="每 8h 资金费率")
    parser.add_argument("--report-dir", default=str(DEFAULT_RESEARCH_ROOT), help="报告输出根目录")
    parser.add_argument("--report-name", default="", help="回测报告名（不含扩展名）")
    parser.add_argument("--no-save", action="store_true", help="不写入 reports/backtests/ 文件")
    args = parser.parse_args(argv)

    profile = resolve_scan_profile(
        args.profile,
        trend_tf=args.trend_tf or None,
        structure_tf=args.structure_tf or None,
        trigger_tf=args.trigger_tf or None,
    )
    maker_fee = Decimal(args.maker_fee_rate)
    taker_fee = Decimal(args.taker_fee_rate)

    db_path = Path(args.db)
    if args.parquet_dir:
        p_dir = Path(args.parquet_dir)
        if not p_dir.is_dir():
            print(json.dumps({"error": f"Parquet 目录不存在: {p_dir}"}, ensure_ascii=False))
            return 1
        bundle = build_bundle_from_parquet(p_dir, args.symbol, profile)
    else:
        if not db_path.exists():
            print(json.dumps({"error": f"数据库文件不存在: {db_path}"}, ensure_ascii=False))
            return 1
        bundle = build_bundle_from_sqlite(db_path, args.symbol, profile)

    gate_cfg: GateConfig | None = None
    if args.gate_config:
        gate_cfg = load_gate_config_from_json(Path(args.gate_config), fee_rate=taker_fee)
    elif args.use_db_gates and db_path.exists():
        gate_cfg = load_gate_config_from_sqlite(
            db_path, fee_rate=taker_fee, profile_id=args.gate_profile_id
        )

    report = run_backtest(
        bundle,
        profile,
        maker_fee_rate=maker_fee,
        taker_fee_rate=taker_fee,
        sl_slippage_bps=Decimal(args.sl_slippage_bps),
        funding_rate_8h=Decimal(args.funding_rate_8h),
        horizon=args.horizon,
        gate_config=gate_cfg,
    )
    raw_trades = report.pop("_trades", [])
    if not args.no_save:
        name = args.report_name or f"{args.symbol.upper()}_{profile.name.value}_{int(time.time())}"
        saved = write_backtest_report(Path(args.report_dir), name, report, trades=raw_trades)
        report["saved_report"] = saved
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
