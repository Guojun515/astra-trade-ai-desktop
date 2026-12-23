"""文档解析器单元测试（md / csv / json / xlsx / docx / pdf）。"""

from __future__ import annotations

import json
from pathlib import Path

import docx
import openpyxl
import pytest
from pypdf import PdfWriter

from astra_trade.backend.modules.agent.chat.common.docs import (
    DocumentParseError,
    parse_document,
)


def test_parse_md_csv_json_xlsx_docx_and_pdf(tmp_path: Path) -> None:
    """验证 md / csv / json / xlsx / docx / pdf 六类文档解析与分块。"""
    md_file = tmp_path / "note.md"
    md_file.write_text("# 复盘\n" + ("BTC 突破 70000。\n" * 80), encoding="utf-8")
    parsed_md = parse_document(md_file, chunk_size=300, overlap=50)
    assert parsed_md.file_ext == "md"
    assert len(parsed_md.chunks) >= 2

    csv_file = tmp_path / "trades.csv"
    csv_file.write_text("symbol,pnl\nBTC-USDT,120.5\nETH-USDT,-30\n", encoding="utf-8")
    parsed_csv = parse_document(csv_file)
    assert "BTC-USDT" in parsed_csv.text

    json_file = tmp_path / "summary.json"
    json_file.write_text(json.dumps({"win_rate": 0.62}), encoding="utf-8")
    assert "0.62" in parse_document(json_file).text

    xlsx_file = tmp_path / "sheet.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Trades"
    ws.append(["symbol", "qty"])
    ws.append(["SOL-USDT", 15])
    wb.save(xlsx_file)
    parsed_xlsx = parse_document(xlsx_file)
    assert "SOL-USDT" in parsed_xlsx.text

    docx_file = tmp_path / "memo.docx"
    document = docx.Document()
    document.add_paragraph("风控纪律：单笔风险不超过 1%。")
    document.save(str(docx_file))
    parsed_docx = parse_document(docx_file)
    assert "单笔风险" in parsed_docx.text

    pdf_file = tmp_path / "blank.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    with pdf_file.open("wb") as fh:
        writer.write(fh)
    parsed_pdf = parse_document(pdf_file)
    assert parsed_pdf.file_ext == "pdf"


def test_parse_rejects_unsupported_extension(tmp_path: Path) -> None:
    """验证拒绝未支持的文件扩展名。"""
    exe = tmp_path / "bad.exe"
    exe.write_bytes(b"MZ")
    with pytest.raises(DocumentParseError):
        parse_document(exe)
