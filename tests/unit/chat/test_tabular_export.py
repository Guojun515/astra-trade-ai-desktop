"""数据集句柄与 CSV/XLSX/MD 大批量导出（1 万行不经模型）单元测试。"""

from __future__ import annotations

from pathlib import Path

import openpyxl

from astra_trade.backend.modules.agent.chat.common.datasets import (
    query_dataset_jsonl,
    write_dataset_jsonl,
)
from astra_trade.backend.modules.agent.chat.common.exports import (
    export_tabular,
    iter_jsonl_rows,
)


def test_export_10k_rows_from_dataset_with_redaction(tmp_path: Path) -> None:
    """验证 1 万行数据集直接导出 CSV/XLSX/MD 并自动脱敏敏感字段。"""
    datasets_dir = tmp_path / "datasets"
    exports_dir = tmp_path / "exports"

    rows = (
        {
            "idx": i,
            "symbol": "BTC-USDT" if i % 2 == 0 else "ETH-USDT",
            "pnl": float(i - 5000),
            "api_key": f"sk-secret-key-{i:06d}",
            "note": f"Authorization Bearer abcdef123456_{i}",
        }
        for i in range(10_000)
    )
    ds_id, ds_path, row_count, schema = write_dataset_jsonl(datasets_dir, rows)
    assert ds_id.startswith("ds_")
    assert row_count == 10_000
    assert any(col["name"] == "symbol" for col in schema)

    # 白名单查询过滤与分页
    queried = query_dataset_jsonl(
        ds_path,
        filters={"symbol": "BTC-USDT", "pnl": {"gte": 4990}},
        fields=["idx", "symbol", "pnl"],
        limit=10,
    )
    assert queried["total"] == 5
    assert set(queried["rows"][0].keys()) == {"idx", "symbol", "pnl"}

    # 1 万行 CSV 导出 + 脱敏校验
    csv_res = export_tabular(
        exports_dir,
        iter_jsonl_rows(ds_path),
        fmt="csv",
        title="成交明细",
        redact=True,
    )
    assert csv_res.row_count == 10_000
    csv_sample = csv_res.file_path.read_text(encoding="utf-8-sig")[:2000]
    assert "sk-secret-key-" not in csv_sample
    assert "[REDACTED]" in csv_sample

    # 1 万行 XLSX 导出
    xlsx_res = export_tabular(
        exports_dir,
        iter_jsonl_rows(ds_path),
        fmt="xlsx",
        title="成交明细",
        columns=["idx", "symbol", "pnl"],
    )
    assert xlsx_res.row_count == 10_000
    wb = openpyxl.load_workbook(xlsx_res.file_path, read_only=True)
    try:
        ws = wb.active
        assert ws is not None
        assert sum(1 for _ in ws.iter_rows(values_only=True)) == 10_001
    finally:
        wb.close()

    # Markdown 导出
    md_res = export_tabular(
        exports_dir,
        queried["rows"],
        fmt="md",
        title="高盈利单",
    )
    md_text = md_res.file_path.read_text(encoding="utf-8")
    assert "# 高盈利单" in md_text
    assert "BTC-USDT" in md_text
