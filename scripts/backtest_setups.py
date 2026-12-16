"""波段/多周期形态离线回测与特征回放脚本（阶段 A 骨架，阶段 B 接入完整撮合）。

用法示例：
    python scripts/backtest_setups.py --symbol BTC-USDT --profile swing
    python scripts/backtest_setups.py --symbol BTC-USDT --db data/astra_trade.db
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from astra_trade.libs.market.features import (
    BarFrame,
    DataBundle,
    MarketRegime,
    ScanProfile,
    build_default_feature_registry,
    classify_regime,
    normalize_timeframe,
    resolve_scan_profile,
)

# SQLite market_kline 使用 HTX 官方周期名；支持与短周期互转查询。
_SHORT_TO_DB_TF: dict[str, tuple[str, ...]] = {
    "15m": ("15min", "15m"),
    "1h": ("60min", "1h"),
    "4h": ("4hour", "4h"),
    "1d": ("1day", "1d"),
    "1w": ("1week", "1w"),
}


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


def summarize_bundle(bundle: DataBundle, profile: ScanProfile) -> dict[str, Any]:
    """运行默认因子注册中心并输出当前截面特征与市场状态摘要。"""
    registry = build_default_feature_registry(load_optional=False)
    vector = registry.compute(bundle)
    regime: MarketRegime = classify_regime(vector, profile=profile)
    series = registry.compute_series(bundle, base_timeframe=profile.trigger_tf)
    return {
        "symbol": bundle.symbol,
        "profile": profile.name.value,
        "timeframes": {tf: len(frame) for tf, frame in bundle.bars.items()},
        "providers": registry.provider_versions(),
        "regime": regime.value,
        "series_count": len(series),
        "digest": vector.digest(registry.default_digest_keys(profile.timeframes)),
    }


def main(argv: Sequence[str] | None = None) -> int:
    """CLI 入口：加载本地数据并输出阶段 A 特征回放摘要。"""
    parser = argparse.ArgumentParser(description="AstraTrade 波段形态离线回测与特征回放工具")
    parser.add_argument("--symbol", default="BTC-USDT", help="交易对，如 BTC-USDT")
    parser.add_argument(
        "--profile",
        default="swing",
        choices=["intraday", "swing", "position"],
        help="扫盘周期预设",
    )
    parser.add_argument("--db", default="data/astra_trade.db", help="本地 SQLite 路径")
    args = parser.parse_args(argv)

    profile = resolve_scan_profile(args.profile)
    db_path = Path(args.db)
    if not db_path.exists():
        print(json.dumps({"error": f"数据库文件不存在: {db_path}"}, ensure_ascii=False))
        return 1

    bundle = build_bundle_from_sqlite(db_path, args.symbol, profile)
    report = summarize_bundle(bundle, profile)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
