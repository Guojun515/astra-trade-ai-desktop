"""HTML / PDF / DOCX 报告导出流水线（含 4 套内置 Jinja2 模板与 Windows 中文字体注册）。"""

from __future__ import annotations

import contextlib
import html as _html
import io
import re
from collections.abc import Mapping, Sequence
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from jinja2 import Environment, select_autoescape

from astra_trade.backend.modules.agent.chat.common.exports.redact import redact_text, redact_value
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


_DROPPED_HTML_TAGS = frozenset({"script", "iframe", "object", "embed", "applet", "base"})
_VOID_HTML_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)


class _HTMLSanitizer(HTMLParser):
    """重建 HTML 并移除脚本、事件处理器与危险 URL，同时按需脱敏文本。"""

    def __init__(self, *, redact: bool) -> None:
        super().__init__(convert_charrefs=True)
        self._redact = redact
        self._drop_depth = 0
        self._raw_tag_depth = 0
        self._parts: list[str] = []

    def _clean_text(self, value: str) -> str:
        return redact_text(value) if self._redact else value

    def _format_attrs(self, attrs: list[tuple[str, str | None]]) -> str:
        kept: list[str] = []
        for raw_name, raw_value in attrs:
            original_name = str(raw_name or "").strip()
            name = original_name.lower()
            if not name or name.startswith("on") or name in {"srcdoc", "formaction"}:
                continue
            value = "" if raw_value is None else str(raw_value)
            if name in {"href", "src", "xlink:href", "action"} and value.strip().lower().startswith(
                ("javascript:", "vbscript:", "data:text/html")
            ):
                continue
            escaped = _html.escape(self._clean_text(value), quote=True)
            kept.append(f' {original_name}="{escaped}"')
        return "".join(kept)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lowered = tag.lower()
        if lowered in _DROPPED_HTML_TAGS:
            self._drop_depth += 1
            return
        if self._drop_depth:
            return
        if lowered == "style":
            self._raw_tag_depth += 1
        attr_text = self._format_attrs(attrs)
        if lowered in _VOID_HTML_TAGS:
            self._parts.append(f"<{lowered}{attr_text}/>")
        else:
            self._parts.append(f"<{lowered}{attr_text}>")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lowered = tag.lower()
        if lowered in _DROPPED_HTML_TAGS or self._drop_depth:
            return
        self._parts.append(f"<{lowered}{self._format_attrs(attrs)}/>")

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        if lowered in _DROPPED_HTML_TAGS:
            if self._drop_depth:
                self._drop_depth -= 1
            return
        if self._drop_depth:
            return
        if lowered == "style" and self._raw_tag_depth:
            self._raw_tag_depth -= 1
        if lowered not in _VOID_HTML_TAGS:
            self._parts.append(f"</{lowered}>")

    def handle_data(self, data: str) -> None:
        if self._drop_depth:
            return
        if self._raw_tag_depth:
            self._parts.append(self._clean_text(data))
        else:
            self._parts.append(_html.escape(self._clean_text(data), quote=False))

    def handle_decl(self, decl: str) -> None:
        if not self._drop_depth and decl:
            self._parts.append(f"<!{decl}>")

    def handle_comment(self, data: str) -> None:
        """忽略注释节点，避免注释夹带脚本或破坏 HTML 结构。"""

    def html(self) -> str:
        """返回清理后的 HTML 片段。"""
        return "".join(self._parts)


def _sanitize_html(raw_html: str, *, redact: bool) -> str:
    """清洗 AI 自定义 HTML，保留布局与样式但禁用脚本执行。"""
    parser = _HTMLSanitizer(redact=redact)
    try:
        parser.feed(raw_html)
        parser.close()
    except Exception:
        safe = _html.escape(raw_html, quote=False)
        return f"<pre>{redact_text(safe) if redact else safe}</pre>"
    return parser.html()


def _custom_base_css() -> str:
    """AI 自定义报告的基础保底样式：仅保证中文、打印与表格可读，不限制后续自定义覆盖。"""
    font_family = f"'{_ensure_cjk_font_registered()}', 'Microsoft YaHei', 'PingFang SC', sans-serif"
    return (
        f"body{{font-family:{font_family};color:#0f172a;font-size:10.5pt;line-height:1.65;}}"
        "h1{font-size:19pt;margin:0 0 8pt;}h2{font-size:13.5pt;margin:16pt 0 7pt;}"
        "h3{font-size:11.5pt;margin:12pt 0 5pt;}"
        "p{margin:0 0 7pt;}a{color:#2563eb;}"
        "table{border-collapse:collapse;width:100%;margin:8pt 0;}"
        "th,td{border:1px solid #cbd5e1;padding:5pt 7pt;text-align:left;font-size:9.5pt;}"
        "th{background:#f1f5f9;}blockquote{border-left:3px solid #2563eb;margin:8pt 0;"
        "padding:6pt 12pt;color:#475569;background:#f8fafc;}"
        "pre{background:#f8fafc;border:1px solid #e2e8f0;padding:9pt;white-space:pre-wrap;}"
        "code{font-family:Consolas,'JetBrains Mono',monospace;font-size:9.5pt;}"
        "img{max-width:100%;}@page{size:A4;margin:1.5cm;}"
    )


