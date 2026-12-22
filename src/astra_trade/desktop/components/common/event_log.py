"""底部实时动态流：时间 / 标签 / 交易对 / 消息滚动输出。

对齐 Java 版「实时行情与 AI 自动决策动态流」的写法：终端风格逐行追加，
只保留最近 ``_MAX_LINES`` 条自动清理，支持暂停滚动、清空与整体收起。
默认折叠为单行摘要，仅显示最新一条动态，展开后才占用完整日志高度。
头部提供「全部 / 行情 / AI / 系统」分段筛选，只影响展示，不丢日志。

之所以用 ``QTextEdit`` 而不是预分配行：动态流的行数是变长的，
逐行 HTML 着色比维护几十个 ``QLabel`` 更直观，也有现成的滚动条行为。
"""

from __future__ import annotations

from collections import deque
from datetime import datetime
from html import escape

from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter, QPaintEvent, QTextCursor
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from astra_trade.desktop.components.common.segmented_control import SegmentedControl
from astra_trade.desktop.components.common.status_badge import StatusBadge
from astra_trade.desktop.styles.tokens import ThemeTokens

# 与 Java 版 MAX_FEED_LOGS 对齐：超出后丢弃最旧的行。
_MAX_LINES = 100
# 收起时只留标题行与最新摘要；高度要容得下 34px 的分段页签，
# 否则 tab 文字会被上边缘裁掉一半。
_COLLAPSED_HEIGHT = 52
_EXPANDED_HEIGHT = 166
# 卡片上下内边距：收起态更紧凑，但必须给头部控件留足高度。
_MARGIN_TOP = 8
_MARGIN_BOTTOM = 8

_TAG_LABELS = {
    "TICKER": "行情",
    "KLINE": "K线",
    "DEPTH": "盘口",
    "TRADE": "成交",
    "SIGNAL": "信号",
    "FEED": "系统",
    "AI": "AI",
}
# 需要高亮的标签：行情推送用强调色，其余用次要色保持安静。
_ACCENT_TAGS = frozenset({"SIGNAL"})

# 动态流筛选页签及其标签归属。
_FILTERS = ("全部", "行情", "AI", "系统")
_TAG_FILTERS = {
    "TICKER": "行情",
    "KLINE": "行情",
    "DEPTH": "行情",
    "TRADE": "行情",
    "AI": "AI",
    "FEED": "系统",
    "SIGNAL": "系统",
}


class ElidedSummaryLabel(QLabel):
    """单行省略标签：绘制时按宽度省略，``text()`` 仍返回完整内容。"""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        """创建单行省略标签。"""
        super().__init__(text, parent)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def paintEvent(self, event: QPaintEvent) -> None:
        """只画一行，超出宽度用省略号，不换行也不撑高。"""
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        text = self.fontMetrics().elidedText(
            self.text(), Qt.TextElideMode.ElideRight, max(1, self.width())
        )
        painter.drawText(
            self.rect(),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            text,
        )


