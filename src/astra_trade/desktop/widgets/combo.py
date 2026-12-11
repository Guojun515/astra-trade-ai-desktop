"""统一 QComboBox：圆角弹层、固定弹出位置与一致的选项样式。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from PySide6.QtCore import QPoint, QRectF, QSize, Qt
from PySide6.QtGui import QBrush, QPainter, QPainterPath, QPalette, QRegion
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QWidget,
)


class ComboItemDelegate(QStyledItemDelegate):
    """为下拉项绘制圆角悬停/选中背景，并统一行高。"""

    def sizeHint(
        self,
        option: QStyleOptionViewItem,
        index: Any,
    ) -> QSize:
        """固定选项高度为 34px。"""
        size = super().sizeHint(option, index)
        size.setHeight(max(34, size.height()))
        return size

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: Any,
    ) -> None:
        """绘制圆角背景后再交给默认 delegate 绘制文字。"""
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        hovered = bool(opt.state & QStyle.StateFlag.State_MouseOver)
        if selected or hovered:
            palette = opt.palette
            fill = palette.highlight().color()
            if selected:
                text = palette.highlightedText().color()
            else:
                fill.setAlpha(70)
                text = palette.text().color()

            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fill)
            painter.drawRoundedRect(
                QRectF(opt.rect).adjusted(2, 1, -2, -1),
                6,
                6,
            )
            painter.restore()

            opt.palette.setColor(QPalette.ColorRole.Text, text)
            opt.state &= ~QStyle.StateFlag.State_Selected
            opt.state &= ~QStyle.StateFlag.State_MouseOver
            opt.state &= ~QStyle.StateFlag.State_HasFocus
            opt.backgroundBrush = QBrush(Qt.BrushStyle.NoBrush)

        super().paint(painter, opt, index)


class ComboBox(QComboBox):
    """统一风格的下拉框，弹层固定贴在输入框下方 4px。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        """创建下拉框并配置弹层。"""
        super().__init__(parent)
        self.setItemDelegate(ComboItemDelegate(self))
        self.setMaxVisibleItems(10)
        view = self.view()
        view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self._configure_popup()

    def _configure_popup(self) -> None:
        """配置弹层为无边框、透明、无原生阴影的圆角窗口。"""
        popup = self.view().window()
        if popup is self:
            return
        popup.setWindowFlags(
            Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        popup.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        popup.setAutoFillBackground(False)

    def showPopup(self) -> None:
        """在输入框正下方 4px 处显示下拉列表。"""
        super().showPopup()
        popup = self.view().window()
        if popup is self:
            return

        self._configure_popup()
        hint = self.view().sizeHintForColumn(0) + 28
        width = min(max(self.width(), hint, 140), 420)
        popup.setFixedWidth(width)

        position = self.mapToGlobal(QPoint(0, self.height() + 4))
        screen = self.screen()
        if screen is not None:
            available = screen.availableGeometry()
            if position.x() + width > available.right() - 4:
                position.setX(max(available.left() + 4, available.right() - width - 4))
            if position.y() + popup.height() > available.bottom() - 4:
                above = self.mapToGlobal(QPoint(0, -popup.height() - 4))
                if above.y() >= available.top() + 4:
                    position.setY(above.y())
                else:
                    position.setY(
                        max(
                            available.top() + 4,
                            available.bottom() - popup.height() - 4,
                        )
                    )
        popup.move(position)

        path = QPainterPath()
        path.addRoundedRect(QRectF(popup.rect()), 8, 8)
        popup.setMask(QRegion(path.toFillPolygon().toPolygon()))
        popup.show()


__all__ = ["ComboBox", "ComboItemDelegate", "current_value", "fill_mapping", "set_value"]


def fill_mapping(combo: QComboBox, mapping: Mapping[str, str]) -> None:
    """按 ``编码 → 中文`` 映射填充下拉框，编码存入 itemData。"""
    combo.clear()
    for value, label in mapping.items():
        combo.addItem(label, value)


def current_value(combo: QComboBox) -> str:
    """读取当前选中的编码；无 data 时回退为显示文本。"""
    data = combo.currentData()
    return str(data) if data is not None else combo.currentText()


def set_value(combo: QComboBox, value: str) -> None:
    """按编码选中下拉项；未收录时保持不变。"""
    index = combo.findData(value)
    if index >= 0:
        combo.setCurrentIndex(index)
