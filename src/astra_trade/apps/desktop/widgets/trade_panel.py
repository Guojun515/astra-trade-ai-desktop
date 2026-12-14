"""实时成交面板：公共逐笔成交滚动列表。"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from astra_trade.apps.desktop.theme.tokens import ThemeTokens
from astra_trade.apps.desktop.viewmodels.formatting import price_text

# 与 Worker 端环形窗口一致的显示条数。
_ROWS = 50


class TradePanel(QWidget):
    """逐笔成交列表：时间 / 价格 / 数量，按 taker 方向着色。"""

    def __init__(self, tokens: ThemeTokens, parent: QWidget | None = None) -> None:
        """创建面板并预分配行。"""
        super().__init__(parent)
        self._tokens = tokens
        self._rows: list[tuple[QLabel, QLabel, QLabel]] = []
        self._records: list[dict[str, Any]] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(0)

        scroll_content = QWidget(self)
        self._grid = QGridLayout(scroll_content)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(8)
        self._grid.setVerticalSpacing(1)
        for index in range(_ROWS):
            time_label = QLabel("", scroll_content)
            price_label = QLabel("", scroll_content)
            volume_label = QLabel("", scroll_content)
            price_label.setAlignment(Qt.AlignmentFlag.AlignRight)
            volume_label.setAlignment(Qt.AlignmentFlag.AlignRight)
            self._grid.addWidget(time_label, index, 0)
            self._grid.addWidget(price_label, index, 1)
            self._grid.addWidget(volume_label, index, 2)
            price_label.hide()
            volume_label.hide()
            time_label.hide()
            self._rows.append((time_label, price_label, volume_label))
        for column, title in enumerate(("时间", "价格(USDT)", "数量(张)")):
            header = QLabel(title, self)
            header.setObjectName("DepthHeader")
            header.setAlignment(
                Qt.AlignmentFlag.AlignRight if column else Qt.AlignmentFlag.AlignLeft
            )
            self._grid.addWidget(header, 0, column)
        # 表头占第 0 行，数据从第 1 行开始。
        for index, (time_label, price_label, volume_label) in enumerate(self._rows):
            self._grid.addWidget(time_label, index + 1, 0)
            self._grid.addWidget(price_label, index + 1, 1)
            self._grid.addWidget(volume_label, index + 1, 2)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        # 列宽随面板自适应、数字已右对齐，禁掉横向滚动条避免出现被裁切的滚动区域。
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(scroll_content)
        layout.addWidget(scroll, 1)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """主题切换时更新颜色。"""
        self._tokens = tokens
        self._recolor()

    def append_trades(self, items: list[dict[str, Any]]) -> None:
        """追加一批新成交并重绘。"""
        if not items:
            return
        self._records.extend(items)
        self._records = self._records[-_ROWS:]
        self._render()

    # ------------------------------------------------------------------
    def _render(self) -> None:
        """把记录渲染到预分配行。"""
        records = list(reversed(self._records))  # 最新在最上
        for index, (time_label, price_label, volume_label) in enumerate(self._rows):
            if index >= len(records):
                time_label.hide()
                price_label.hide()
                volume_label.hide()
                continue
            record = records[index]
            time_label.setText(self._time_text(record))
            price_label.setText(price_text(record.get("price", "0")))
            volume_label.setText(self._volume_text(record.get("volume")))
            direction = str(record.get("direction", ""))
            color = self._tokens.up if direction == "buy" else self._tokens.down
            price_label.setStyleSheet(f"color: {color};")
            for label in (time_label, price_label, volume_label):
                label.show()

    def _recolor(self) -> None:
        """主题变化后按方向重新着色。"""
        self._render()

    @staticmethod
    def _time_text(record: dict[str, Any]) -> str:
        """毫秒时间戳转 HH:MM:SS。"""
        try:
            timestamp = int(record.get("ts_ms", 0)) / 1000
        except (TypeError, ValueError):
            return "--:--:--"
        if timestamp <= 0:
            return "--:--:--"
        return datetime.fromtimestamp(timestamp).strftime("%H:%M:%S")

    @staticmethod
    def _volume_text(value: Any) -> str:
        """数量紧凑文本。"""
        try:
            volume = Decimal(str(value))
        except (InvalidOperation, ValueError, TypeError):
            return "--"
        return f"{volume:,f}"


__all__ = ["TradePanel"]
