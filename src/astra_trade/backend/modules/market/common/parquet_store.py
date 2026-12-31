"""研究冷湖 Parquet 分区存储、归档回读校验与 K 线质量报告工具。

分区目录布局：
``<root>/exchange=<ex>/symbol=<SYM>/timeframe=<tf>/part-<YYYY-MM>.parquet``

用于 0.2.3 冷热分层（热表 SQLite ``market_kline`` 保留 30–90 天且每序列 ≥250 根，
冷数据归档并校验通过后方可裁剪热表）与分钟级研究回测直读。
"""

from __future__ import annotations

import os
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from statistics import median
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

_SCHEMA = pa.schema(
    [
        ("exchange", pa.string()),
        ("symbol", pa.string()),
        ("timeframe", pa.string()),
        ("open_time_ms", pa.int64()),
        ("open", pa.string()),
        ("high", pa.string()),
        ("low", pa.string()),
        ("close", pa.string()),
        ("volume", pa.string()),
        ("closed", pa.bool_()),
        ("source", pa.string()),
    ]
)


def _month_key(open_time_ms: int) -> str:
    """将 UTC 毫秒时间戳转换为 ``YYYY-MM`` 月分区名。"""
    return datetime.fromtimestamp(open_time_ms / 1000.0, tz=UTC).strftime("%Y-%m")


def _partition_path(
    root_dir: Path,
    *,
    exchange: str,
    symbol: str,
    timeframe: str,
    month: str,
) -> Path:
    return (
        root_dir
        / f"exchange={exchange}"
        / f"symbol={symbol.upper()}"
        / f"timeframe={timeframe}"
        / f"part-{month}.parquet"
    )


def _normalize_row(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "exchange": str(row.get("exchange") or "htx"),
        "symbol": str(row["symbol"]).upper(),
        "timeframe": str(row["timeframe"]),
        "open_time_ms": int(row["open_time_ms"]),
        "open": str(row["open"]),
        "high": str(row["high"]),
        "low": str(row["low"]),
        "close": str(row["close"]),
        "volume": str(row["volume"]),
        "closed": bool(row.get("closed", True)),
        "source": str(row.get("source") or "archive"),
    }