def _inject_after_tag_open(doc: str, tag_pattern: str, snippet: str) -> str:
    """在指定起始标签后插入片段一次。"""
    return re.sub(
        rf"({tag_pattern})",
        lambda match: match.group(1) + snippet,
        doc,
        count=1,
        flags=re.I,
    )


def _custom_html_document(raw_html: str, *, title: str, redact: bool) -> str:
    """把 AI 提供的完整 HTML 或片段包装成可离线打开/转 PDF 的完整文档。"""
    sanitized = _sanitize_html(raw_html, redact=redact)
    css = _custom_base_css()
    lower = sanitized.lower()
    if "<html" in lower:
        doc = sanitized.strip()
        if not doc.lower().startswith("<!doctype"):
            doc = "<!DOCTYPE html>\n" + doc
        head_snippet = ""
        if "charset" not in doc.lower():
            head_snippet += '<meta charset="utf-8"/>'
        # 基础保底样式放在前面，AI 自带的 <style> 在后面可自然覆盖。
        head_snippet += f"<style>{css}</style>"
        if "<head" in doc.lower():
            doc = _inject_after_tag_open(doc, r"<head\b[^>]*>", head_snippet)
        else:
            head_html = f"<head>{head_snippet}</head>"
            doc = _inject_after_tag_open(doc, r"<html\b[^>]*>", head_html)
        return doc
    safe_title = _html.escape(title or "AI 报告")
    return (
        '<!DOCTYPE html><html lang="zh-CN"><head>'
        f'<meta charset="utf-8"/><title>{safe_title}</title>'
        f"<style>{css}</style></head><body>{sanitized}</body></html>"
    )


def _markdown_to_html_fragment(markdown_text: str, *, redact: bool) -> str:
    """将 AI 自定义 Markdown 转成安全 HTML 片段。"""
    from markdown_it import MarkdownIt

    text = redact_text(markdown_text) if redact else markdown_text
    md = MarkdownIt("commonmark", {"html": False, "breaks": True})
    md.enable(["table", "strikethrough"])
    return str(md.render(text))


def _add_md_inline_runs(paragraph: Any, children: list[Any] | None) -> None:
    """把 markdown-it 行内 token 转成 python-docx runs（保留加粗/斜体/行内代码）。"""
    bold = False
    italic = False
    for tok in children or []:
        ttype = tok.type
        if ttype == "text":
            run = paragraph.add_run(tok.content)
            run.bold = bold
            run.italic = italic
        elif ttype == "code_inline":
            run = paragraph.add_run(tok.content)
            run.font.name = "Consolas"
            run.bold = bold
            run.italic = italic
        elif ttype == "strong_open":
            bold = True
        elif ttype == "strong_close":
            bold = False
        elif ttype == "em_open":
            italic = True
        elif ttype == "em_close":
            italic = False
        elif ttype in {"softbreak", "hardbreak"}:
            paragraph.add_run().add_break()
        elif ttype == "image":
            paragraph.add_run(tok.content or "[图片]")
        elif ttype == "html_inline":
            paragraph.add_run(tok.content)


def _md_inline_plain(children: list[Any] | None) -> str:
    """提取行内 token 的纯文本，用于表格单元格。"""
    parts: list[str] = []
    for tok in children or []:
        if tok.type in {"text", "code_inline"}:
            parts.append(str(tok.content))
        elif tok.type == "image":
            parts.append(str(tok.content or "[图片]"))
        elif tok.type in {"softbreak", "hardbreak"}:
            parts.append("\n")
    return "".join(parts)


