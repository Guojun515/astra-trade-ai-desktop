"""本地数据集句柄（JSONL）读写与白名单查询（禁止任意 SQL / eval）。"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from astra_trade.common.utils.ids import new_id


def infer_schema(sample_rows: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    """从样例行推断字段名与类型。"""
    fields: dict[str, str] = {}
    for row in sample_rows[:50]:
        for key, value in row.items():
            if key not in fields:
                fields[str(key)] = type(value).__name__
    return [{"name": k, "type": v} for k, v in fields.items()]


def write_dataset_jsonl(
    datasets_dir: Path,
    rows: Iterable[Mapping[str, Any]],
    *,
    dataset_id: str | None = None,
) -> tuple[str, Path, int, list[dict[str, str]]]:
    """流式将行数据写入 JSONL 文件，返回 ``(dataset_id, path, row_count, schema)``。"""
    datasets_dir.mkdir(parents=True, exist_ok=True)
    ds_id = dataset_id or new_id("ds")
    path = datasets_dir / f"{ds_id}.jsonl"
    samples: list[Mapping[str, Any]] = []
    count = 0
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            item = dict(row)
            if len(samples) < 50:
                samples.append(item)
            fh.write(json.dumps(item, ensure_ascii=False, default=str) + "\n")
            count += 1
    return ds_id, path, count, infer_schema(samples)


def _match_filters(row: Mapping[str, Any], filters: Mapping[str, Any] | None) -> bool:
    if not filters:
        return True
    for key, expected in filters.items():
        actual = row.get(key)
        if isinstance(expected, Mapping):
            for op, target in expected.items():
                if op == "eq" and actual != target:
                    return False
                if op == "ne" and actual == target:
                    return False
                if op == "in" and isinstance(target, (list, tuple, set)) and actual not in target:
                    return False
                if op in {"gt", "gte", "lt", "lte"}:
                    try:
                        a_num = float(actual)  # type: ignore[arg-type]
                        t_num = float(target)
                    except (TypeError, ValueError):
                        return False
                    if op == "gt" and not (a_num > t_num):
                        return False
                    if op == "gte" and not (a_num >= t_num):
                        return False
                    if op == "lt" and not (a_num < t_num):
                        return False
                    if op == "lte" and not (a_num <= t_num):
                        return False
        elif actual != expected:
            return False
    return True


def query_dataset_jsonl(
    file_path: str | Path,
    *,
    filters: Mapping[str, Any] | None = None,
    fields: Sequence[str] | None = None,
    sort_by: str | None = None,
    descending: bool = False,
    offset: int = 0,
    limit: int = 50,
) -> dict[str, Any]:
    """对 JSONL 数据集执行白名单过滤、投影、排序与分页查询。"""
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"数据集文件不存在: {path}")
    matched: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            raw = line.strip()
            if not raw:
                continue
            try:
                item = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(item, Mapping):
                continue
            if _match_filters(item, filters):
                matched.append(dict(item))
    total = len(matched)
    if sort_by:
        matched.sort(
            key=lambda r: (r.get(sort_by) is None, str(r.get(sort_by, ""))),
            reverse=descending,
        )
    safe_offset = max(0, int(offset))
    safe_limit = max(1, min(int(limit), 200))
    page = matched[safe_offset : safe_offset + safe_limit]
    if fields:
        allowed = [str(f) for f in fields]
        page = [{k: row.get(k) for k in allowed if k in row} for row in page]
    return {
        "total": total,
        "offset": safe_offset,
        "limit": safe_limit,
        "rows": page,
        "truncated": safe_offset + len(page) < total,
    }


__all__ = ["infer_schema", "query_dataset_jsonl", "write_dataset_jsonl"]
