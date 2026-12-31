"""HTX 分钟级/多周期历史 K 线分页回填 Parquet 研究冷湖脚本（T5.1）。

支持断点续传、按月分区写入 ``data/research/klines/`` 并输出数据质量报告
（缺口数、零振幅比例、中位振幅占比）。

用法示例：
    python scripts/fetch_research_klines.py --symbols BTC-USDT,ETH-USDT --timeframes 1m,5m,15m --days 7
"""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx

from astra_trade.backend.modules.market.common import (
    compute_kline_quality_report,
    read_klines_parquet,
    write_klines_parquet,
)

HTX_KLINE_URL = "https://api.hbdm.com/linear-swap-ex/market/history/kline"

_TF_MAP: dict[str, tuple[str, int]] = {
    "1m": ("1min", 60_000),
    "5m": ("5min", 300_000),
    "15m": ("15min", 900_000),
    "30m": ("30min", 1_800_000),
    "1h": ("60min", 3_600_000),
    "4h": ("4hour", 14_400_000),
    "1d": ("1day", 86_400_000),
}


def fetch_htx_paginated_klines(
    client: httpx.Client,
    symbol: str,
    timeframe: str,
    *,
    start_ms: int,
    end_ms: int,
    chunk_bars: int = 1999,
) -> list[dict[str, Any]]:
    """按 ``from``/``to`` 秒级时间戳分页拉取 HTX 永续历史已收盘 K 线。"""
    period, step_ms = _TF_MAP[timeframe]
    step_sec = step_ms // 1000
    cur_from = max(0, start_ms // 1000)
    end_sec = end_ms // 1000
    now_ms = int(time.time() * 1000)
    collected: dict[int, dict[str, Any]] = {}

    while cur_from < end_sec:
        cur_to = min(end_sec, cur_from + chunk_bars * step_sec)
        resp = client.get(
            HTX_KLINE_URL,
            params={
                "contract_code": symbol.upper(),
                "period": period,
                "from": cur_from,
                "to": cur_to,
            },
        )
        resp.raise_for_status()
        payload = resp.json()
        raw_items = payload.get("data") if isinstance(payload, dict) else []
        if isinstance(raw_items, list):
            for row in raw_items:
                if not isinstance(row, dict) or row.get("id") is None:
                    continue
                open_ms = int(row["id"]) * 1000
                if open_ms + step_ms > now_ms:
                    continue
                collected[open_ms] = {
                    "exchange": "htx",
                    "symbol": symbol.upper(),
                    "timeframe": period,
                    "open_time_ms": open_ms,
                    "open": str(row.get("open", "0")),
                    "high": str(row.get("high", "0")),
                    "low": str(row.get("low", "0")),
                    "close": str(row.get("close", "0")),
                    "volume": str(row.get("vol", row.get("amount", "0"))),
                    "closed": True,
                    "source": "htx_research_fetch",
                }
        cur_from = cur_to + step_sec
        time.sleep(0.05)

    return [collected[ts] for ts in sorted(collected)]


def main(argv: Sequence[str] | None = None) -> int:
    """CLI 入口：分页拉取 HTX 历史 K 线并落盘 Parquet + 输出质量报告。"""
    parser = argparse.ArgumentParser(description="HTX 分钟级 K 线回填 Parquet 研究湖")
    parser.add_argument("--symbols", default="BTC-USDT,ETH-USDT")
    parser.add_argument("--timeframes", default="1m,5m,15m")
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--out-dir", default="data/research/klines")
    parser.add_argument("--resume", action="store_true", help="跳过本地已覆盖的时间范围")
    args = parser.parse_args(argv)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    end_ms = int(time.time() * 1000)
    start_ms = end_ms - max(1, args.days) * 86_400_000
    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    tfs = [t.strip().lower() for t in args.timeframes.split(",") if t.strip() in _TF_MAP]

    summary: dict[str, Any] = {}
    with httpx.Client(timeout=20.0, trust_env=False) as client:
        for sym in symbols:
            for tf in tfs:
                period, step_ms = _TF_MAP[tf]
                ranges_to_fetch: list[tuple[int, int]] = [(start_ms, end_ms)]
                if args.resume:
                    existing = read_klines_parquet(out_dir, sym, period)
                    if existing:
                        first_ts = int(existing[0]["open_time_ms"])
                        last_ts = int(existing[-1]["open_time_ms"])
                        ranges_to_fetch = []
                        if start_ms < first_ts:
                            ranges_to_fetch.append((start_ms, first_ts - step_ms))
                        if last_ts + step_ms < end_ms:
                            ranges_to_fetch.append((last_ts + step_ms, end_ms))
                bars: list[dict[str, Any]] = []
                for r_start, r_end in ranges_to_fetch:
                    if r_start < r_end:
                        bars.extend(
                            fetch_htx_paginated_klines(
                                client, sym, tf, start_ms=r_start, end_ms=r_end
                            )
                        )
                write_info = write_klines_parquet(out_dir, bars) if bars else {"rows_written": 0}
                all_rows = read_klines_parquet(
                    out_dir, sym, period, start_ms=start_ms, end_ms=end_ms
                )
                summary[f"{sym}:{period}"] = {
                    "fetched": len(bars),
                    "written": write_info.get("rows_written", 0),
                    "quality": compute_kline_quality_report(all_rows, step_ms=step_ms),
                }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
