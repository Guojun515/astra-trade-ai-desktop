"""轻量分段切换控件。"""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QHBoxLayout,
    QPushButton,
    QSizePolicy,
    QWidget,
)


class SegmentedControl(QWidget):
    """互斥的分段按钮组。"""

    changed = Signal(str)

    def __init__(
        self,
        options: Sequence[str],
        parent: QWidget | None = None,
        *,
        current: str | None = None,
    ) -> None:
        """创建分段控件。"""
        super().__init__(parent)
        self.setObjectName("SegmentedControl")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setSizePolicy(
            QSizePolicy.Policy.Maximum,
            QSizePolicy.Policy.Fixed,
        )
        self._buttons: dict[str, QPushButton] = {}
        self._current = ""
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(2)
        for value in options:
            button = QPushButton(value, self)
            button.setObjectName("SegmentButton")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, selected=value: self._activate(selected))
            self._group.addButton(button)
            self._buttons[value] = button
            layout.addWidget(button)

        initial = current if current in self._buttons else next(iter(options), "")
        if initial:
            self._buttons[initial].setChecked(True)
            self._current = initial

    @property
    def current(self) -> str:
        """当前选中值。"""
        return self._current

    def button(self, value: str) -> QPushButton | None:
        """按值返回按钮，便于测试或外部定制。"""
        return self._buttons.get(value)

    def set_current(self, value: str, *, emit: bool = False) -> None:
        """设置选中值；默认不触发 changed。"""
        button = self._buttons.get(value)
        if button is None:
            return
        changed = value != self._current
        self._current = value
        button.setChecked(True)
        if emit and changed:
            self.changed.emit(value)

    def _activate(self, value: str) -> None:
        """点击按钮后更新并广播。"""
        if value == self._current:
            return
        self._current = value
        self.changed.emit(value)


__all__ = ["SegmentedControl"]
