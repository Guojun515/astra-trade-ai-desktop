"""开源/自研因子离线评估脚本（IC / RankIC / IC_IR / 5 分位收益差）。

对任意注册到 ``FeatureRegistry`` 的 ``FeatureProvider``（内置 ``talib`` / ``structure`` /
``crypto`` 或未来扩展的 ``alpha158`` / 自定义因子插件），计算各因子对未来
``4h / 24h / 72h`` 收益率的预测能力，评估结果可写入 ``factor_report`` 表。

用法示例：
    python scripts/evaluate_factors.py --symbol BTC-USDT --profile swing --db data/astra_trade.db
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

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

HORIZON_HOURS: dict[str, int] = {
    "1h": 1,
    "4h": 4,
    "24h": 24,
    "72h": 72,
    "168h": 168,
}


def _rank_array(values: NDArray[np.float64]) -> NDArray[np.float64]:
    """计算一维数组秩次（用于无 SciPy 依赖的 Spearman RankIC）。"""
    order = np.argsort(values, kind="mergesort")
    ranks = np.empty_like(values, dtype=np.float64)
    ranks[order] = np.arange(1, values.shape[0] + 1, dtype=np.float64)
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


def compute_factor_ic_stats(
    factor: NDArray[np.float64],
    forward_return: NDArray[np.float64],
    *,
    mask: NDArray[np.bool_] | None = None,
    window: int = 30,
) -> dict[str, float | int]:
    """计算单因子的 IC、RankIC、滚动 IC_IR 与 5 分位顶底收益差。"""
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
            "top_bottom_spread": 0.0,
        }

    ic = _pearson(x, y)
    rank_ic = _pearson(_rank_array(x), _rank_array(y))

    # 分段滚动 IC 估算稳定性 IC_IR。
    chunk_ics: list[float] = []
    if n >= window * 2:
        for start in range(0, n - window + 1, window):
            chunk_ics.append(_pearson(x[start : start + window], y[start : start + window]))
    if len(chunk_ics) >= 2:
        std_ic = float(np.std(chunk_ics, ddof=1))
        ic_ir = float(np.mean(chunk_ics)) / std_ic if std_ic > 1e-12 else 0.0
    else:
        ic_ir = 0.0

    # 5 分位最高组减最低组平均未来收益。
    q20 = float(np.percentile(x, 20))
    q80 = float(np.percentile(x, 80))
    top_y = y[x >= q80]
    bot_y = y[x <= q20]
    spread = (
        float(np.mean(top_y) - np.mean(bot_y))
        if top_y.shape[0] > 0 and bot_y.shape[0] > 0
        else 0.0
    )

    return {
        "sample_size": n,
        "ic_mean": round(ic, 6),
        "rank_ic_mean": round(rank_ic, 6),
        "ic_ir": round(ic_ir, 4),
        "top_bottom_spread": round(spread, 6),
    }


def evaluate_factors_on_bundle(
    bundle: DataBundle,
    profile: ScanProfile,
    *,
    registry: FeatureRegistry | None = None,
    horizons: Sequence[str] = ("4h", "24h", "72h"),
) -> list[dict[str, Any]]:
    """对 ``DataBundle`` 上全部已注册因子的序列计算多窗口 IC 评估报告。"""
    base = bundle.frame(profile.trigger_tf)
    if base is None or len(base) < 30:
        return []
    reg = registry or build_default_feature_registry(load_optional=True)
    versions = reg.provider_versions()
    series_map = reg.compute_series(bundle, base_timeframe=profile.trigger_tf)
    step_ms = timeframe_ms(profile.trigger_tf) or 3_600_000

    reports: list[dict[str, Any]] = []
    close = base.close
    n = len(base)

    for horizon in horizons:
        hours = HORIZON_HOURS.get(horizon, 24)
        bars_ahead = max(1, round((hours * 3_600_000) / step_ms))
        if bars_ahead >= n:
            continue
        fwd = np.full(n, np.nan, dtype=np.float64)
        fwd[:-bars_ahead] = (close[bars_ahead:] - close[:-bars_ahead]) / np.maximum(
            close[:-bars_ahead], 1e-12
        )

        for key, arr in series_map.items():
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
    "15m": ("15min", "15m"),
    "1h": ("60min", "1h"),
    "4h": ("4hour", "4h"),
    "1d": ("1day", "1d"),
    "1w": ("1week", "1w"),
}


def _load_derivative_series(
    conn: sqlite3.Connection, symbol: str
) -> dict[str, tuple[NDArray[np.int64], NDArray[np.float64]]]:
    """从 SQLite ``market_derivative_metric`` 读取真实历史衍生品序列供零泄露对齐。"""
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
    """CLI 入口：评估全部注册因子并按 |RankIC| 降序输出，可选落库 ``factor_report``。"""
    parser = argparse.ArgumentParser(description="AstraTrade 开源/自研因子离线 IC 评估工具")
    parser.add_argument("--symbol", default="BTC-USDT")
    parser.add_argument("--profile", default="swing", choices=["intraday", "swing", "position"])
    parser.add_argument("--db", default="data/astra_trade.db")
    parser.add_argument("--top", type=int, default=20)
    parser.add_argument("--write-db", action="store_true", help="将评估结果写入 factor_report 表")
    args = parser.parse_args(argv)

    profile = resolve_scan_profile(args.profile)
    db_path = Path(args.db)
    if not db_path.exists():
        print(json.dumps({"error": f"数据库文件不存在: {db_path}"}, ensure_ascii=False))
        return 1

    bundle = _build_bundle_from_sqlite(db_path, args.symbol, profile)
    reports = evaluate_factors_on_bundle(bundle, profile, horizons=profile.horizons)
    if args.write_db:
        _persist_reports(db_path, reports)
    print(json.dumps(reports[: args.top], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
