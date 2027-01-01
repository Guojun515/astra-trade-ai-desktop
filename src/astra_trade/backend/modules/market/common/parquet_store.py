"""研究冷湖 Parquet 分区存储、归档回读校验与质量/回测报告工具。

分区目录布局（遵循 0.2.3 规范 §4.4）：
- K 线：``<root>/klines/exchange=<ex>/symbol=<SYM>/tf=<short>/<YYYY>.parquet``
- 衍生品：``<root>/derivatives/exchange=<ex>/symbol=<SYM>/<YYYY>.parquet``
- 回测报告：``<root>/reports/backtests/<name>.json`` / ``.parquet``
- 数据质量报告：``<root>/reports/quality/<name>.json``

用于 0.2.3 冷热分层（热表 SQLite ``market_kline`` 保留 30–90 天且每序列 ≥250 根，
冷数据归档并校验通过后方可裁剪热表）与分钟级研究回测直读。
"""

from __future__ import annotations

import json
import os
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from statistics import median
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

DEFAULT_RESEARCH_ROOT: Path = Path(__file__).resolve().parents[6] / "data" / "research"

_TF_TO_SHORT: dict[str, str] = {
    "1m": "1m",
    "1min": "1m",
    "5m": "5m",
    "5min": "5m",
    "15m": "15m",
    "15min": "15m",
    "30m": "30m",
    "30min": "30m",
    "1h": "1h",
    "60min": "1h",
    "4h": "4h",
    "4hour": "4h",
    "1d": "1d",
    "1day": "1d",
    "1w": "1w",
    "1week": "1w",
}

_KLINE_SCHEMA = pa.schema(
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

_DERIVATIVE_SCHEMA = pa.schema(
    [
        ("exchange", pa.string()),
        ("symbol", pa.string()),
        ("metric", pa.string()),
        ("period", pa.string()),
        ("value", pa.string()),
        ("ts_ms", pa.int64()),
        ("source", pa.string()),
    ]
)


def short_timeframe(timeframe: str) -> str:
    """将 HTX 官方周期名（如 ``60min``）归一化为 §4.4 短周期名（如 ``1h``）。"""
    key = str(timeframe or "").strip().lower()
    return _TF_TO_SHORT.get(key, key)


def _year_key(ts_ms: int) -> str:
    """将 UTC 毫秒时间戳转换为 ``YYYY`` 年分区名。"""
    return datetime.fromtimestamp(ts_ms / 1000.0, tz=UTC).strftime("%Y")


def kline_partition_path(
    root_dir: Path,
    *,
    exchange: str,
    symbol: str,
    timeframe: str,
    year: str,
) -> Path:
    """返回符合 §4.4 的 K 线 Parquet 年分区文件路径。"""
    tf_short = short_timeframe(timeframe)
    return (
        root_dir
        / "klines"
        / f"exchange={exchange}"
        / f"symbol={symbol.upper()}"
        / f"tf={tf_short}"
        / f"{year}.parquet"
    )


def derivative_partition_path(
    root_dir: Path,
    *,
    exchange: str,
    symbol: str,
    year: str,
) -> Path:
    """返回符合 §4.4 的衍生品 Parquet 年分区文件路径。"""
    return (
        root_dir
        / "derivatives"
        / f"exchange={exchange}"
        / f"symbol={symbol.upper()}"
        / f"{year}.parquet"
    )


def backtest_report_path(root_dir: Path, name: str, *, ext: str = "json") -> Path:
    """返回 ``<root>/reports/backtests/<name>.<ext>`` 路径。"""
    clean_ext = ext.lstrip(".").lower()
    return root_dir / "reports" / "backtests" / f"{name}.{clean_ext}"


def quality_report_path(root_dir: Path, name: str) -> Path:
    """返回 ``<root>/reports/quality/<name>.json`` 路径。"""
    return root_dir / "reports" / "quality" / f"{name}.json"


def _normalize_kline_row(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "exchange": str(row.get("exchange") or "htx"),
        "symbol": str(row["symbol"]).upper(),
        "timeframe": short_timeframe(str(row["timeframe"])),
        "open_time_ms": int(row["open_time_ms"]),
        "open": str(row["open"]),
        "high": str(row["high"]),
        "low": str(row["low"]),
        "close": str(row["close"]),
        "volume": str(row["volume"]),
        "closed": bool(row.get("closed", True)),
        "source": str(row.get("source") or "archive"),
    }


def _normalize_derivative_row(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "exchange": str(row.get("exchange") or "htx"),
        "symbol": str(row["symbol"]).upper(),
        "metric": str(row["metric"]).strip().lower(),
        "period": str(row.get("period") or ""),
        "value": str(row["value"]),
        "ts_ms": int(row["ts_ms"]),
        "source": str(row.get("source") or "archive"),
    }


def _atomic_write_parquet(table: pa.Table, path: Path) -> None:
    """先写入同目录临时文件再 ``os.replace`` 原子替换，防止半写损坏。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(f"{path.suffix}.tmp")
    pq.write_table(table, tmp_path, compression="zstd")
    os.replace(tmp_path, path)


def _atomic_write_json(payload: Any, path: Path) -> Path:
    """原子写入 JSON 报告文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(f"{path.suffix}.tmp")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_path, path)
    return path


