"""轻量 Toast 提示。"""

from __future__ import annotations

from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtWidgets import QLabel, QWidget

from astra_trade.apps.desktop.theme.tokens import ThemeTokens

# 气泡宽度区间：太窄会把错误详情逐字换行，太长会横跨整个窗口。
_MIN_WIDTH = 220
_MAX_WIDTH = 520
# 样式表左右 padding（14px）与边框，再加一点余量：
# 文字刚好占满内容宽度时 Qt 仍会折行，留白后单行提示不会被挤成两行。
_H_PADDING = 44
# 上下 padding（各 10px）加边框，仅在 heightForWidth 不可用时作为兜底。
_V_PADDING = 24
# 提示文本上限：异常里偶尔会带一大段 JSON，气泡里读不完，超出就截断。
_MAX_TEXT = 240


def _clip(message: str) -> str:
    """压掉换行与冗余空白，并把超长文本截断。"""
    flat = " ".join(message.split())
    return flat if len(flat) <= _MAX_TEXT else f"{flat[: _MAX_TEXT - 1]}…"


def show_toast(
    parent: QWidget,
    message: str,
    tokens: ThemeTokens,
    *,
    level: str = "info",
    duration_ms: int = 3000,
) -> None:
    """在父窗口上方中间显示 Toast。

    所有操作反馈统一浮在内容区上方居中：视线通常落在页面顶部与表格上方，
    比右下角更容易被注意到，也不会被底部的保存/操作按钮遮住。

    Args:
        parent: 父窗口（页面或内容容器），位置按它的尺寸计算。
        message: 文本。
        tokens: 当前主题颜色。
        level: info / success / error。
        duration_ms: 展示时长。
    """
    colors = {
        "info": tokens.accent,
        "success": tokens.down,
        "error": tokens.danger,
    }
    message = _clip(message)
    label = QLabel(message, parent)
    label.setWordWrap(True)
    label.setStyleSheet(
        f"background-color: {tokens.elevated}; color: {tokens.text};"
        f"border: 1px solid {tokens.border_strong};"
        f"border-left: 3px solid {colors.get(level, tokens.accent)};"
        f"border-radius: 10px; padding: 10px 14px;"
    )
    # 宽度限定在 [220, 520]：短提示不会变成窄条，长提示在这个宽度内换行。
    # 全局 QSS 的字号与字体会在 polish 后才生效，必须先应用样式再度量，
    # 否则会按默认字体算出单行，实际渲染成两行而把下半行裁掉。
    label.ensurePolished()
    metrics = label.fontMetrics()
    max_width = max(_MIN_WIDTH, min(_MAX_WIDTH, parent.width() - 64))
    text_width = metrics.horizontalAdvance(message) + _H_PADDING
    width = max(_MIN_WIDTH, min(max_width, text_width))
    # 多行时左对齐：错误详情折行后居中读起来很跳，左对齐更接近日志。
    wrapped = text_width > width
    label.setFixedWidth(width)
    # heightForWidth 是 QLabel 实际排版用的高度，已包含 padding 与边框边界；
    # 用 boundingRect 自行加 padding 容易与实际折行结果不一致。
    height = label.heightForWidth(width)
    if height <= 0:
        height = (
            metrics.boundingRect(
                QRect(0, 0, max(1, width - _H_PADDING), 10_000),
                int(Qt.TextFlag.TextWrapAnywhere),
                message,
            ).height()
            + _V_PADDING
        )
    label.setFixedSize(width, height)
    # 上方居中：水平居中、贴近内容区顶部，不遮挡底部的操作按钮。
    label.move(max(10, (parent.width() - label.width()) // 2), 16)
    label.setAlignment(
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        if wrapped
        else Qt.AlignmentFlag.AlignCenter
    )
    label.show()
    label.raise_()
    QTimer.singleShot(duration_ms, label.deleteLater)


__all__ = ["show_toast"]
