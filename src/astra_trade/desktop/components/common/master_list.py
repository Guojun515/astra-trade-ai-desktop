"""左侧主列表项：标题、状态徽章与标签，选中态带左侧蓝色指示条。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from astra_trade.desktop.components.common.status_badge import StatusBadge
from astra_trade.desktop.components.common.tag_input import FlowLayout


def make_chip(text: str, parent: QWidget | None = None, *, tone: str = "accent") -> QLabel:
    """创建一个小号标签胶囊。"""
    label = QLabel(text, parent)
    label.setObjectName("MiniChip")
    label.setProperty("tone", tone)
    return label


class MasterListItem(QFrame):
    """交易所 / Provider 主列表中的单个卡片项。

    点击整行发出 :attr:`clicked`；选中态通过 ``selected`` 动态属性
    切换浅蓝底与左侧 3px 蓝色指示条。
    """

    clicked = Signal(str)

    def __init__(
        self,
        key: str,
        title: str,
        parent: QWidget | None = None,
        *,
        compact_chips: bool = False,
    ) -> None:
        """创建列表项。

        Args:
            key: 列表项唯一标识，随 :attr:`clicked` 发出。
            title: 主标题文案。
            parent: 父控件。
            compact_chips: 是否使用更紧凑的小字号标签，便于单行容纳多个胶囊。
        """
        super().__init__(parent)
        self._key = key
        self._compact_chips = compact_chips
        self.setObjectName("MasterRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 9, 12, 9)
        layout.setSpacing(5)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)
        self.title_label = QLabel(title, self)
        self.title_label.setObjectName("MasterTitle")
        self.badge = StatusBadge("", "neutral", self)
        self._flag: QLabel | None = None
        self.top_layout = top
        top.addWidget(self.title_label, 1)
        top.addWidget(self.badge, 0, Qt.AlignmentFlag.AlignVCenter)

        self.chips_layout = FlowLayout(spacing=3 if compact_chips else 4)
        self.chips_layout.setContentsMargins(0, 0, 0, 0)

        layout.addLayout(top)
        layout.addLayout(self.chips_layout)

        for child in (self.title_label, self.badge):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def key(self) -> str:
        """列表项标识。"""
        return self._key

    def set_title(self, title: str) -> None:
        """更新标题。"""
        self.title_label.setText(title)

    def set_status(self, text: str, tone: str) -> None:
        """更新状态徽章文案与语义色。"""
        self.badge.set_status(text, tone)
        self.badge.setVisible(bool(text))

    def set_flag(self, text: str) -> None:
        """在状态徽章左侧显示一个小标记（例如 ``默认``）。"""
        if text:
            if self._flag is None:
                self._flag = make_chip(text, self)
                self.top_layout.addWidget(self._flag, 0, Qt.AlignmentFlag.AlignVCenter)
            else:
                self._flag.setText(text)
            self._flag.show()
        elif self._flag is not None:
            self._flag.hide()

    def set_chips(
        self,
        chips: Sequence[str | tuple[str, str]],
        *,
        max_visible: int = 3,
    ) -> None:
        """整体替换标签；超出数量的以 ``+N`` 汇总。"""
        while self.chips_layout.count():
            item = self.chips_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()
        visible = [chip if isinstance(chip, tuple) else (chip, "accent") for chip in chips]
        if max_visible > 0 and len(visible) > max_visible:
            hidden = len(visible) - (max_visible - 1)
            visible = [*visible[: max_visible - 1], (f"+{hidden}", "accent")]
        for chip in visible:
            text, tone = chip
            label = make_chip(text, self, tone=tone)
            if self._compact_chips:
                label.setStyleSheet("font-size: 9px; padding: 1px 5px;")
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            self.chips_layout.addWidget(label)

    def set_selected(self, selected: bool) -> None:
        """更新选中态。"""
        self.setProperty("selected", "true" if selected else "false")
        style = self.style()
        if style is not None:
            style.unpolish(self)
            style.polish(self)

    def mousePressEvent(self, event: Any) -> None:
        """点击整行选择该项。"""
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self._key)
        super().mousePressEvent(event)


__all__ = ["MasterListItem", "make_chip"]
