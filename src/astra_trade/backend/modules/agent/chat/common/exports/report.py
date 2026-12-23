"""HTML / PDF / DOCX 报告导出流水线（含 4 套内置 Jinja2 模板与 Windows 中文字体注册）。"""

from __future__ import annotations

import io
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from jinja2 import Environment, select_autoescape

from astra_trade.backend.modules.agent.chat.common.exports.redact import redact_value
from astra_trade.backend.modules.agent.chat.common.exports.tabular import ExportResult
from astra_trade.common.utils.ids import new_id

BUILTIN_REPORT_TEMPLATES: dict[str, dict[str, str]] = {
    "trade_review": {
        "title": "交易复盘报告",
        "subtitle": "成交明细、盈亏归因与风控执行摘要",
    },
    "signal_attribution": {
        "title": "信号归因报告",
        "subtitle": "机会发现评分、闸门放行率与净期望 R 分布",
    },
    "risk_check": {
        "title": "风控体检报告",
        "subtitle": "仓位集中度、杠杆上限与强制止损覆盖率核验",
    },
    "strategy_brief": {
        "title": "策略说明书",
        "subtitle": "策略参数、预期收益风险比与止损保护方案",
    },
}

_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<title>{{ title }}</title>
<style>
  @page { size: A4; margin: 1.5cm; }
  body { font-family: {{ font_family }}; color: #0f172a; font-size: 10.5pt; line-height: 1.55; }
  h1 { font-size: 18pt; margin: 0 0 4pt 0; color: #0f172a; }
  h2 { font-size: 13pt; margin: 14pt 0 6pt 0; border-bottom: 1px solid #e2e8f0; padding-bottom: 3pt; }
  .subtitle { color: #64748b; font-size: 10pt; margin-bottom: 12pt; }
  .metrics { width: 100%; border-collapse: collapse; margin: 8pt 0; }
  .metrics td { border: 1px solid #e2e8f0; padding: 6pt 8pt; background: #f8fafc; }
  .metric-label { font-size: 8.5pt; color: #64748b; }
  .metric-val { font-size: 12pt; font-weight: bold; }
  table.data { width: 100%; border-collapse: collapse; margin: 8pt 0; font-size: 9pt; }
  table.data th, table.data td { border: 1px solid #cbd5e1; padding: 4pt 6pt; text-align: left; }
  table.data th { background: #f1f5f9; }
  .chart { margin: 10pt 0; text-align: center; }
  .footer { margin-top: 18pt; font-size: 8.5pt; color: #94a3b8; }
</style>
</head>
<body>
  <h1>{{ title }}</h1>
  <div class="subtitle">{{ subtitle }}</div>
  {% if metrics %}
  <table class="metrics"><tr>
    {% for k, v in metrics %}
    <td><div class="metric-label">{{ k }}</div><div class="metric-val">{{ v }}</div></td>
    {% endfor %}
  </tr></table>
  {% endif %}
  {% if summary %}
  <h2>核心结论</h2>
  <p>{{ summary }}</p>
  {% endif %}
  {% if chart_svg %}
  <h2>图表摘要</h2>
  <div class="chart">{{ chart_svg | safe }}</div>
  {% endif %}
  {% for section in sections %}
  <h2>{{ section.title }}</h2>
  {% if section.content %}<p>{{ section.content }}</p>{% endif %}
  {% if section.rows %}
  <table class="data">
    <thead><tr>{% for col in section.columns %}<th>{{ col }}</th>{% endfor %}</tr></thead>
    <tbody>
      {% for row in section.rows %}
      <tr>{% for col in section.columns %}<td>{{ row.get(col, '') }}</td>{% endfor %}</tr>
      {% endfor %}
    </tbody>
  </table>
  {% endif %}
  {% endfor %}
  <div class="footer">AstraTrade AI 本地生成 · 内容已脱敏：{{ '是' if redacted else '否' }}</div>
</body>
</html>
"""

_CJK_FONT_CANDIDATES = (
    Path("C:/Windows/Fonts/msyh.ttc"),
    Path("C:/Windows/Fonts/simhei.ttf"),
    Path("C:/Windows/Fonts/simsun.ttc"),
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    Path("/System/Library/Fonts/PingFang.ttc"),
)

_REGISTERED_CJK_FONT: str | None = None


def _ensure_cjk_font_registered() -> str:
    """自动注册系统可用中文字体到 ReportLab，确保 PDF 中文不乱码。"""
    global _REGISTERED_CJK_FONT
    if _REGISTERED_CJK_FONT:
        return _REGISTERED_CJK_FONT
    try:
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont

        for path in _CJK_FONT_CANDIDATES:
            if not path.exists():
                continue
            try:
                font_name = "AstraCJK"
                if path.suffix.lower() == ".ttc":
                    pdfmetrics.registerFont(TTFont(font_name, str(path), subfontIndex=0))
                else:
                    pdfmetrics.registerFont(TTFont(font_name, str(path)))
                _REGISTERED_CJK_FONT = font_name
                return font_name
            except Exception:
                continue
    except Exception:
        pass
    _REGISTERED_CJK_FONT = "Helvetica"
    return _REGISTERED_CJK_FONT


def render_report_html(
    *,
    template_name: str = "trade_review",
    title: str = "",
    summary: str = "",
    metrics: Mapping[str, Any] | None = None,
    sections: Sequence[Mapping[str, Any]] = (),
    chart_svg: str = "",
    redact: bool = True,
) -> str:
    """使用 Jinja2 渲染 HTML 报告正文（4 套内置模板统一结构）。"""
    preset = BUILTIN_REPORT_TEMPLATES.get(template_name, BUILTIN_REPORT_TEMPLATES["trade_review"])
    safe_summary = str(redact_value(summary) if redact else summary)
    safe_metrics = [
        (str(k), str(redact_value(v) if redact else v)) for k, v in (metrics or {}).items()
    ]
    norm_sections: list[dict[str, Any]] = []
    for sec in sections:
        rows = list(sec.get("rows") or [])
        safe_rows = [redact_value(dict(r)) if redact else dict(r) for r in rows]
        cols = list(sec.get("columns") or (safe_rows[0].keys() if safe_rows else []))
        norm_sections.append(
            {
                "title": str(sec.get("title") or "明细"),
                "content": str(
                    redact_value(sec.get("content") or "") if redact else (sec.get("content") or "")
                ),
                "columns": [str(c) for c in cols],
                "rows": safe_rows,
            }
        )
    env = Environment(autoescape=select_autoescape(["html", "xml"]))
    tmpl = env.from_string(_HTML_TEMPLATE)
    font_family = f"'{_ensure_cjk_font_registered()}', 'Microsoft YaHei', sans-serif"
    return tmpl.render(
        title=title.strip() or preset["title"],
        subtitle=preset["subtitle"],
        summary=safe_summary,
        metrics=safe_metrics,
        sections=norm_sections,
        chart_svg=chart_svg,
        redacted=redact,
        font_family=font_family,
    )


def export_report(
    exports_dir: Path,
    *,
    fmt: str,
    template_name: str = "trade_review",
    title: str = "",
    summary: str = "",
    metrics: Mapping[str, Any] | None = None,
    sections: Sequence[Mapping[str, Any]] = (),
    chart_svg: str = "",
    redact: bool = True,
    export_id: str | None = None,
) -> ExportResult:
    """导出 HTML / PDF / DOCX / Markdown 报告文件。"""
    normalized_fmt = fmt.strip().lower().lstrip(".")
    if normalized_fmt == "markdown":
        normalized_fmt = "md"
    if normalized_fmt not in {"html", "pdf", "docx", "md"}:
        raise ValueError(f"不支持的报告格式: {fmt}")

    exports_dir.mkdir(parents=True, exist_ok=True)
    exp_id = export_id or new_id("rpt")
    preset = BUILTIN_REPORT_TEMPLATES.get(template_name, BUILTIN_REPORT_TEMPLATES["trade_review"])
    report_title = title.strip() or preset["title"]
    out_path = exports_dir / f"{exp_id}.{normalized_fmt}"
    row_count = sum(len(list(sec.get("rows") or [])) for sec in sections)

    if normalized_fmt == "html":
        html_text = render_report_html(
            template_name=template_name,
            title=report_title,
            summary=summary,
            metrics=metrics,
            sections=sections,
            chart_svg=chart_svg,
            redact=redact,
        )
        out_path.write_text(html_text, encoding="utf-8")
    elif normalized_fmt == "pdf":
        html_text = render_report_html(
            template_name=template_name,
            title=report_title,
            summary=summary,
            metrics=metrics,
            sections=sections,
            chart_svg="",  # xhtml2pdf 对复杂内联 SVG 支持不一，正文与表格稳定渲染
            redact=redact,
        )
        from xhtml2pdf import pisa

        buf = io.BytesIO()
        status = pisa.CreatePDF(io.BytesIO(html_text.encode("utf-8")), dest=buf, encoding="utf-8")
        if status.err:
            raise RuntimeError(f"PDF 渲染失败（错误数={status.err}）")
        out_path.write_bytes(buf.getvalue())
    elif normalized_fmt == "docx":
        import docx

        document = docx.Document()
        document.add_heading(report_title, level=0)
        document.add_paragraph(preset["subtitle"])
        if metrics:
            for k, v in metrics.items():
                val = redact_value(v) if redact else v
                document.add_paragraph(f"{k}: {val}")
        if summary:
            document.add_heading("核心结论", level=1)
            document.add_paragraph(str(redact_value(summary) if redact else summary))
        for sec in sections:
            document.add_heading(str(sec.get("title") or "明细"), level=1)
            if sec.get("content"):
                content = str(redact_value(sec["content"]) if redact else sec["content"])
                document.add_paragraph(content)
            rows = list(sec.get("rows") or [])
            if rows:
                safe_rows = [redact_value(dict(r)) if redact else dict(r) for r in rows]
                cols = [str(c) for c in (sec.get("columns") or safe_rows[0].keys())]
                tbl = document.add_table(rows=1 + len(safe_rows), cols=len(cols))
                for c_idx, col in enumerate(cols):
                    tbl.cell(0, c_idx).text = col
                for r_idx, row in enumerate(safe_rows, start=1):
                    for c_idx, col in enumerate(cols):
                        tbl.cell(r_idx, c_idx).text = str(row.get(col, ""))
        document.save(str(out_path))
    else:
        lines = [f"# {report_title}", "", f"> {preset['subtitle']}", ""]
        if metrics:
            lines.append("## 关键指标")
            for k, v in metrics.items():
                val = redact_value(v) if redact else v
                lines.append(f"- **{k}**：{val}")
            lines.append("")
        if summary:
            lines.append("## 核心结论")
            lines.append(str(redact_value(summary) if redact else summary))
            lines.append("")
        for sec in sections:
            lines.append(f"## {sec.get('title') or '明细'}")
            if sec.get("content"):
                lines.append(str(redact_value(sec["content"]) if redact else sec["content"]))
            lines.append("")
        out_path.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")

    return ExportResult(
        export_id=exp_id,
        format=normalized_fmt,
        title=report_title,
        file_path=out_path,
        size_bytes=out_path.stat().st_size,
        row_count=row_count,
        redacted=redact,
    )


def export_session_transcript(
    exports_dir: Path,
    *,
    title: str,
    messages: Sequence[Mapping[str, Any]],
    fmt: str = "md",
) -> ExportResult:
    """将整个会话导出为 Markdown 或 PDF。"""
    sections = [
        {
            "title": "我" if str(m.get("role")) == "user" else "AI 助手",
            "content": str(m.get("content") or ""),
        }
        for m in messages
        if str(m.get("role")) in {"user", "assistant"} and str(m.get("content") or "").strip()
    ]
    return export_report(
        exports_dir,
        fmt=fmt,
        template_name="trade_review",
        title=title or "会话导出",
        sections=sections,
        redact=True,
    )


__all__ = [
    "BUILTIN_REPORT_TEMPLATES",
    "export_report",
    "export_session_transcript",
    "render_report_html",
]