def _write_markdown_docx(path: Path, markdown_text: str, *, redact: bool) -> None:
    """将 AI 自定义 Markdown 转成 DOCX（标题、段落、列表、代码块、引用与表格）。"""
    import docx
    from docx.shared import Pt
    from markdown_it import MarkdownIt

    text = redact_text(markdown_text) if redact else markdown_text
    md = MarkdownIt("commonmark", {"html": False, "breaks": True})
    md.enable(["table", "strikethrough"])
    tokens = md.parse(text)
    document = docx.Document()
    list_stack: list[str] = []
    quote_depth = 0
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        ttype = tok.type
        if ttype == "heading_open":
            level = int(tok.tag[1]) if len(tok.tag) > 1 and tok.tag[1].isdigit() else 1
            paragraph = document.add_heading("", level=min(level, 9))
            if i + 1 < len(tokens) and tokens[i + 1].type == "inline":
                _add_md_inline_runs(paragraph, tokens[i + 1].children)
            i += 3
            continue
        if ttype == "paragraph_open":
            style = None
            if list_stack:
                style = "List Bullet" if list_stack[-1] == "bullet" else "List Number"
            paragraph = document.add_paragraph(style=style)
            if quote_depth:
                paragraph.paragraph_format.left_indent = Pt(16)
            if i + 1 < len(tokens) and tokens[i + 1].type == "inline":
                _add_md_inline_runs(paragraph, tokens[i + 1].children)
            i += 3
            continue
        if ttype == "bullet_list_open":
            list_stack.append("bullet")
        elif ttype == "ordered_list_open":
            list_stack.append("ordered")
        elif ttype in {"bullet_list_close", "ordered_list_close"}:
            if list_stack:
                list_stack.pop()
        elif ttype in {"fence", "code_block"}:
            paragraph = document.add_paragraph()
            for line_index, line in enumerate(tok.content.rstrip("\n").split("\n")):
                run = paragraph.add_run(line)
                run.font.name = "Consolas"
                if line_index:
                    run.add_break()
        elif ttype == "blockquote_open":
            quote_depth += 1
        elif ttype == "blockquote_close":
            quote_depth = max(0, quote_depth - 1)
        elif ttype == "hr":
            document.add_paragraph("—" * 24)
        elif ttype == "table_open":
            i += 1
            rows: list[list[str]] = []
            current_row: list[str] = []
            while i < len(tokens) and tokens[i].type != "table_close":
                tt = tokens[i].type
                if tt == "tr_open":
                    current_row = []
                elif tt == "tr_close":
                    rows.append(current_row)
                elif tt == "inline":
                    current_row.append(_md_inline_plain(tokens[i].children))
                i += 1
            if rows:
                ncols = max(len(row) for row in rows)
                table = document.add_table(rows=len(rows), cols=ncols)
                with contextlib.suppress(Exception):
                    table.style = "Table Grid"
                for r_idx, row in enumerate(rows):
                    for c_idx in range(ncols):
                        table.cell(r_idx, c_idx).text = row[c_idx] if c_idx < len(row) else ""
            i += 1  # skip table_close
            continue
        i += 1
    document.save(str(path))


def _strip_svg_blocks(html_text: str) -> str:
    """移除内联 SVG，供 PDF 渲染回退（xhtml2pdf 对复杂 SVG 支持不稳定）。"""
    stripped = re.sub(r"<svg\b[^>]*>.*?</svg>", "", html_text, flags=re.I | re.S)
    return re.sub(r"<svg\b[^>]*/>", "", stripped, flags=re.I | re.S)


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
    html: str = "",
    markdown: str = "",
    redact: bool = True,
    export_id: str | None = None,
) -> ExportResult:
    """导出 HTML / PDF / DOCX / Markdown 报告文件。

    ``html`` 为 AI 自由生成的完整 HTML 或 HTML 片段（仅 html / pdf 格式生效）；
    ``markdown`` 为 AI 自由生成的 Markdown 正文（md 直接写盘，html / pdf 自动渲染，
    docx 自动转换），提供后忽略 summary/metrics/sections 等固定结构字段。
    """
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

    custom_html = html.strip()
    custom_markdown = markdown.strip()
    if custom_html or custom_markdown:
        if normalized_fmt == "md":
            if not custom_markdown:
                raise ValueError("Markdown 导出请通过 markdown 参数提供正文")
            content = redact_text(custom_markdown) if redact else custom_markdown
            out_path.write_text(content.rstrip() + "\n", encoding="utf-8")
        elif normalized_fmt == "docx":
            if not custom_markdown:
                raise ValueError("DOCX 自由版式请通过 markdown 参数提供正文（html 仅支持 html/pdf）")
            _write_markdown_docx(out_path, custom_markdown, redact=redact)
        else:
            if custom_html:
                document_html = _custom_html_document(
                    custom_html, title=report_title, redact=redact
                )
            else:
                fragment = _markdown_to_html_fragment(custom_markdown, redact=redact)
                document_html = _custom_html_document(
                    fragment, title=report_title, redact=redact
                )
            if normalized_fmt == "html":
                out_path.write_text(document_html, encoding="utf-8")
            else:
                from xhtml2pdf import pisa

                buf = io.BytesIO()
                status = pisa.CreatePDF(
                    io.BytesIO(document_html.encode("utf-8")), dest=buf, encoding="utf-8"
                )
                if status.err:
                    retry_html = _strip_svg_blocks(document_html)
                    buf = io.BytesIO()
                    status = pisa.CreatePDF(
                        io.BytesIO(retry_html.encode("utf-8")), dest=buf, encoding="utf-8"
                    )
                if status.err:
                    raise RuntimeError(f"PDF 渲染失败（错误数={status.err}）")
                out_path.write_bytes(buf.getvalue())
        return ExportResult(
            export_id=exp_id,
            format=normalized_fmt,
            title=report_title,
            file_path=out_path,
            size_bytes=out_path.stat().st_size,
            row_count=row_count,
            redacted=redact,
        )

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
