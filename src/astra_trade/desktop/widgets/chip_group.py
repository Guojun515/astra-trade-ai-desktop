"""胶囊复选框组：多选能力 / 模式标签。"""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QWidget


class ChipGroup(QWidget):
    """一组互不排斥的可勾选胶囊按钮。

    Args:
        options: ``(值, 显示文案)`` 序列。
    """

    selection_changed = Signal()

    def __init__(
        self,
        options: Sequence[tuple[str, str]],
        parent: QWidget | None = None,
    ) -> None:
        """创建胶囊复选框组。"""
        super().__init__(parent)
        self._buttons: dict[str, QPushButton] = {}
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        for value, label in options:
            button = QPushButton(label, self)
            button.setObjectName("ChipToggle")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(self.selection_changed.emit)
            layout.addWidget(button)
            self._buttons[value] = button
        layout.addStretch(1)

    def selected_values(self) -> list[str]:
        """返回全部勾选值。"""
        return [value for value, button in self._buttons.items() if button.isChecked()]

    def set_selected(self, values: Sequence[str]) -> None:
        """整体替换勾选值。"""
        wanted = set(values)
        for value, button in self._buttons.items():
            button.setChecked(value in wanted)


__all__ = ["ChipGroup"]