def write_klines_parquet(
    root_dir: Path,
    rows: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """按 ``(exchange, symbol, timeframe, YYYY-MM)`` 幂等合并写入 Parquet（原子替换）。"""
    buckets: dict[tuple[str, str, str, str], dict[int, dict[str, Any]]] = defaultdict(dict)
    for raw in rows:
        norm = _normalize_row(raw)
        key = (
            norm["exchange"],
            norm["symbol"],
            norm["timeframe"],
            _month_key(norm["open_time_ms"]),
        )
        buckets[key][norm["open_time_ms"]] = norm

    if not buckets:
        return {"files_written": 0, "rows_written": 0, "files": []}

    files_written: list[str] = []
    total_rows = 0
    for (ex, sym, tf, month), incoming in buckets.items():
        path = _partition_path(root_dir, exchange=ex, symbol=sym, timeframe=tf, month=month)
        path.parent.mkdir(parents=True, exist_ok=True)
        merged: dict[int, dict[str, Any]] = {}
        if path.exists():
            existing_table = pq.read_table(path)
            for item in existing_table.to_pylist():
                norm_existing = _normalize_row(item)
                merged[norm_existing["open_time_ms"]] = norm_existing
        merged.update(incoming)
        ordered = [merged[ts] for ts in sorted(merged)]
        table = pa.Table.from_pylist(ordered, schema=_SCHEMA)
        tmp_path = path.with_suffix(".parquet.tmp")
        pq.write_table(table, tmp_path, compression="zstd")
        os.replace(tmp_path, path)
        files_written.append(str(path))
        total_rows += len(incoming)

    return {
        "files_written": len(files_written),
        "rows_written": total_rows,
        "files": files_written,
    }


def verify_parquet_archive(
    root_dir: Path,
    rows: Sequence[Mapping[str, Any]],
) -> tuple[bool, str]:
    """回读校验待归档的每条 K 线键均已可靠落盘于 Parquet 分区中。"""
    expected: dict[tuple[str, str, str, str], set[int]] = defaultdict(set)
    for raw in rows:
        norm = _normalize_row(raw)
        key = (
            norm["exchange"],
            norm["symbol"],
            norm["timeframe"],
            _month_key(norm["open_time_ms"]),
        )
        expected[key].add(norm["open_time_ms"])

    for (ex, sym, tf, month), expected_ts in expected.items():
        path = _partition_path(root_dir, exchange=ex, symbol=sym, timeframe=tf, month=month)
        if not path.exists():
            return False, f"缺少归档分区文件: {path}"
        try:
            table = pq.read_table(path, columns=["open_time_ms"])
            actual_ts = {int(v) for v in table.column("open_time_ms").to_pylist()}
        except Exception as exc:
            return False, f"归档文件校验失败 ({path}): {exc}"
        missing = expected_ts - actual_ts
        if missing:
            return False, f"归档缺失 {len(missing)} 条 K 线 ({path})"
    return True, ""


def read_klines_parquet(
    root_dir: Path,
    symbol: str,
    timeframe: str,
    *,
    start_ms: int | None = None,
    end_ms: int | None = None,
    exchange: str = "htx",
) -> list[dict[str, Any]]:
    """从 Parquet 研究冷湖读取指定币种/周期（可选时间区间）的升序 K 线列表。"""
    part_dir = (
        root_dir / f"exchange={exchange}" / f"symbol={symbol.upper()}" / f"timeframe={timeframe}"
    )
    if not part_dir.is_dir():
        return []
    out: dict[int, dict[str, Any]] = {}
    for file in sorted(part_dir.glob("part-*.parquet")):
        table = pq.read_table(file)
        for item in table.to_pylist():
            ts = int(item["open_time_ms"])
            if start_ms is not None and ts < start_ms:
                continue
            if end_ms is not None and ts > end_ms:
                continue
            out[ts] = _normalize_row(item)
    return [out[ts] for ts in sorted(out)]


def compute_kline_quality_report(
    rows: Sequence[Mapping[str, Any]],
    *,
    step_ms: int,
) -> dict[str, Any]:
    """统计 K 线数据集质量：缺口数、连续/总零振幅比例与中位振幅占比。"""
    if not rows:
        return {
            "bar_count": 0,
            "gap_count": 0,
            "flat_bar_count": 0,
            "flat_bar_ratio": 0.0,
            "median_range_pct": 0.0,
            "first_open_time_ms": None,
            "last_open_time_ms": None,
        }
    ordered = sorted(rows, key=lambda r: int(r["open_time_ms"]))
    gap_count = 0
    flat_count = 0
    max_consecutive_flat = 0
    cur_flat = 0
    ranges_pct: list[float] = []
    prev_ts: int | None = None
    for row in ordered:
        ts = int(row["open_time_ms"])
        if prev_ts is not None and step_ms > 0 and ts - prev_ts > step_ms:
            gap_count += (ts - prev_ts) // step_ms - 1
        prev_ts = ts
        hi = float(row["high"])
        lo = float(row["low"])
        cl = float(row["close"])
        if hi <= lo:
            flat_count += 1
            cur_flat += 1
            max_consecutive_flat = max(max_consecutive_flat, cur_flat)
        else:
            cur_flat = 0
        if cl > 0:
            ranges_pct.append((hi - lo) / cl)
    n = len(ordered)
    return {
        "bar_count": n,
        "gap_count": gap_count,
        "flat_bar_count": flat_count,
        "flat_bar_ratio": round(flat_count / n, 4),
        "max_consecutive_flat": max_consecutive_flat,
        "median_range_pct": round(median(ranges_pct), 6) if ranges_pct else 0.0,
        "first_open_time_ms": int(ordered[0]["open_time_ms"]),
        "last_open_time_ms": int(ordered[-1]["open_time_ms"]),
    }


__all__ = [
    "compute_kline_quality_report",
    "read_klines_parquet",
    "verify_parquet_archive",
    "write_klines_parquet",
]
