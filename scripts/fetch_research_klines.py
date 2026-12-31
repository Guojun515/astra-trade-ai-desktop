"""HTX 分钟级/多周期历史 K 线分页回填 Parquet 研究冷湖脚本（0.2.3 §4.4）。

特性：
- 分区布局：``<out-dir>/klines/exchange=htx/symbol=<SYM>/tf=<short>/<YYYY>.parquet``；
- 指数退避重试（HTTP 429 / 5xx / 网络超时，最多 5 次）；
- 断点续传 JSON 检查点与区间内部缺口自动补齐；
- 质量报告 JSON（含零成交量连续异常段）输出至 ``<out-dir>/reports/quality/``。

用法示例：
    python scripts/fetch_research_klines.py --symbols BTC-USDT,ETH-USDT --timeframes 1m,5m,15m,1w --days 7 --resume
"""

from __future__ import annotations

import argparse
import contextlib
import json
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx

from astra_trade.backend.modules.market.common import (
    DEFAULT_RESEARCH_ROOT,
    compute_kline_quality_report,
    quality_report_path,
    read_klines_parquet,
    write_klines_parquet,
    write_quality_report,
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
    "1w": ("1week", 604_800_000),
}

_MAX_RETRIES = 5
_BASE_BACKOFF_SECONDS = 0.5


def _request_with_retry(
    client: httpx.Client,
    url: str,
    *,
    params: dict[str, Any],
    max_retries: int = _MAX_RETRIES,
) -> dict[str, Any]:
    """针对 HTTP 429 / 5xx 与网络超时执行指数退避重试。"""
    last_exc: Exception | None = None
    for attempt in range(max_retries):
        try:
            resp = client.get(url, params=params)
            if resp.status_code == 429 or resp.status_code >= 500:
                delay = _BASE_BACKOFF_SECONDS * (2**attempt)
                retry_after = resp.headers.get("Retry-After")
                if retry_after:
                    with contextlib.suppress(ValueError):
                        delay = max(delay, float(retry_after))
                time.sleep(min(delay, 30.0))
                last_exc = httpx.HTTPStatusError(
                    f"HTTP {resp.status_code}", request=resp.request, response=resp
                )
                continue
            resp.raise_for_status()
            payload = resp.json()
            return payload if isinstance(payload, dict) else {}
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_exc = exc
            if attempt + 1 < max_retries:
                time.sleep(min(_BASE_BACKOFF_SECONDS * (2**attempt), 30.0))
    if last_exc is not None:
        raise last_exc
    return {}


def find_missing_ranges(
    existing_rows: Sequence[dict[str, Any]],
    *,
    start_ms: int,
    end_ms: int,
    step_ms: int,
) -> list[tuple[int, int]]:
    """计算目标区间 ``[start_ms, end_ms]`` 内尚未覆盖的头、尾及内部缺口段。"""
    if not existing_rows or step_ms <= 0:
        return [(start_ms, end_ms)] if start_ms < end_ms else []
    ordered_ts = sorted({int(r["open_time_ms"]) for r in existing_rows})
    ranges: list[tuple[int, int]] = []
    first_ts = ordered_ts[0]
    last_ts = ordered_ts[-1]
    if start_ms < first_ts:
        ranges.append((start_ms, first_ts - step_ms))
    for i in range(1, len(ordered_ts)):
        prev_ts = ordered_ts[i - 1]
        cur_ts = ordered_ts[i]
        if cur_ts - prev_ts > step_ms:
            gap_start = max(start_ms, prev_ts + step_ms)
            gap_end = min(end_ms, cur_ts - step_ms)
            if gap_start <= gap_end:
                ranges.append((gap_start, gap_end))
    if last_ts + step_ms < end_ms:
        ranges.append((last_ts + step_ms, end_ms))
    return [(s, e) for s, e in ranges if s <= e]


