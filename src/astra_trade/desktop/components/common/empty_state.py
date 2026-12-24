"""通用空态占位组件。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QEvent, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPalette, QPen
from PySide6.QtWidgets import (
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)


class EmptyStateIcon(QWidget):
    """淡灰的轻量空态图标。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        """创建图标。"""
        super().__init__(parent)
        self.setFixedSize(44, 44)

    def paintEvent(self, event: Any) -> None:
        """用当前文字色绘制低透明度线框。"""
        color = QColor(self.palette().color(QPalette.ColorRole.WindowText))
        color.setAlpha(72)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color, 1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        path = QPainterPath()
        path.addRoundedRect(QRectF(8, 12, 28, 20), 4, 4)
        painter.drawPath(path)
        painter.drawLine(14, 23, 30, 23)
        painter.drawLine(18, 18, 26, 18)
        painter.end()

    def changeEvent(self, event: QEvent) -> None:
        """主题或调色板变化时重绘。"""
        if event.type() in (
            QEvent.Type.PaletteChange,
            QEvent.Type.StyleChange,
        ):
            self.update()
        super().changeEvent(event)


class EmptyStateWidget(QWidget):
    """居中的空态占位，可带主操作按钮。"""

    action_clicked = Signal()

    def __init__(
        self,
        title: str = "暂无数据",
        description: str = "",
        parent: QWidget | None = None,
        *,
        action_text: str | None = None,
    ) -> None:
        """创建空态。"""
        super().__init__(parent)
        self.setObjectName("EmptyState")
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addStretch(1)

        self.icon = EmptyStateIcon(self)
        layout.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignHCenter)

        self.title_label = QLabel(title, self)
        self.title_label.setObjectName("EmptyStateTitle")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.title_label)

        self.description_label = QLabel(description, self)
        self.description_label.setObjectName("EmptyStateDescription")
        self.description_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.description_label.setWordWrap(True)
        self.description_label.setMaximumWidth(460)
        self.description_label.setSizePolicy(
            QSizePolicy.Policy.Preferred,
            QSizePolicy.Policy.Minimum,
        )
        self.description_label.setVisible(bool(description))
        layout.addWidget(self.description_label, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(4)

        self.action_button = QPushButton("", self)
        self.action_button.setObjectName("Primary")
        self.action_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.action_button.clicked.connect(self._handle_action)
        self._action_callback: Callable[[], None] | None = None
        self.set_action(action_text or "")
        layout.addWidget(self.action_button, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(1)

    def set_message(self, title: str, description: str = "") -> None:
        """更新主副提示。"""
        self.title_label.setText(title)
        self.description_label.setText(description)
        self.description_label.setVisible(bool(description))

    def set_action(
        self,
        text: str,
        callback: Callable[[], None] | None = None,
    ) -> None:
        """设置或隐藏主操作按钮。"""
        self._action_callback = callback
        self.action_button.setText(text)
        self.action_button.setVisible(bool(text))

    def _handle_action(self) -> None:
        """发出操作信号并执行可选回调。"""
        self.action_clicked.emit()
        if self._action_callback is not None:
            self._action_callback()


__all__ = ["EmptyStateIcon", "EmptyStateWidget"]
