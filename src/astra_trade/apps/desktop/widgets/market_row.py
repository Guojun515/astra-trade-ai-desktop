"""行情中心左侧交易对列表项。"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from astra_trade.apps.desktop.viewmodels.formatting import (
    compact_number,
    decimal_text,
    is_positive,
    price_text,
)


class CoinBadge(QWidget):
    """无第三方图标库时的圆形币种标识。"""

    def __init__(
        self,
        label: str,
        color: str,
        parent: QWidget | None = None,
        *,
        size: int = 24,
    ) -> None:
        """创建币种圆形徽标。"""
        super().__init__(parent)
        self._label = (label[:1] or "?").upper()
        self._color = QColor(color)
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def paintEvent(self, event: Any) -> None:
        """绘制渐变圆形与首字母。"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
        gradient.setColorAt(0.0, self._color.lighter(132))
        gradient.setColorAt(1.0, self._color.darker(112))
        painter.setPen(QPen(QColor(255, 255, 255, 46), 1))
        painter.setBrush(gradient)
        painter.drawEllipse(rect)

        font = QFont("Segoe UI")
        font.setPixelSize(max(10, rect.height() * 0.4))
        font.setWeight(QFont.Weight.Bold)
        painter.setFont(font)
        painter.setPen(QColor("#0B0F19") if self._color.lightness() > 165 else QColor("#FFFFFF"))
        painter.drawText(
            rect,
            Qt.AlignmentFlag.AlignCenter,
            self._label,
        )


class MarketRow(QFrame):
    """左侧行情列表中的单个交易对。"""

    clicked = Signal(str)

    def __init__(
        self,
        symbol: str,
        color: str,
        parent: QWidget | None = None,
    ) -> None:
        """创建交易对行。"""
        super().__init__(parent)
        self._symbol = symbol
        self.setObjectName("MarketRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedHeight(48)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(6)

        display = symbol.split("-", 1)[0]
        badge = CoinBadge(display, color, self)
        layout.addWidget(badge, 0, Qt.AlignmentFlag.AlignVCenter)

        text_column = QVBoxLayout()
        text_column.setContentsMargins(0, 0, 0, 0)
        text_column.setSpacing(2)
        symbol_row = QHBoxLayout()
        symbol_row.setContentsMargins(0, 0, 0, 0)
        symbol_row.setSpacing(3)
        self.symbol_label = QLabel(display, self)
        self.symbol_label.setObjectName("MarketSymbol")
        self.pair_label = QLabel(f"/{symbol.split('-', 1)[-1]}", self)
        self.pair_label.setObjectName("MarketPair")
        symbol_row.addWidget(self.symbol_label)
        symbol_row.addWidget(self.pair_label)
        symbol_row.addStretch(1)
        self.meta_label = QLabel("24H 量 --", self)
        self.meta_label.setObjectName("MarketMeta")
        text_column.addLayout(symbol_row)
        text_column.addWidget(self.meta_label)
        layout.addLayout(text_column, 1)

        # 右侧数值列按内容锁定宽度，布局再窄也不能压扁价格或涨跌胶囊。
        right_column = QWidget(self)
        right_column.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        right_layout = QVBoxLayout(right_column)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(2)
        right_layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        self.price_label = QLabel("--", right_column)
        self.price_label.setObjectName("MarketPrice")
        self.price_label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.price_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.change_label = QLabel("--", right_column)
        self.change_label.setObjectName("MarketChange")
        self.change_label.setProperty("trend", "flat")
        self.change_label.setFixedHeight(18)
        self.change_label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.change_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        right_layout.addWidget(self.price_label, 0, Qt.AlignmentFlag.AlignRight)
        right_layout.addWidget(self.change_label, 0, Qt.AlignmentFlag.AlignRight)
        layout.addWidget(right_column, 0, Qt.AlignmentFlag.AlignRight)

        for label in (
            self.symbol_label,
            self.pair_label,
            self.meta_label,
            self.price_label,
            self.change_label,
        ):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def set_ticker(self, ticker: dict[str, Any]) -> None:
        """更新价格、涨跌幅与 24H 成交量。"""
        price = ticker.get("last_price", "0")
        change = ticker.get("change_percent_24h", "0")
        self.price_label.setText(price_text(price))

        positive = is_positive(change)
        sign = "+" if positive is True else ""
        self.change_label.setText(f"{sign}{decimal_text(change, 2)}%")
        trend = "up" if positive is True else "down" if positive is False else "flat"
        self.change_label.setProperty("trend", trend)
        self._repolish(self.change_label)

        volume = compact_number(ticker.get("volume_24h", "0"))
        self.meta_label.setText(f"24H 量 {volume}")

    def set_unavailable(self) -> None:
        """没有行情时显示占位内容。"""
        self.price_label.setText("--")
        self.change_label.setText("--")
        self.change_label.setProperty("trend", "flat")
        self.meta_label.setText("暂无行情")
        self._repolish(self.change_label)

    def set_selected(self, selected: bool) -> None:
        """更新选中态。"""
        self.setProperty("selected", "true" if selected else "false")
        self._repolish(self)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """点击整行选择交易对。"""
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self._symbol)
        super().mousePressEvent(event)

    @staticmethod
    def _repolish(widget: QWidget) -> None:
        """动态属性变化后重新应用 QSS。"""
        style = widget.style()
        if style is not None:
            style.unpolish(widget)
            style.polish(widget)


__all__ = ["CoinBadge", "MarketRow"]