class EventLogPanel(QFrame):
    """行情与交易动态的滚动输出框。"""

    def __init__(
        self,
        tokens: ThemeTokens,
        parent: QWidget | None = None,
        *,
        fill_parent: bool = False,
    ) -> None:
        """创建动态流面板。"""
        super().__init__(parent)
        self.setObjectName("EventLog")
        self._tokens = tokens
        self._fill_parent = fill_parent
        self._auto_scroll = True
        self._collapsed = True
        self._latest_html = ""
        # 全量缓存最近 N 条，切页签时直接重建视图，不丢日志。
        self._entries: deque[tuple[str, str, str, str, int | None]] = deque(maxlen=_MAX_LINES)
        self._filter = _FILTERS[0]

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, _MARGIN_TOP, 14, _MARGIN_BOTTOM)
        outer.setSpacing(8)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        self.title = QLabel("实时动态流", self)
        self.title.setObjectName("SectionTitle")
        self.feed_badge = StatusBadge("未连接", "neutral", self, dot=True)
        self.filter_control = SegmentedControl(list(_FILTERS), self)
        self.filter_control.changed.connect(self._on_filter_changed)
        self.hint = QLabel(f"行情与 AI 日志，保留最近 {_MAX_LINES} 条", self)
        self.hint.setObjectName("Muted")
        header.addWidget(self.title)
        header.addWidget(self.feed_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(self.filter_control, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(self.hint)
        self.summary = ElidedSummaryLabel("等待行情推送…", self)
        self.summary.setObjectName("EventLogSummary")
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self._summary_text = "等待行情推送…"
        header.addWidget(self.summary, 1)

        self.pause_button = self._link("暂停滚动")
        self.pause_button.clicked.connect(self.toggle_pause)
        self.clear_button = self._link("清空")
        self.clear_button.clicked.connect(self.clear)
        self.fold_button = self._link("收起")
        self.fold_button.clicked.connect(self.toggle_collapsed)
        for button in (self.pause_button, self.clear_button, self.fold_button):
            header.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)
        outer.addLayout(header)

        self.view = QTextEdit(self)
        self.view.setObjectName("EventLogView")
        self.view.setReadOnly(True)
        self.view.setUndoRedoEnabled(False)
        self.view.setFrameShape(QFrame.Shape.NoFrame)
        self.view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.view.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.view.setPlaceholderText("等待行情推送…")
        outer.addWidget(self.view, 1)
        self.setFixedHeight(_COLLAPSED_HEIGHT)
        self._apply_collapsed_state()

    # ------------------------------------------------------------------
    def _link(self, text: str) -> QPushButton:
        """创建一个无边框的文字按钮。"""
        button = QPushButton(text, self)
        button.setObjectName("LinkButton")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        return button

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """主题切换后，后续新行使用新配色。"""
        self._tokens = tokens

    def push(
        self,
        tag: str,
        level: str,
        symbol: str,
        message: str,
        ts_ms: int | None = None,
    ) -> None:
        """追加一条动态；不匹配当前页签时只缓存不展示。

        Args:
            tag: 标签代码，见 ``_TAG_LABELS``。
            level: ``info`` / ``success`` / ``warning`` / ``danger``。
            symbol: 交易对或来源（``系统``）。
            message: 正文。
            ts_ms: 事件时间毫秒戳，缺省用当前时刻。
        """
        entry = (tag, level, symbol, message, ts_ms)
        self._entries.append(entry)
        if not self._matches(tag):
            return
        self._append(entry)

    def _append(self, entry: tuple[str, str, str, str, int | None]) -> None:
        """把一条动态写入滚动视图与单行摘要。"""
        tag, level, symbol, message, ts_ms = entry
        tokens = self._tokens
        stamp = datetime.fromtimestamp(ts_ms / 1000) if ts_ms else datetime.now()
        tag_color = tokens.accent if tag in _ACCENT_TAGS else tokens.muted
        text_color = {
            "success": tokens.down,
            "danger": tokens.danger,
            "warning": tokens.warning,
        }.get(level, tokens.text)
        html = (
            f'<span style="color:{tokens.muted};">{stamp.strftime("%H:%M:%S")}</span> '
            f'<span style="color:{tag_color}; font-weight:600;">'
            f"[{_TAG_LABELS.get(tag, tag)}]</span> "
            f'<span style="color:{tokens.text}; font-weight:600;">{escape(symbol)}</span> '
            f'<span style="color:{text_color};">{escape(message)}</span>'
        )
        self._latest_html = html
        self._set_summary(
            f"{stamp.strftime('%H:%M:%S')}  [{_TAG_LABELS.get(tag, tag)}] {symbol}  {message}"
        )
        self.view.setToolTip("AI 行只展示决策结果；完整入参与原始返回见「大模型管理 → 模型日志」。")
        if self.view.document().isEmpty():
            # 空文档自带的第一个空段落会多占一行，首条直接整篇写入。
            self.view.setHtml(html)
        else:
            self.view.append(html)
        self._trim()
        if self._auto_scroll:
            self.view.moveCursor(QTextCursor.MoveOperation.End)
            bar = self.view.verticalScrollBar()
            if bar is not None:
                bar.setValue(bar.maximum())

    def _set_summary(self, text: str) -> None:
        """单行摘要：折叠换行与多余空白，绘制时自动省略。"""
        self._summary_text = " ".join(str(text).split())
        self.summary.setText(self._summary_text)
        self.summary.setToolTip(self._summary_text)

    def _matches(self, tag: str) -> bool:
        """当前页签是否展示该标签。"""
        return self._filter == _FILTERS[0] or _TAG_FILTERS.get(tag, "系统") == self._filter

    def _on_filter_changed(self, value: str) -> None:
        """切换页签后按缓存重建视图。"""
        self._filter = value
        self._rerender()

    def _rerender(self) -> None:
        """用缓存重新渲染当前页签的动态，并同步摘要。"""
        self.view.clear()
        self._latest_html = ""
        visible = [entry for entry in self._entries if self._matches(entry[0])]
        for entry in visible:
            self._append(entry)
        if not visible:
            self._set_summary("暂无记录")

    def set_feed_state(self, text: str, tone: str) -> None:
        """更新行情通道状态徽章（实时流 / 兜底轮询 / 未连接）。"""
        self.feed_badge.set_status(text, tone)

    def toggle_pause(self) -> None:
        """暂停或恢复自动滚动；暂停后新行仍会追加。"""
        self._auto_scroll = not self._auto_scroll
        self.pause_button.setText("暂停滚动" if self._auto_scroll else "恢复滚动")

    def toggle_collapsed(self) -> None:
        """在单行摘要与完整日志之间切换，给主图让出纵向空间。"""
        self.set_collapsed(not self._collapsed)

    def set_collapsed(self, collapsed: bool) -> None:
        """显式设置折叠或展开状态。"""
        self._collapsed = bool(collapsed)
        self._apply_collapsed_state()

    def _apply_collapsed_state(self) -> None:
        """按折叠状态切换日志、操作按钮与面板高度。"""
        self.view.setVisible(not self._collapsed)
        self.hint.setVisible(not self._collapsed)
        self.pause_button.setVisible(not self._collapsed)
        self.clear_button.setVisible(not self._collapsed)
        self.fold_button.setText("展开" if self._collapsed else "收起")
        if self._collapsed:
            self.setFixedHeight(_COLLAPSED_HEIGHT)
        elif self._fill_parent:
            self.setMinimumHeight(90)
            self.setMaximumHeight(16_777_215)
        else:
            self.setFixedHeight(_EXPANDED_HEIGHT)

    def clear(self) -> None:
        """清空全部输出、缓存与最新摘要。"""
        self._entries.clear()
        self.view.clear()
        self._latest_html = ""
        self._set_summary("等待行情推送…")

    # ------------------------------------------------------------------
    def _trim(self) -> None:
        """把文档压到 ``_MAX_LINES`` 行以内，避免长期运行后无限膨胀。"""
        document = self.view.document()
        while document.blockCount() > _MAX_LINES:
            cursor = QTextCursor(document)
            cursor.movePosition(QTextCursor.MoveOperation.Start)
            cursor.movePosition(
                QTextCursor.MoveOperation.NextBlock,
                QTextCursor.MoveMode.KeepAnchor,
            )
            cursor.removeSelectedText()


__all__ = ["ElidedSummaryLabel", "EventLogPanel"]
