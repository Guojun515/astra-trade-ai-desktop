"""将 Markdown 渲染为适配 Qt RichText（QLabel / QTextDocument）的现代化排版 HTML。"""

from __future__ import annotations

import html
from typing import Any

from astra_trade.desktop.styles.tokens import DARK_TOKENS, LIGHT_TOKENS, ThemeTokens

try:
    from markdown_it import MarkdownIt
    from markdown_it.token import Token

    _HAS_MD = True
except ImportError:  # pragma: no cover - 仅在未安装可选依赖时降级
    MarkdownIt = None  # type: ignore[assignment,misc]
    Token = Any  # type: ignore[assignment,misc]
    _HAS_MD = False


_CODE_FONT = "'JetBrains Mono', 'Cascadia Mono', 'Consolas', monospace"
_BODY_FONT = "'Microsoft YaHei UI', 'PingFang SC', 'Segoe UI', sans-serif"

_HEADING_STYLE: dict[str, tuple[int, int, int, bool]] = {
    # tag: (font_size_px, margin_top_px, margin_bottom_px, with_divider)
    # 仿 ChatGPT 的轻盈标题层级：字号克制、段前留白适中，不再给每个标题加分割线。
    "h1": (18, 14, 8, False),
    "h2": (16, 14, 6, False),
    "h3": (15, 11, 5, False),
    "h4": (14, 10, 4, False),
    "h5": (13, 8, 3, False),
    "h6": (13, 8, 3, False),
}


def _create_md() -> Any:
    """构建禁用原始 HTML 的 GFM 子集解析器。"""
    md = MarkdownIt("commonmark", {"html": False, "breaks": True})
    md.enable(["table", "strikethrough"])
    return md


_MD_INSTANCE: Any = _create_md() if _HAS_MD else None


def _palette_for(tokens: ThemeTokens) -> dict[str, str]:
    """根据当前主题令牌推导 Markdown 排版专用色板。"""
    is_dark = tokens.name == "dark"
    if is_dark:
        return {
            "text": tokens.text,
            "heading": "#F8FAFC",
            "muted": tokens.muted,
            "accent": tokens.accent_hover,
            "border": tokens.border,
            "border_strong": tokens.border_strong,
            "code_bg": "#1E293B",
            "code_fg": "#93C5FD",
            "pre_bg": "#0D1117",
            "pre_hdr_bg": "#161B22",
            "pre_fg": "#E6EDF3",
            "quote_bg": "#152033",
            "table_hdr_bg": "#161F2D",
            "table_zebra": "#121A26",
            "table_bg": tokens.surface,
        }
    return {
        "text": "#1E293B",
        "heading": "#0F172A",
        "muted": "#64748B",
        "accent": tokens.accent,
        "border": "#E2E8F0",
        "border_strong": "#CBD5E1",
        "code_bg": "#EFF3F8",
        "code_fg": "#1D4ED8",
        "pre_bg": "#F8FAFC",
        "pre_hdr_bg": "#EEF2F7",
        "pre_fg": "#0F172A",
        "quote_bg": "#F4F7FC",
        "table_hdr_bg": "#F1F5F9",
        "table_zebra": "#F8FAFC",
        "table_bg": "#FFFFFF",
    }


def resolve_tokens(*, dark: bool = False) -> ThemeTokens:
    """按深浅标志返回对应的语义令牌集合。"""
    return DARK_TOKENS if dark else LIGHT_TOKENS


def _render_inline(children: list[Token] | None, pal: dict[str, str]) -> str:
    """渲染行内 Token 序列（加粗、斜体、删除线、行内代码、链接、换行）。"""
    if not children:
        return ""
    out: list[str] = []
    for tok in children:
        ttype = tok.type
        if ttype == "text":
            out.append(html.escape(tok.content))
        elif ttype == "code_inline":
            escaped = html.escape(tok.content)
            out.append(
                f'<span style="background-color:{pal["code_bg"]};'
                f"color:{pal['code_fg']};"
                f"font-family:{_CODE_FONT};"
                f'font-size:12.5px;">&nbsp;{escaped}&nbsp;</span>'
            )
        elif ttype == "strong_open":
            # 加粗保持与正文同色，仅略增字重，避免整段报告式文本变成“满屏黑体”。
            out.append(f'<b style="color:{pal["text"]};font-weight:600;">')
        elif ttype == "strong_close":
            out.append("</b>")
        elif ttype == "em_open":
            out.append("<i>")
        elif ttype == "em_close":
            out.append("</i>")
        elif ttype == "s_open":
            out.append(f'<s style="color:{pal["muted"]};">')
        elif ttype == "s_close":
            out.append("</s>")
        elif ttype == "link_open":
            href = html.escape(str(tok.attrGet("href") or ""), quote=True)
            if not href.lower().startswith(("http://", "https://", "mailto:")):
                href = "#"
            out.append(f'<a href="{href}" style="color:{pal["accent"]};text-decoration:none;">')
        elif ttype == "link_close":
            out.append("</a>")
        elif ttype in {"softbreak", "hardbreak"}:
            out.append("<br/>")
        elif ttype == "image":
            alt = html.escape(tok.content or "图片")
            out.append(f'<span style="color:{pal["muted"]};">[{alt}]</span>')
        else:
            out.append(html.escape(tok.content))
    return "".join(out)


