"""轻量 SVG 图表渲染器（无 matplotlib 依赖，可直接嵌入 HTML / PDF 报告）。"""

from __future__ import annotations

from collections.abc import Sequence
from html import escape


def render_svg_bar_chart(
    labels: Sequence[str],
    values: Sequence[float],
    *,
    title: str = "",
    width: int = 640,
    height: int = 240,
    positive_color: str = "#dc2626",
    negative_color: str = "#16a34a",
) -> str:
    """渲染红涨绿跌配色的轻量 SVG 柱状图。"""
    n = min(len(labels), len(values))
    if n == 0:
        return f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="80"><text x="16" y="42" fill="#64748b" font-size="13">暂无图表数据</text></svg>'

    pad_l, pad_r, pad_t, pad_b = 48, 20, 34, 42
    plot_w = max(80, width - pad_l - pad_r)
    plot_h = max(60, height - pad_t - pad_b)
    max_abs = max((abs(float(v)) for v in values[:n]), default=1.0) or 1.0
    zero_y = pad_t + plot_h / 2.0
    bar_gap = 8.0
    bar_w = max(6.0, (plot_w - bar_gap * (n + 1)) / n)

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#ffffff" rx="6"/>',
    ]
    if title:
        parts.append(
            f'<text x="{pad_l}" y="22" font-size="14" font-weight="600" fill="#0f172a">{escape(title)}</text>'
        )
    parts.append(
        f'<line x1="{pad_l}" y1="{zero_y:.1f}" x2="{width - pad_r}" y2="{zero_y:.1f}" stroke="#cbd5e1" stroke-width="1"/>'
    )
    for i in range(n):
        val = float(values[i])
        h = (abs(val) / max_abs) * (plot_h / 2.0 - 4.0)
        x = pad_l + bar_gap + i * (bar_w + bar_gap)
        y = zero_y - h if val >= 0 else zero_y
        color = positive_color if val >= 0 else negative_color
        parts.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{max(h, 1.5):.1f}" fill="{color}" rx="2"/>'
        )
        lbl = escape(str(labels[i])[:10])
        parts.append(
            f'<text x="{x + bar_w / 2:.1f}" y="{height - 16}" font-size="11" fill="#475569" text-anchor="middle">{lbl}</text>'
        )
    parts.append("</svg>")
    return "\n".join(parts)


def render_svg_line_chart(
    labels: Sequence[str],
    values: Sequence[float],
    *,
    title: str = "",
    width: int = 640,
    height: int = 220,
    stroke_color: str = "#2563eb",
) -> str:
    """渲染轻量 SVG 折线图。"""
    n = min(len(labels), len(values))
    if n == 0:
        return f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="80"><text x="16" y="42" fill="#64748b" font-size="13">暂无图表数据</text></svg>'

    pad_l, pad_r, pad_t, pad_b = 48, 20, 34, 38
    plot_w = max(80, width - pad_l - pad_r)
    plot_h = max(60, height - pad_t - pad_b)
    v_min = min(float(v) for v in values[:n])
    v_max = max(float(v) for v in values[:n])
    span = (v_max - v_min) or 1.0

    pts: list[str] = []
    for i in range(n):
        x = pad_l + (plot_w * i / max(1, n - 1))
        y = pad_t + plot_h - ((float(values[i]) - v_min) / span) * plot_h
        pts.append(f"{x:.1f},{y:.1f}")

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#ffffff" rx="6"/>',
    ]
    if title:
        parts.append(
            f'<text x="{pad_l}" y="22" font-size="14" font-weight="600" fill="#0f172a">{escape(title)}</text>'
        )
    parts.append(
        f'<polyline fill="none" stroke="{stroke_color}" stroke-width="2" points="{" ".join(pts)}"/>'
    )
    parts.append(
        f'<text x="{pad_l}" y="{height - 12}" font-size="11" fill="#475569">{escape(str(labels[0])[:12])}</text>'
    )
    parts.append(
        f'<text x="{width - pad_r}" y="{height - 12}" font-size="11" fill="#475569" text-anchor="end">{escape(str(labels[n - 1])[:12])}</text>'
    )
    parts.append("</svg>")
    return "\n".join(parts)


__all__ = ["render_svg_bar_chart", "render_svg_line_chart"]