def fetch_htx_paginated_klines(
    client: httpx.Client,
    symbol: str,
    timeframe: str,
    *,
    start_ms: int,
    end_ms: int,
    chunk_bars: int = 1999,
) -> list[dict[str, Any]]:
    """按 ``from``/``to`` 秒级时间戳分页拉取 HTX 永续历史已收盘 K 线（含重试）。"""
    period, step_ms = _TF_MAP[timeframe]
    step_sec = step_ms // 1000
    cur_from = max(0, start_ms // 1000)
    end_sec = end_ms // 1000
    now_ms = int(time.time() * 1000)
    collected: dict[int, dict[str, Any]] = {}

    while cur_from <= end_sec:
        cur_to = min(end_sec, cur_from + chunk_bars * step_sec)
        payload = _request_with_retry(
            client,
            HTX_KLINE_URL,
            params={
                "contract_code": symbol.upper(),
                "period": period,
                "from": cur_from,
                "to": cur_to,
            },
        )
        raw_items = payload.get("data")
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
                    "timeframe": timeframe,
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


def _load_checkpoint(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_checkpoint(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI 入口：分页拉取 HTX 历史 K 线并落盘 Parquet + 输出质量报告 JSON。"""
    parser = argparse.ArgumentParser(description="HTX 多周期 K 线回填 Parquet 研究湖")
    parser.add_argument("--symbols", default="BTC-USDT,ETH-USDT")
    parser.add_argument("--timeframes", default="1m,5m,15m")
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--out-dir", default=str(DEFAULT_RESEARCH_ROOT))
    parser.add_argument("--resume", action="store_true", help="跳过已覆盖区间并补齐内部缺口")
    parser.add_argument("--report-name", default="", help="质量报告文件名（不含 .json）")
    args = parser.parse_args(argv)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    checkpoint_path = quality_report_path(out_dir, "fetch_checkpoint")
    checkpoint = _load_checkpoint(checkpoint_path) if args.resume else {}

    end_ms = int(time.time() * 1000)
    start_ms = end_ms - max(1, args.days) * 86_400_000
    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    tfs = [t.strip().lower() for t in args.timeframes.split(",") if t.strip() in _TF_MAP]

    summary: dict[str, Any] = {}
    with httpx.Client(timeout=20.0, trust_env=False) as client:
        for sym in symbols:
            for tf in tfs:
                _period, step_ms = _TF_MAP[tf]
                ranges_to_fetch: list[tuple[int, int]] = [(start_ms, end_ms)]
                if args.resume:
                    existing = read_klines_parquet(
                        out_dir, sym, tf, start_ms=start_ms, end_ms=end_ms
                    )
                    if existing:
                        ranges_to_fetch = find_missing_ranges(
                            existing, start_ms=start_ms, end_ms=end_ms, step_ms=step_ms
                        )
                bars: list[dict[str, Any]] = []
                for r_start, r_end in ranges_to_fetch:
                    bars.extend(
                        fetch_htx_paginated_klines(client, sym, tf, start_ms=r_start, end_ms=r_end)
                    )
                write_info = write_klines_parquet(out_dir, bars) if bars else {"rows_written": 0}
                all_rows = read_klines_parquet(out_dir, sym, tf, start_ms=start_ms, end_ms=end_ms)
                quality = compute_kline_quality_report(all_rows, step_ms=step_ms)
                key = f"{sym}:{tf}"
                summary[key] = {
                    "fetched": len(bars),
                    "written": write_info.get("rows_written", 0),
                    "ranges_fetched": len(ranges_to_fetch),
                    "quality": quality,
                }
                checkpoint[key] = {
                    "last_start_ms": start_ms,
                    "last_end_ms": end_ms,
                    "bar_count": quality["bar_count"],
                    "gap_count": quality["gap_count"],
                    "updated_at_ms": int(time.time() * 1000),
                }
                _save_checkpoint(checkpoint_path, checkpoint)

    report_name = args.report_name or f"klines_quality_{int(time.time())}"
    report_file = write_quality_report(
        out_dir,
        report_name,
        {
            "generated_at_ms": int(time.time() * 1000),
            "start_ms": start_ms,
            "end_ms": end_ms,
            "series": summary,
        },
    )
    print(
        json.dumps(
            {"report_path": str(report_file), "series": summary},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