def _render_code_block(code: str, lang: str, pal: dict[str, str]) -> str:
    """用单格表格渲染带细边框与可选语言栏的代码块（兼容 Qt RichText）。"""
    cleaned = code.rstrip("\n")
    escaped = html.escape(cleaned).replace(" ", "&nbsp;").replace("\n", "<br/>")
    header = ""
    if lang:
        header = (
            f'<tr><td style="background-color:{pal["pre_hdr_bg"]};'
            f"border-bottom:1px solid {pal['border']};"
            f"color:{pal['muted']};font-family:{_CODE_FONT};font-size:11px;"
            f'padding:5px 12px;">{html.escape(lang)}</td></tr>'
        )
    return (
        f'<table width="100%" cellspacing="0" cellpadding="0" '
        f'style="margin-top:8px;margin-bottom:10px;'
        f'border:1px solid {pal["border"]};border-collapse:collapse;">'
        f"{header}"
        f'<tr><td style="background-color:{pal["pre_bg"]};'
        f"color:{pal['pre_fg']};font-family:{_CODE_FONT};font-size:12.5px;"
        f'line-height:150%;padding:10px 14px;">{escaped}</td></tr>'
        f"</table>"
    )


def _render_table(tokens: list[Token], start: int, pal: dict[str, str]) -> tuple[str, int]:
    """解析并渲染 GFM 表格为带表头底色、斑马纹与舒适内边距的 Qt 表格。"""
    i = start + 1
    in_head = False
    row_index = 0
    rows_html: list[str] = []
    current_cells: list[str] = []
    cell_tag = "td"
    cell_align = "left"

    while i < len(tokens):
        tok = tokens[i]
        if tok.type == "table_close":
            i += 1
            break
        if tok.type == "thead_open":
            in_head = True
        elif tok.type == "thead_close":
            in_head = False
        elif tok.type == "tbody_open":
            row_index = 0
        elif tok.type == "tr_open":
            current_cells = []
        elif tok.type == "tr_close":
            rows_html.append("<tr>" + "".join(current_cells) + "</tr>")
            if not in_head:
                row_index += 1
        elif tok.type in {"th_open", "td_open"}:
            cell_tag = "th" if tok.type == "th_open" else "td"
            style_attr = str(tok.attrGet("style") or "")
            if "right" in style_attr:
                cell_align = "right"
            elif "center" in style_attr:
                cell_align = "center"
            else:
                cell_align = "left"
        elif tok.type == "inline":
            inner = _render_inline(tok.children, pal)
            if cell_tag == "th":
                bg = pal["table_hdr_bg"]
                fg = pal["heading"]
                weight = "600"
            else:
                bg = pal["table_zebra"] if row_index % 2 == 1 else pal["table_bg"]
                fg = pal["text"]
                weight = "400"
            current_cells.append(
                f'<{cell_tag} align="{cell_align}" '
                f'style="background-color:{bg};color:{fg};font-weight:{weight};'
                f"border:1px solid {pal['border']};"
                f'padding:7px 10px;font-size:13px;line-height:150%;">'
                f"{inner}</{cell_tag}>"
            )
        i += 1

    table_html = (
        '<table cellspacing="0" cellpadding="0" width="100%" '
        'style="border-collapse:collapse;margin-top:8px;margin-bottom:10px;">'
        + "".join(rows_html)
        + "</table>"
    )
    return table_html, i


def _render_blockquote(tokens: list[Token], start: int, pal: dict[str, str]) -> tuple[str, int]:
    """收集引用块内部 Token 并包裹在左侧蓝条浅底卡片中。"""
    depth = 1
    i = start + 1
    inner_tokens: list[Token] = []
    while i < len(tokens) and depth > 0:
        tok = tokens[i]
        if tok.type == "blockquote_open":
            depth += 1
        elif tok.type == "blockquote_close":
            depth -= 1
            if depth == 0:
                i += 1
                break
        inner_tokens.append(tok)
        i += 1
    inner_html = _render_blocks(inner_tokens, pal, compact=True)
    block_html = (
        f'<table width="100%" cellspacing="0" cellpadding="0" '
        f'style="margin-top:8px;margin-bottom:10px;border-collapse:collapse;">'
        f'<tr><td width="3" style="background-color:{pal["accent"]};"></td>'
        f'<td style="background-color:{pal["quote_bg"]};'
        f"color:{pal['muted']};padding:9px 13px;font-size:13.5px;"
        f'line-height:160%;">{inner_html}</td></tr>'
        f"</table>"
    )
    return block_html, i


