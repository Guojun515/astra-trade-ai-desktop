"""开源/自研因子离线评估脚本（支持分钟级窗口、SciPy t-stat/p-value 与共线性提示）。

对任意注册到 ``FeatureRegistry`` 的 ``FeatureProvider``，计算各因子对未来
``5m / 15m / 30m / 1h / 4h / 24h / 72h / 168h`` 收益率的 IC / RankIC / IC_IR /
5 分位顶底收益差与显著性检验（t-stat / p-value），可选写入 ``factor_report`` 表。

用法示例：
    python scripts/evaluate_factors.py --symbol BTC-USDT --profile intraday --db data/astra_trade.db --persist
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from astra_trade.backend.modules.market.common import read_klines_parquet
from astra_trade.backend.modules.market.engine.features import (
    BarFrame,
    DataBundle,
    FeatureRegistry,
    ScanProfile,
    build_default_feature_registry,
    normalize_timeframe,
    resolve_scan_profile,
    timeframe_ms,
)

HORIZON_MINUTES: dict[str, int] = {
    "5m": 5,
    "15m": 15,
    "30m": 30,
    "1h": 60,
    "4h": 240,
    "24h": 1_440,
    "72h": 4_320,
    "168h": 10_080,
}


def _rank_array(values: NDArray[np.float64]) -> NDArray[np.float64]:
    """计算一维数组秩次（并列值采用平均秩次 average rank）。"""
    n = values.shape[0]
    if n == 0:
        return np.empty(0, dtype=np.float64)
    order = np.argsort(values, kind="mergesort")
    sorted_vals = values[order]
    ranks = np.empty(n, dtype=np.float64)
    i = 0
    while i < n:
        j = i + 1
        while j < n and sorted_vals[j] == sorted_vals[i]:
            j += 1
        avg_rank = 0.5 * (i + j - 1) + 1.0
        ranks[order[i:j]] = avg_rank
        i = j
    return ranks


def _pearson(x: NDArray[np.float64], y: NDArray[np.float64]) -> float:
    """计算两个有限数组的皮尔逊相关系数，零方差时返回 0.0。"""
    if x.shape[0] < 3:
        return 0.0
    dx = x - float(np.mean(x))
    dy = y - float(np.mean(y))
    denom = float(np.sqrt(np.sum(dx * dx) * np.sum(dy * dy)))
    if denom <= 1e-12:
        return 0.0
    return float(np.sum(dx * dy) / denom)


def _corr_significance(r: float, n: int) -> tuple[float, float]:
    """计算相关系数双侧显著性 ``(t_stat, p_value)``（优先使用 SciPy）。"""
    if n < 3:
        return 0.0, 1.0
    clipped = max(-0.999999, min(0.999999, r))
    df = n - 2
    denom = math.sqrt(max(1e-12, 1.0 - clipped * clipped))
    t_stat = clipped * math.sqrt(df) / denom
    try:
        from scipy import stats as scipy_stats

        p_val = float(2.0 * scipy_stats.t.sf(abs(t_stat), df))
    except Exception:
        # 大样本正态近似兜底（无 SciPy 时）
        p_val = float(math.erfc(abs(t_stat) / math.sqrt(2.0)))
    return round(t_stat, 4), round(p_val, 6)


def compute_factor_ic_stats(
    factor: NDArray[np.float64],
    forward_return: NDArray[np.float64],
    *,
    mask: NDArray[np.bool_] | None = None,
    window: int = 30,
) -> dict[str, float | int]:
    """计算单因子的 IC、RankIC、滚动 IC_IR、t-stat、p-value 与 5 分位顶底收益差。"""
    valid = np.isfinite(factor) & np.isfinite(forward_return)
    if mask is not None:
        valid = valid & mask
    x = factor[valid]
    y = forward_return[valid]
    n = int(x.shape[0])
    if n < 10:
        return {
            "sample_size": n,
            "ic_mean": 0.0,
            "rank_ic_mean": 0.0,
            "ic_ir": 0.0,
            "t_stat": 0.0,
            "p_value": 1.0,
            "top_bottom_spread": 0.0,
        }

    ic = _pearson(x, y)
    rank_ic = _pearson(_rank_array(x), _rank_array(y))
    t_stat, p_val = _corr_significance(rank_ic, n)

    chunk_rank_ics: list[float] = []
    if n >= window * 2:
        for start in range(0, n - window + 1, window):
            seg_x = _rank_array(x[start : start + window])
            seg_y = _rank_array(y[start : start + window])
            chunk_rank_ics.append(_pearson(seg_x, seg_y))
    if len(chunk_rank_ics) >= 2:
        std_ic = float(np.std(chunk_rank_ics, ddof=1))
        ic_ir = float(np.mean(chunk_rank_ics)) / std_ic if std_ic > 1e-12 else 0.0
    else:
        ic_ir = 0.0

    q20 = float(np.percentile(x, 20))
    q80 = float(np.percentile(x, 80))
    top_y = y[x >= q80]
    bot_y = y[x <= q20]
    spread = (
        float(np.mean(top_y) - np.mean(bot_y)) if top_y.shape[0] > 0 and bot_y.shape[0] > 0 else 0.0
    )

    return {
        "sample_size": n,
        "ic_mean": round(ic, 6),
        "rank_ic_mean": round(rank_ic, 6),
        "ic_ir": round(ic_ir, 4),
        "t_stat": t_stat,
        "p_value": p_val,
        "top_bottom_spread": round(spread, 6),
    }


def detect_collinear_pairs(
    series_map: dict[str, NDArray[np.float64]],
    feature_keys: Sequence[str],
    *,
    threshold: float = 0.85,
) -> list[dict[str, Any]]:
    """检测高相关因子对（``|corr| >= threshold``），提示研究筛选去冗余。"""
    keys = [k for k in feature_keys if k in series_map][:25]
    pairs: list[dict[str, Any]] = []
    for i in range(len(keys)):
        a = series_map[keys[i]]
        for j in range(i + 1, len(keys)):
            b = series_map[keys[j]]
            if a.shape != b.shape:
                continue
            valid = np.isfinite(a) & np.isfinite(b)
            if int(np.sum(valid)) < 20:
                continue
            corr = _pearson(a[valid], b[valid])
            if abs(corr) >= threshold:
                pairs.append(
                    {
                        "factor_a": keys[i],
                        "factor_b": keys[j],
                        "corr": round(corr, 4),
                    }
                )
    pairs.sort(key=lambda item: abs(float(item["corr"])), reverse=True)
    return pairs


def cluster_collinear_factors(pairs: Sequence[Mapping[str, Any]]) -> list[list[str]]:
    """对高相关因子对执行连通分量聚类，输出去冗余候选簇。"""
    adj: dict[str, set[str]] = {}
    for pair in pairs:
        a = str(pair["factor_a"])
        b = str(pair["factor_b"])
        adj.setdefault(a, set()).add(b)
        adj.setdefault(b, set()).add(a)
    visited: set[str] = set()
    clusters: list[list[str]] = []
    for node in sorted(adj):
        if node in visited:
            continue
        stack = [node]
        comp: list[str] = []
        visited.add(node)
        while stack:
            cur = stack.pop()
            comp.append(cur)
            for nxt in adj.get(cur, ()):
                if nxt not in visited:
                    visited.add(nxt)
                    stack.append(nxt)
        clusters.append(sorted(comp))
    clusters.sort(key=len, reverse=True)
    return clusters


_NON_STATIONARY_SUFFIXES: tuple[str, ...] = (
    ".close",
    ".open",
    ".high",
    ".low",
    ".ema20",
    ".ema50",
    ".ema200",
    ".sma20",
    ".sma50",
    ".sma200",
    ".vwap20",
    ".bb_upper",
    ".bb_middle",
    ".bb_lower",
    ".last_swing_high",
    ".last_swing_low",
    ".obv",
    ".atr14",
)


def is_stationary_feature(feature_key: str) -> bool:
    """判定特征键是否为相对平稳/归一化因子（剔除原始价格绝对值、均线绝对值与累计量）。"""
    lower = feature_key.lower()
    return not any(lower.endswith(sfx) for sfx in _NON_STATIONARY_SUFFIXES)


def evaluate_factors_on_bundle(
    bundle: DataBundle,
    profile: ScanProfile,
    *,
    registry: FeatureRegistry | None = None,
    horizons: Sequence[str] = ("5m", "15m", "30m", "1h", "4h", "24h", "72h"),
    stationary_only: bool = False,
    series_map: dict[str, NDArray[np.float64]] | None = None,
) -> list[dict[str, Any]]:
    """对 ``DataBundle`` 上全部已注册因子计算分钟级/多窗口 IC 与显著性报告。"""
    base = bundle.frame(profile.trigger_tf)
    if base is None or len(base) < 30:
        return []
    reg = registry or build_default_feature_registry(load_optional=False)
    versions = reg.provider_versions()
    computed = (
        series_map
        if series_map is not None
        else reg.compute_series(bundle, base_timeframe=profile.trigger_tf)
    )
    if stationary_only:
        computed = {k: v for k, v in computed.items() if is_stationary_feature(k)}
    step_ms = timeframe_ms(profile.trigger_tf) or 3_600_000

    reports: list[dict[str, Any]] = []
    close = base.close
    n = len(base)

    for horizon in horizons:
        minutes = HORIZON_MINUTES.get(horizon)
        if minutes is None:
            continue
        horizon_ms = minutes * 60_000
        if horizon_ms < step_ms:
            continue
        bars_ahead = max(1, round(horizon_ms / step_ms))
        if bars_ahead >= n:
            continue
        fwd = np.full(n, np.nan, dtype=np.float64)
        fwd[:-bars_ahead] = (close[bars_ahead:] - close[:-bars_ahead]) / np.maximum(
            close[:-bars_ahead], 1e-12
        )

        for key, arr in computed.items():
            parts = key.split(".", 2)
            ns = parts[1] if len(parts) == 3 else "unknown"
            stats = compute_factor_ic_stats(arr, fwd)
            if int(stats["sample_size"]) < 10:
                continue
            reports.append(
                {
                    "provider_namespace": ns,
                    "provider_version": versions.get(ns, "1.0.0"),
                    "feature_key": key,
                    "symbol": bundle.symbol,
                    "horizon": horizon,
                    "conditional_setup": "ALL",
                    **stats,
                }
            )

    reports.sort(key=lambda item: abs(float(item["rank_ic_mean"])), reverse=True)
    return reports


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


def _load_derivative_series(
    conn: sqlite3.Connection, symbol: str
) -> dict[str, tuple[NDArray[np.int64], NDArray[np.float64]]]:
    """从 SQLite ``market_derivative_metric`` 读取历史衍生品序列供零泄露对齐。"""
    rows = conn.execute(
        "SELECT metric, ts_ms, value_text FROM market_derivative_metric "
        "WHERE symbol = ? ORDER BY ts_ms ASC",
        (symbol.strip().upper(),),
    ).fetchall()
    buckets: dict[str, tuple[list[int], list[float]]] = {}
    for metric, ts_ms, val_text in rows:
        try:
            val = float(val_text)
            ts = int(ts_ms)
        except (TypeError, ValueError):
            continue
        if not np.isfinite(val):
            continue
        m_key = str(metric).strip().lower()
        ts_list, val_list = buckets.setdefault(m_key, ([], []))
        ts_list.append(ts)
        val_list.append(val)
    return {
        k: (np.asarray(ts_l, dtype=np.int64), np.asarray(val_l, dtype=np.float64))
        for k, (ts_l, val_l) in buckets.items()
        if ts_l
    }


def _build_bundle_from_parquet(parquet_dir: Path, symbol: str, profile: ScanProfile) -> DataBundle:
    """从 Parquet 冷湖构建多周期 DataBundle。"""
    sym = symbol.strip().upper()
    bars: dict[str, BarFrame] = {}
    bench_bars: dict[str, BarFrame] = {}
    as_of_ms = 0
    for tf in profile.timeframes:
        short = normalize_timeframe(tf)
        items = read_klines_parquet(parquet_dir, sym, short)
        frame = BarFrame.from_klines(items, symbol=sym, timeframe=tf)
        bars[tf] = frame
        as_of_ms = max(as_of_ms, frame.last_open_time_ms)
        if not sym.startswith("BTC-"):
            b_items = read_klines_parquet(parquet_dir, "BTC-USDT", short)
            b_frame = BarFrame.from_klines(b_items, symbol="BTC-USDT", timeframe=tf)
            if not b_frame.is_empty:
                bench_bars[short] = b_frame
    return DataBundle(symbol=sym, as_of_ms=as_of_ms, bars=bars, benchmark_bars=bench_bars)


def _build_bundle_from_sqlite(db_path: Path, symbol: str, profile: ScanProfile) -> DataBundle:
    """从本地 SQLite ``market_kline`` / ``market_derivative_metric`` 加载多周期已收盘数据。"""
    bars: dict[str, BarFrame] = {}
    bench_bars: dict[str, BarFrame] = {}
    as_of_ms = 0
    sym = symbol.strip().upper()
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        for tf in profile.timeframes:
            short = normalize_timeframe(tf)
            tfs = _SHORT_TO_DB_TF.get(short, (short,))
            ph = ",".join("?" for _ in tfs)
            rows = conn.execute(
                f"SELECT open_time_ms, open, high, low, close, volume, closed FROM market_kline "
                f"WHERE exchange = 'htx' AND symbol = ? AND timeframe IN ({ph}) AND closed = 1 "
                f"ORDER BY open_time_ms ASC",
                (sym, *tfs),
            ).fetchall()
            items = [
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
            frame = BarFrame.from_klines(items, symbol=sym, timeframe=tf)
            bars[tf] = frame
            as_of_ms = max(as_of_ms, frame.last_open_time_ms)
            if not sym.startswith("BTC-"):
                b_rows = conn.execute(
                    f"SELECT open_time_ms, open, high, low, close, volume, closed FROM market_kline "
                    f"WHERE exchange = 'htx' AND symbol = 'BTC-USDT' AND timeframe IN ({ph}) AND closed = 1 "
                    f"ORDER BY open_time_ms ASC",
                    (*tfs,),
                ).fetchall()
                b_items = [
                    {
                        "open_time_ms": int(r[0]),
                        "open": str(r[1]),
                        "high": str(r[2]),
                        "low": str(r[3]),
                        "close": str(r[4]),
                        "volume": str(r[5]),
                        "closed": bool(r[6]),
                    }
                    for r in b_rows
                ]
                bench_frame = BarFrame.from_klines(b_items, symbol="BTC-USDT", timeframe=tf)
                if not bench_frame.is_empty:
                    bench_bars[short] = bench_frame
        deriv_series = _load_derivative_series(conn, sym)
    finally:
        conn.close()
    return DataBundle(
        symbol=sym,
        as_of_ms=as_of_ms,
        bars=bars,
        derivative_series=deriv_series,
        benchmark_bars=bench_bars,
    )


def _persist_reports(db_path: Path, reports: Sequence[dict[str, Any]]) -> int:
    """将因子 IC 评估结果写入 SQLite ``factor_report`` 表。"""
    import time

    if not reports:
        return 0
    now_ms = int(time.time() * 1000)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executemany(
            "INSERT INTO factor_report ("
            "provider_namespace, provider_version, feature_key, symbol, horizon, "
            "conditional_setup, sample_size, ic_mean, rank_ic_mean, ic_ir, "
            "top_bottom_spread_r, evaluated_at_ms"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    str(r["provider_namespace"]),
                    str(r["provider_version"]),
                    str(r["feature_key"]),
                    str(r["symbol"]),
                    str(r["horizon"]),
                    str(r["conditional_setup"]),
                    int(r["sample_size"]),
                    str(r["ic_mean"]),
                    str(r["rank_ic_mean"]),
                    str(r["ic_ir"]),
                    str(r["top_bottom_spread"]),
                    now_ms,
                )
                for r in reports
            ],
        )
        conn.commit()
        return len(reports)
    finally:
        conn.close()


def main(argv: Sequence[str] | None = None) -> int:
    """CLI 入口：评估全部注册因子并按 ``|RankIC|`` 降序输出，可选落库 ``factor_report``。"""
    parser = argparse.ArgumentParser(description="AstraTrade 开源/自研因子离线 IC 评估工具")
    parser.add_argument("--symbol", default="BTC-USDT")
    parser.add_argument("--profile", default="swing", choices=["intraday", "swing", "position"])
    parser.add_argument("--db", default="data/astra_trade.db")
    parser.add_argument("--parquet-dir", default="", help="可选 Parquet 研究湖根目录")
    parser.add_argument("--top", type=int, default=20)
    parser.add_argument("--horizons", default="", help="逗号分隔前瞻窗口，如 15m,1h,4h,24h")
    parser.add_argument(
        "--stationary-only",
        action="store_true",
        help="过滤掉原始价格/均线绝对值等非平稳伪相关特征",
    )
    parser.add_argument(
        "--persist",
        action="store_true",
        help="将评估结果写入 factor_report 表",
    )
    args = parser.parse_args(argv)

    profile = resolve_scan_profile(args.profile)
    db_path = Path(args.db)
    if args.parquet_dir:
        bundle = _build_bundle_from_parquet(Path(args.parquet_dir), args.symbol, profile)
    else:
        if not db_path.exists():
            print(json.dumps({"error": f"数据库文件不存在: {db_path}"}, ensure_ascii=False))
            return 1
        bundle = _build_bundle_from_sqlite(db_path, args.symbol, profile)

    if args.horizons:
        horizons = [h.strip() for h in args.horizons.split(",") if h.strip()]
    else:
        horizons = list(dict.fromkeys(("5m", "15m", "30m", *profile.horizons)))
    reg = build_default_feature_registry(load_optional=False)
    # 一次性计算特征序列并复用于 IC 统计与共线性聚类，消除重复计算。
    series_map = reg.compute_series(bundle, base_timeframe=profile.trigger_tf)
    reports = evaluate_factors_on_bundle(
        bundle,
        profile,
        registry=reg,
        horizons=horizons,
        stationary_only=args.stationary_only,
        series_map=series_map,
    )
    if args.persist and db_path.exists():
        _persist_reports(db_path, reports)
    top_items = reports[: args.top]
    collinear = detect_collinear_pairs(
        series_map, list(dict.fromkeys(str(r["feature_key"]) for r in top_items))
    )
    clusters = cluster_collinear_factors(collinear)
    print(
        json.dumps(
            {
                "top_factors": top_items,
                "collinear_pairs": collinear[:10],
                "collinear_clusters": clusters,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
