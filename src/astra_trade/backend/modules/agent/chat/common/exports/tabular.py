"""表格导出器：直读数据集/行列表生成 CSV / XLSX / Markdown（不经模型搬运）。"""

from __future__ import annotations

import csv
import json
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from astra_trade.backend.modules.agent.chat.common.exports.redact import (
    is_sensitive_key,
    redact_value,
)
from astra_trade.common.utils.ids import new_id

SUPPORTED_TABULAR_FORMATS = frozenset({"csv", "xlsx", "md"})


@dataclass(frozen=True, slots=True)
class ExportResult:
    """导出产物元数据。"""

    export_id: str
    format: str
    title: str
    file_path: Path
    size_bytes: int
    row_count: int
    redacted: bool


def iter_jsonl_rows(file_path: str | Path) -> Iterator[dict[str, Any]]:
    """逐行流式读取 JSONL 数据集，避免大文件占满内存。"""
    with Path(file_path).open("r", encoding="utf-8") as fh:
        for line in fh:
            raw = line.strip()
            if not raw:
                continue
            try:
                item = json.loads(raw)
            except ValueError:
                continue
            if isinstance(item, Mapping):
                yield dict(item)


def _format_cell(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return value


def _sanitize_row(row: Mapping[str, Any], *, redact: bool) -> dict[str, Any]:
    if not redact:
        return dict(row)
    return {
        str(k): ("[REDACTED]" if is_sensitive_key(str(k)) else redact_value(v))
        for k, v in row.items()
    }


def export_tabular(
    exports_dir: Path,
    rows: Iterable[Mapping[str, Any]],
    *,
    fmt: str,
    title: str = "导出数据",
    columns: Sequence[str] | None = None,
    redact: bool = True,
    export_id: str | None = None,
) -> ExportResult:
    """导出 CSV / XLSX / Markdown 文件（同步函数，供受限线程池调用）。"""
    normalized_fmt = fmt.strip().lower().lstrip(".")
    if normalized_fmt == "markdown":
        normalized_fmt = "md"
    if normalized_fmt not in SUPPORTED_TABULAR_FORMATS:
        raise ValueError(f"不支持的表格导出格式: {fmt}")

    exports_dir.mkdir(parents=True, exist_ok=True)
    exp_id = export_id or new_id("exp")
    out_path = exports_dir / f"{exp_id}.{normalized_fmt}"
    header: list[str] = [str(c) for c in columns] if columns else []
    row_count = 0

    if normalized_fmt == "csv":
        with out_path.open("w", encoding="utf-8-sig", newline="") as fh:
            writer: Any = None
            for raw_row in rows:
                row = _sanitize_row(raw_row, redact=redact)
                if not header:
                    header = list(row.keys())
                if writer is None:
                    writer = csv.writer(fh)
                    writer.writerow(header)
                writer.writerow([_format_cell(row.get(col)) for col in header])
                row_count += 1
            if writer is None and header:
                csv.writer(fh).writerow(header)
    elif normalized_fmt == "xlsx":
        import openpyxl

        wb = openpyxl.Workbook(write_only=True)
        ws = wb.create_sheet(title=title[:31] or "Sheet1")
        wrote_header = False
        for raw_row in rows:
            row = _sanitize_row(raw_row, redact=redact)
            if not header:
                header = list(row.keys())
            if not wrote_header:
                ws.append(header)
                wrote_header = True
            ws.append([_format_cell(row.get(col)) for col in header])
            row_count += 1
        if not wrote_header and header:
            ws.append(header)
        wb.save(out_path)
    else:
        lines: list[str] = [f"# {title}", ""]
        wrote_header = False
        for raw_row in rows:
            row = _sanitize_row(raw_row, redact=redact)
            if not header:
                header = list(row.keys())
            if not wrote_header:
                lines.append("| " + " | ".join(header) + " |")
                lines.append("| " + " | ".join("---" for _ in header) + " |")
                wrote_header = True
            cells = [
                str(_format_cell(row.get(col))).replace("\n", " ").replace("|", "\\|")
                for col in header
            ]
            lines.append("| " + " | ".join(cells) + " |")
            row_count += 1
        if not wrote_header:
            lines.append("_（无数据）_")
        out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    return ExportResult(
        export_id=exp_id,
        format=normalized_fmt,
        title=title,
        file_path=out_path,
        size_bytes=out_path.stat().st_size,
        row_count=row_count,
        redacted=redact,
    )


__all__ = [
    "SUPPORTED_TABULAR_FORMATS",
    "ExportResult",
    "export_tabular",
    "iter_jsonl_rows",
]