def _render_divider(pal: dict[str, str], *, mt: int = 0, mb: int = 8) -> str:
    """渲染单像素细分割线（兼容 Qt RichText，不引入多余行高）。"""
    return (
        f'<table width="100%" cellspacing="0" cellpadding="0" '
        f'style="margin-top:{mt}px;margin-bottom:{mb}px;border-collapse:collapse;">'
        f'<tr><td height="1" style="background-color:{pal["border"]};"></td></tr></table>'
    )


def _render_blocks(tokens: list[Token], pal: dict[str, str], *, compact: bool = False) -> str:
    """递归将块级 Token 列表渲染为舒适排版的 Qt RichText HTML。"""
    parts: list[str] = []
    i = 0
    list_depth = 0
    list_item_depth = 0
    while i < len(tokens):
        tok = tokens[i]
        ttype = tok.type

        if ttype == "heading_open":
            tag = tok.tag
            size_px, mt, mb, divider = _HEADING_STYLE.get(tag, (13, 10, 4, False))
            inline_html = ""
            if i + 1 < len(tokens) and tokens[i + 1].type == "inline":
                inline_html = _render_inline(tokens[i + 1].children, pal)
                i += 2  # skip inline + heading_close
            else:
                i += 1
            actual_mb = 5 if divider else mb
            parts.append(
                f'<p style="margin-top:{mt}px;margin-bottom:{actual_mb}px;'
                f"font-size:{size_px}px;font-weight:600;"
                f'color:{pal["heading"]};line-height:145%;">{inline_html}</p>'
            )
            if divider:
                parts.append(_render_divider(pal, mt=0, mb=6))
        elif ttype == "paragraph_open":
            inline_html = ""
            if i + 1 < len(tokens) and tokens[i + 1].type == "inline":
                inline_html = _render_inline(tokens[i + 1].children, pal)
                i += 2  # skip inline + paragraph_close
            else:
                i += 1
            if list_item_depth > 0 or compact:
                parts.append(inline_html)
            else:
                parts.append(
                    f'<p style="margin-top:0px;margin-bottom:8px;'
                    f'line-height:158%;color:{pal["text"]};">{inline_html}</p>'
                )
        elif ttype in {"bullet_list_open", "ordered_list_open"}:
            list_tag = "ul" if ttype == "bullet_list_open" else "ol"
            mt = 3
            mb = 3 if list_depth > 0 else 8
            parts.append(
                f'<{list_tag} style="margin-top:{mt}px;margin-bottom:{mb}px;'
                f'margin-left:0px;-qt-list-indent:1;">'
            )
            list_depth += 1
        elif ttype in {"bullet_list_close", "ordered_list_close"}:
            list_tag = "ul" if ttype == "bullet_list_close" else "ol"
            list_depth = max(0, list_depth - 1)
            parts.append(f"</{list_tag}>")
        elif ttype == "list_item_open":
            list_item_depth += 1
            parts.append(
                f'<li style="margin-top:2px;margin-bottom:3px;'
                f'line-height:158%;color:{pal["text"]};">'
            )
        elif ttype == "list_item_close":
            list_item_depth = max(0, list_item_depth - 1)
            parts.append("</li>")
        elif ttype == "fence":
            lang = (tok.info or "").strip().split(" ", 1)[0]
            parts.append(_render_code_block(tok.content, lang, pal))
        elif ttype == "code_block":
            parts.append(_render_code_block(tok.content, "", pal))
        elif ttype == "table_open":
            tbl_html, i = _render_table(tokens, i, pal)
            parts.append(tbl_html)
            continue
        elif ttype == "blockquote_open":
            bq_html, i = _render_blockquote(tokens, i, pal)
            parts.append(bq_html)
            continue
        elif ttype == "hr":
            parts.append(_render_divider(pal, mt=10, mb=10))
        i += 1
    return "".join(parts)


def render_markdown_html(text: str, tokens: ThemeTokens | None = None) -> str:
    """把 Markdown 文本转换为适合 ``QLabel`` RichText 显示的排版 HTML。"""
    if not text:
        return ""
    pal = _palette_for(tokens or LIGHT_TOKENS)
    if _MD_INSTANCE is None:
        safe = html.escape(text).replace("\n", "<br/>")
        return (
            f'<div style="font-family:{_BODY_FONT};font-size:14px;'
            f'line-height:160%;color:{pal["text"]};">{safe}</div>'
        )
    md_tokens: list[Token] = _MD_INSTANCE.parse(text)
    body = _render_blocks(md_tokens, pal)
    return (
        f'<div style="font-family:{_BODY_FONT};font-size:14px;'
        f'line-height:160%;color:{pal["text"]};">{body}</div>'
    )


__all__ = ["render_markdown_html", "resolve_tokens"]