def write_klines_parquet(
    root_dir: Path,
    rows: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """按 ``(exchange, symbol, tf=<short>, <YYYY>)`` 幂等合并写入 Parquet（原子替换）。"""
    buckets: dict[tuple[str, str, str, str], dict[int, dict[str, Any]]] = defaultdict(dict)
    for raw in rows:
        norm = _normalize_kline_row(raw)
        key = (
            norm["exchange"],
            norm["symbol"],
            norm["timeframe"],
            _year_key(norm["open_time_ms"]),
        )
        buckets[key][norm["open_time_ms"]] = norm

    if not buckets:
        return {"files_written": 0, "rows_written": 0, "files": []}

    files_written: list[str] = []
    total_rows = 0
    for (ex, sym, tf, year), incoming in buckets.items():
        path = kline_partition_path(root_dir, exchange=ex, symbol=sym, timeframe=tf, year=year)
        merged: dict[int, dict[str, Any]] = {}
        if path.exists():
            existing_table = pq.read_table(path)
            for item in existing_table.to_pylist():
                norm_existing = _normalize_kline_row(item)
                merged[norm_existing["open_time_ms"]] = norm_existing
        merged.update(incoming)
        ordered = [merged[ts] for ts in sorted(merged)]
        table = pa.Table.from_pylist(ordered, schema=_KLINE_SCHEMA)
        _atomic_write_parquet(table, path)
        files_written.append(str(path))
        total_rows += len(incoming)

    return {
        "files_written": len(files_written),
        "rows_written": total_rows,
        "files": files_written,
    }


def verify_parquet_archive_detailed(
    root_dir: Path,
    rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """回读校验归档 K 线数量、缺失键与时间范围，返回完整诊断字典。"""
    expected: dict[tuple[str, str, str, str], set[int]] = defaultdict(set)
    for raw in rows:
        norm = _normalize_kline_row(raw)
        key = (
            norm["exchange"],
            norm["symbol"],
            norm["timeframe"],
            _year_key(norm["open_time_ms"]),
        )
        expected[key].add(norm["open_time_ms"])

    diagnostics: list[dict[str, Any]] = []
    total_expected = 0
    total_missing = 0
    for (ex, sym, tf, year), expected_ts in sorted(expected.items()):
        path = kline_partition_path(root_dir, exchange=ex, symbol=sym, timeframe=tf, year=year)
        total_expected += len(expected_ts)
        exp_min = min(expected_ts)
        exp_max = max(expected_ts)
        if not path.exists():
            total_missing += len(expected_ts)
            err = f"缺少归档分区文件: {path}"
            return {
                "ok": False,
                "error": err,
                "expected_count": total_expected,
                "missing_count": total_missing,
                "partitions": diagnostics,
            }
        try:
            table = pq.read_table(path, columns=["open_time_ms"])
            actual_ts = {int(v) for v in table.column("open_time_ms").to_pylist()}
        except Exception as exc:
            err = f"归档文件校验失败 ({path}): {exc}"
            return {
                "ok": False,
                "error": err,
                "expected_count": total_expected,
                "missing_count": len(expected_ts),
                "partitions": diagnostics,
            }
        missing = expected_ts - actual_ts
        actual_min = min(actual_ts) if actual_ts else None
        actual_max = max(actual_ts) if actual_ts else None
        in_range = (
            actual_min is not None
            and actual_max is not None
            and actual_min <= exp_min
            and actual_max >= exp_max
        )
        diagnostics.append(
            {
                "path": str(path),
                "expected_count": len(expected_ts),
                "actual_count": len(actual_ts),
                "missing_count": len(missing),
                "expected_range_ms": [exp_min, exp_max],
                "actual_range_ms": [actual_min, actual_max],
                "range_covered": in_range,
            }
        )
        if missing:
            total_missing += len(missing)
            err = f"归档缺失 {len(missing)} 条 K 线 ({path})"
            return {
                "ok": False,
                "error": err,
                "expected_count": total_expected,
                "missing_count": total_missing,
                "partitions": diagnostics,
            }
        if not in_range:
            err = f"归档时间范围未完全覆盖 ({path})"
            return {
                "ok": False,
                "error": err,
                "expected_count": total_expected,
                "missing_count": 0,
                "partitions": diagnostics,
            }

    return {
        "ok": True,
        "error": "",
        "expected_count": total_expected,
        "missing_count": 0,
        "partitions": diagnostics,
    }


def verify_parquet_archive(
    root_dir: Path,
    rows: Sequence[Mapping[str, Any]],
) -> tuple[bool, str]:
    """回读校验待归档的每条 K 线键与时间范围均已可靠落盘于 Parquet 分区。"""
    diag = verify_parquet_archive_detailed(root_dir, rows)
    return bool(diag["ok"]), str(diag["error"])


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
    tf_short = short_timeframe(timeframe)
    part_dir = (
        root_dir / "klines" / f"exchange={exchange}" / f"symbol={symbol.upper()}" / f"tf={tf_short}"
    )
    if not part_dir.is_dir():
        return []
    out: dict[int, dict[str, Any]] = {}
    for file in sorted(part_dir.glob("*.parquet")):
        table = pq.read_table(file)
        for item in table.to_pylist():
            ts = int(item["open_time_ms"])
            if start_ms is not None and ts < start_ms:
                continue
            if end_ms is not None and ts > end_ms:
                continue
            out[ts] = _normalize_kline_row(item)
    return [out[ts] for ts in sorted(out)]


def write_derivatives_parquet(
    root_dir: Path,
    rows: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """按 ``(exchange, symbol, <YYYY>)`` 幂等合并写入衍生品 Parquet（原子替换）。"""
    buckets: dict[tuple[str, str, str], dict[tuple[str, str, int], dict[str, Any]]] = defaultdict(
        dict
    )
    for raw in rows:
        norm = _normalize_derivative_row(raw)
        key = (norm["exchange"], norm["symbol"], _year_key(norm["ts_ms"]))
        buckets[key][(norm["metric"], norm["period"], norm["ts_ms"])] = norm

    if not buckets:
        return {"files_written": 0, "rows_written": 0, "files": []}

    files_written: list[str] = []
    total_rows = 0
    for (ex, sym, year), incoming in buckets.items():
        path = derivative_partition_path(root_dir, exchange=ex, symbol=sym, year=year)
        merged: dict[tuple[str, str, int], dict[str, Any]] = {}
        if path.exists():
            existing_table = pq.read_table(path)
            for item in existing_table.to_pylist():
                norm_existing = _normalize_derivative_row(item)
                merged[
                    (norm_existing["metric"], norm_existing["period"], norm_existing["ts_ms"])
                ] = norm_existing
        merged.update(incoming)
        ordered = [merged[k] for k in sorted(merged, key=lambda k: (k[2], k[0], k[1]))]
        table = pa.Table.from_pylist(ordered, schema=_DERIVATIVE_SCHEMA)
        _atomic_write_parquet(table, path)
        files_written.append(str(path))
        total_rows += len(incoming)

    return {
        "files_written": len(files_written),
        "rows_written": total_rows,
        "files": files_written,
    }


def read_derivatives_parquet(
    root_dir: Path,
    symbol: str,
    *,
    metric: str | None = None,
    start_ms: int | None = None,
    end_ms: int | None = None,
    exchange: str = "htx",
) -> list[dict[str, Any]]:
    """从 Parquet 研究冷湖读取指定币种（可选指标与时间范围）的升序衍生品记录。"""
    part_dir = root_dir / "derivatives" / f"exchange={exchange}" / f"symbol={symbol.upper()}"
    if not part_dir.is_dir():
        return []
    wanted_metric = metric.strip().lower() if metric else None
    out: dict[tuple[str, str, int], dict[str, Any]] = {}
    for file in sorted(part_dir.glob("*.parquet")):
        table = pq.read_table(file)
        for item in table.to_pylist():
            norm = _normalize_derivative_row(item)
            if wanted_metric and norm["metric"] != wanted_metric:
                continue
            if start_ms is not None and norm["ts_ms"] < start_ms:
                continue
            if end_ms is not None and norm["ts_ms"] > end_ms:
                continue
            out[(norm["metric"], norm["period"], norm["ts_ms"])] = norm
    return [out[k] for k in sorted(out, key=lambda k: (k[2], k[0], k[1]))]


def write_backtest_report(
    root_dir: Path,
    name: str,
    summary: Mapping[str, Any],
    *,
    trades: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, str]:
    """原子保存回测摘要 JSON 与可选成交明细 Parquet 到 ``reports/backtests/``。"""
    json_path = _atomic_write_json(dict(summary), backtest_report_path(root_dir, name, ext="json"))
    result = {"summary_json": str(json_path)}
    if trades:
        parquet_path = backtest_report_path(root_dir, name, ext="parquet")
        table = pa.Table.from_pylist([dict(t) for t in trades])
        _atomic_write_parquet(table, parquet_path)
        result["trades_parquet"] = str(parquet_path)
    return result


def write_quality_report(
    root_dir: Path,
    name: str,
    report: Mapping[str, Any],
) -> Path:
    """原子保存数据质量报告 JSON 到 ``reports/quality/``。"""
    return _atomic_write_json(dict(report), quality_report_path(root_dir, name))


def compute_kline_quality_report(
    rows: Sequence[Mapping[str, Any]],
    *,
    step_ms: int,
) -> dict[str, Any]:
    """统计 K 线数据集质量：缺口数、零振幅比例、中位振幅与零成交量连续异常段。"""
    if not rows:
        return {
            "bar_count": 0,
            "gap_count": 0,
            "flat_bar_count": 0,
            "flat_bar_ratio": 0.0,
            "max_consecutive_flat": 0,
            "zero_volume_count": 0,
            "max_consecutive_zero_volume": 0,
            "median_range_pct": 0.0,
            "first_open_time_ms": None,
            "last_open_time_ms": None,
        }
    ordered = sorted(rows, key=lambda r: int(r["open_time_ms"]))
    gap_count = 0
    flat_count = 0
    max_consecutive_flat = 0
    cur_flat = 0
    zero_vol_count = 0
    max_consecutive_zero_vol = 0
    cur_zero_vol = 0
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
        vol = float(row.get("volume", 0.0))
        if hi <= lo:
            flat_count += 1
            cur_flat += 1
            max_consecutive_flat = max(max_consecutive_flat, cur_flat)
        else:
            cur_flat = 0
        if vol <= 0.0:
            zero_vol_count += 1
            cur_zero_vol += 1
            max_consecutive_zero_vol = max(max_consecutive_zero_vol, cur_zero_vol)
        else:
            cur_zero_vol = 0
        if cl > 0:
            ranges_pct.append((hi - lo) / cl)
    n = len(ordered)
    return {
        "bar_count": n,
        "gap_count": gap_count,
        "flat_bar_count": flat_count,
        "flat_bar_ratio": round(flat_count / n, 4),
        "max_consecutive_flat": max_consecutive_flat,
        "zero_volume_count": zero_vol_count,
        "max_consecutive_zero_volume": max_consecutive_zero_vol,
        "median_range_pct": round(median(ranges_pct), 6) if ranges_pct else 0.0,
        "first_open_time_ms": int(ordered[0]["open_time_ms"]),
        "last_open_time_ms": int(ordered[-1]["open_time_ms"]),
    }


__all__ = [
    "DEFAULT_RESEARCH_ROOT",
    "backtest_report_path",
    "compute_kline_quality_report",
    "derivative_partition_path",
    "kline_partition_path",
    "quality_report_path",
    "read_derivatives_parquet",
    "read_klines_parquet",
    "short_timeframe",
    "verify_parquet_archive",
    "verify_parquet_archive_detailed",
    "write_backtest_report",
    "write_derivatives_parquet",
    "write_klines_parquet",
    "write_quality_report",
]
