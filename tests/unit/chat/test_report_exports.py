"""T11 HTML / PDF / DOCX / Markdown 报告导出与中文编码验证测试。"""

from __future__ import annotations

from pathlib import Path

import docx
from pypdf import PdfReader

from astra_trade.backend.modules.agent.chat.common.exports import (
    export_report,
    export_session_transcript,
    render_svg_bar_chart,
)


def test_report_exports_html_pdf_docx_and_session(tmp_path: Path) -> None:
    """校验 4 种报告格式、SVG 图表与中文 PDF 非空页数及会话导出。"""
    svg = render_svg_bar_chart(["BTC", "ETH"], [120.5, -45.0], title="盈亏分布")
    assert "<svg" in svg

    html_res = export_report(
        tmp_path,
        fmt="html",
        template_name="trade_review",
        title="今日交易复盘",
        summary="整体胜率良好，严格执行止损。",
        metrics={"已实现盈亏": "+75.5 USDT", "胜率": "66.7%"},
        sections=[
            {
                "title": "成交明细",
                "rows": [{"symbol": "BTC-USDT", "pnl": 120.5, "api_key": "sk-hidden-123456"}],
            }
        ],
        chart_svg=svg,
    )
    html_text = html_res.file_path.read_text(encoding="utf-8")
    assert "今日交易复盘" in html_text
    assert "sk-hidden-123456" not in html_text
    assert "[REDACTED]" in html_text

    docx_res = export_report(
        tmp_path,
        fmt="docx",
        template_name="risk_check",
        title="风控体检报告",
        summary="止损覆盖率 100%。",
        sections=[{"title": "持仓", "rows": [{"symbol": "ETH-USDT", "lev": 3}]}],
    )
    loaded = docx.Document(str(docx_res.file_path))
    assert any("风控体检报告" in p.text for p in loaded.paragraphs)

    pdf_res = export_report(
        tmp_path,
        fmt="pdf",
        template_name="strategy_brief",
        title="策略说明书",
        summary="BTC-USDT 波段做多方案，严格止损保护。",
        metrics={"杠杆": "3x", "净期望R": "1.8"},
    )
    assert pdf_res.file_path.exists()
    reader = PdfReader(str(pdf_res.file_path))
    assert len(reader.pages) >= 1
    assert pdf_res.size_bytes > 500

    sess_res = export_session_transcript(
        tmp_path,
        title="BTC 复盘对话",
        messages=[
            {"role": "user", "content": "总结今天的交易"},
            {"role": "assistant", "content": "今天共成交 3 笔，净盈利 75.5 USDT。"},
        ],
        fmt="md",
    )
    assert "今天共成交 3 笔" in sess_res.file_path.read_text(encoding="utf-8")
