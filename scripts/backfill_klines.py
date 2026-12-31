"""历史 K 线回补脚本（HTX 公共行情接口 -> SQLite ``market_kline``）。

用法示例：
    python scripts/backfill_klines.py --symbols BTC-USDT,ETH-USDT,SOL-USDT,LINK-USDT --timeframes 15m,1h,4h --limit 1500
"""

from __future__ import annotations

import argparse
import sqlite3
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx

HTX_KLINE_URL = "https://api.hbdm.com/linear-swap-ex/market/history/kline"

_TF_TO_HTX: dict[str, tuple[str, str, int]] = {
    "15m": ("15min", "15min", 900_000),
    "1h": ("60min", "60min", 3_600_000),
    "4h": ("4hour", "4hour", 14_400_000),
    "1d": ("1day", "1day", 86_400_000),
}


def fetch_htx_klines(
    client: httpx.Client,
    symbol: str,
    timeframe: str,
    *,
    limit: int = 1500,
) -> list[dict[str, Any]]:
    """从 HTX 永续公共接口分页拉取历史已收盘 K 线。"""
    period, _db_tf, step_ms = _TF_TO_HTX[timeframe]
    now_ms = int(time.time() * 1000)
    resp = client.get(
        HTX_KLINE_URL,
        params={
            "contract_code": symbol.upper(),
            "period": period,
            "size": min(2000, max(10, limit)),
        },
    )
    resp.raise_for_status()
    payload = resp.json()
    raw_items = payload.get("data") if isinstance(payload, dict) else []
    if not isinstance(raw_items, list):
        return []
    out: list[dict[str, Any]] = []
    for row in raw_items:
        if not isinstance(row, dict) or row.get("id") is None:
            continue
        open_ms = int(row["id"]) * 1000
        if open_ms + step_ms > now_ms:
            continue
        out.append(
            {
                "open_time_ms": open_ms,
                "open": str(row.get("open", "0")),
                "high": str(row.get("high", "0")),
                "low": str(row.get("low", "0")),
                "close": str(row.get("close", "0")),
                "volume": str(row.get("vol", row.get("amount", "0"))),
            }
        )
    out.sort(key=lambda item: int(item["open_time_ms"]))
    return out


def upsert_klines(
    db_path: Path,
    symbol: str,
    timeframe: str,
    bars: Sequence[dict[str, Any]],
) -> int:
    """幂等写入 SQLite ``market_kline`` 表。"""
    if not bars:
        return 0
    _period, db_tf, _step_ms = _TF_TO_HTX[timeframe]
    now_ms = int(time.time() * 1000)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executemany(
            "INSERT INTO market_kline ("
            "exchange, symbol, timeframe, open_time_ms, open, high, low, close, volume, "
            "closed, updated_at_ms, source"
            ") VALUES ('htx', ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, 'backfill') "
            "ON CONFLICT(exchange, symbol, timeframe, open_time_ms) DO UPDATE SET "
            "open=excluded.open, high=excluded.high, low=excluded.low, close=excluded.close, "
            "volume=excluded.volume, closed=1, updated_at_ms=excluded.updated_at_ms",
            [
                (
                    symbol.upper(),
                    db_tf,
                    int(b["open_time_ms"]),
                    str(b["open"]),
                    str(b["high"]),
                    str(b["low"]),
                    str(b["close"]),
                    str(b["volume"]),
                    now_ms,
                )
                for b in bars
            ],
        )
        conn.commit()
        return len(bars)
    finally:
        conn.close()


def main(argv: Sequence[str] | None = None) -> int:
    """CLI 入口：拉取多币种多周期历史 K 线入库，为 ``evaluate_factors.py`` 提供深度数据。"""
    parser = argparse.ArgumentParser(description="HTX 历史 K 线回补工具")
    parser.add_argument(
        "--symbols", default="BTC-USDT,ETH-USDT,SOL-USDT,LINK-USDT,XRP-USDT,DOGE-USDT"
    )
    parser.add_argument("--timeframes", default="15m,1h,4h,1d")
    parser.add_argument("--limit", type=int, default=1500)
    parser.add_argument("--db", default="data/astra_trade.db")
    args = parser.parse_args(argv)

    db_path = Path(args.db)
    if not db_path.exists():
        print(f"数据库文件不存在: {db_path}")
        return 1

    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    tfs = [t.strip().lower() for t in args.timeframes.split(",") if t.strip() in _TF_TO_HTX]
    total = 0
    with httpx.Client(timeout=15.0) as client:
        for sym in symbols:
            for tf in tfs:
                try:
                    bars = fetch_htx_klines(client, sym, tf, limit=args.limit)
                    written = upsert_klines(db_path, sym, tf, bars)
                    total += written
                    print(f"[ok] {sym} {tf}: {written} bars")
                except Exception as exc:
                    print(f"[err] {sym} {tf}: {exc}")
    print(f"完成，共写入 {total} 根已收盘 K 线。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
