"""表格操作列的紧凑文字链接按钮组。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QWidget

ActionTone = Literal["default", "danger"]


@dataclass(frozen=True, slots=True)
class InlineAction:
    """一个文字链接动作。"""

    text: str
    key: str | None = None
    tone: ActionTone = "default"
    enabled: bool = True


class InlineActionsCell(QWidget):
    """表格操作列容器。"""

    action_triggered = Signal(str)

    def __init__(
        self,
        actions: Sequence[InlineAction],
        parent: QWidget | None = None,
    ) -> None:
        """创建操作单元格。"""
        super().__init__(parent)
        self.setObjectName("InlineActionsCell")
        self._buttons: dict[str, QPushButton] = {}
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(8)
        self._layout.addStretch(1)
        self.set_actions(actions)

    def set_actions(self, actions: Sequence[InlineAction]) -> None:
        """整体替换动作按钮。"""
        while self._layout.count():
            item = self._layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()
        self._buttons.clear()
        for action in actions:
            key = action.key or action.text
            button = QPushButton(action.text, self)
            button.setObjectName("LinkButton")
            button.setProperty("tone", action.tone)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setEnabled(action.enabled)
            button.clicked.connect(
                lambda _checked=False, value=key: self.action_triggered.emit(value)
            )
            self._layout.addWidget(button)
            self._buttons[key] = button
        self._layout.addStretch(1)

    def button(self, key: str) -> QPushButton | None:
        """按 key 返回按钮。"""
        return self._buttons.get(key)


__all__ = ["ActionTone", "InlineAction", "InlineActionsCell"]
