"""流式胶囊标签区：紧凑展示可删除的币种/标签。"""

from __future__ import annotations

from collections.abc import Iterable

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QLabel,
    QLayout,
    QLayoutItem,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)


class FlowLayout(QLayout):
    """按可用宽度自动换行的布局。"""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        spacing: int = 6,
    ) -> None:
        """创建流式布局。"""
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._spacing = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item: QLayoutItem) -> None:
        """追加布局项。"""
        self._items.append(item)

    def count(self) -> int:
        """布局项数量。"""
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:
        """按索引读取布局项。"""
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int) -> QLayoutItem | None:
        """按索引移除布局项。"""
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self) -> Qt.Orientation:
        """不占用额外扩展空间。"""
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        """高度随宽度变化。"""
        return True

    def heightForWidth(self, width: int) -> int:
        """按给定宽度计算所需高度。"""
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:
        """摆放子项。"""
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:
        """默认尺寸。"""
        return QSize(200, 28)

    def minimumSize(self) -> QSize:
        """最小尺寸。"""
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        return size

    def _do_layout(self, rect: QRect, *, test_only: bool) -> int:
        """执行换行排版并返回总高度。"""
        left, top, right, bottom = self.getContentsMargins()
        effective = rect.adjusted(left, top, -right, -bottom)
        x = effective.x()
        y = effective.y()
        line_height = 0
        for item in self._items:
            hint = item.sizeHint()
            next_x = x + hint.width() + self._spacing
            if next_x - self._spacing > effective.right() and line_height > 0:
                x = effective.x()
                y = y + line_height + self._spacing
                next_x = x + hint.width() + self._spacing
                line_height = 0
            if not test_only:
                item.setGeometry(QRect(x, y, hint.width(), hint.height()))
            x = next_x
            line_height = max(line_height, hint.height())
        return y + line_height - rect.y() + bottom


class TagInput(QWidget):
    """可删除的胶囊标签区；新增/删除由外部输入控件驱动。"""

    changed = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        empty_text: str = "",
        max_height: int = 68,
    ) -> None:
        """创建标签区。

        Args:
            parent: 父控件。
            empty_text: 无标签时的占位说明。
            max_height: 最大高度，避免标签过多撑高表单。
        """
        super().__init__(parent)
        self._empty_text = empty_text
        self._chips: dict[str, QPushButton] = {}
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.setMaximumHeight(max_height)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        self._flow_host = QWidget(self)
        self._flow = FlowLayout(self._flow_host, spacing=6)
        layout.addWidget(self._flow_host)
        self._empty = QLabel(empty_text, self)
        self._empty.setObjectName("Muted")
        layout.addWidget(self._empty)
        self._refresh_empty()

    def values(self) -> list[str]:
        """按添加顺序返回标签值。"""
        return list(self._chips)

    def set_values(self, values: Iterable[str], *, invalid: set[str] | None = None) -> None:
        """整体替换标签，不触发 ``changed``。

        Args:
            values: 新的标签值。
            invalid: 需要标红的失效标签集合。
        """
        self._clear()
        bad = invalid or set()
        for value in values:
            self._append(str(value), tone="warning" if value in bad else "")
        self._refresh_empty()

    def add_value(self, value: str) -> bool:
        """添加一个标签；重复或为空时返回 False。"""
        text = str(value).strip()
        if not text or text in self._chips:
            return False
        self._append(text)
        self._refresh_empty()
        self.changed.emit()
        return True

    def clear(self) -> None:
        """清空标签。"""
        self._clear()
        self._refresh_empty()

    def _append(self, value: str, *, tone: str = "") -> None:
        """创建一个可点击删除的胶囊。"""
        chip = QPushButton(f"{value}  ×", self._flow_host)
        chip.setObjectName("TagChip")
        if tone:
            chip.setProperty("tone", tone)
        chip.setCursor(Qt.CursorShape.PointingHandCursor)
        chip.setFixedHeight(22)
        chip.setToolTip(f"点击移除 {value}")
        chip.clicked.connect(lambda _checked=False, item=value: self._remove(item))
        self._flow.addWidget(chip)
        self._chips[value] = chip
        self._flow_host.updateGeometry()

    def _remove(self, value: str) -> None:
        """移除指定标签并发出变更信号。"""
        chip = self._chips.pop(value, None)
        if chip is None:
            return
        chip.setParent(None)
        chip.deleteLater()
        self._flow_host.updateGeometry()
        self._refresh_empty()
        self.changed.emit()

    def _clear(self) -> None:
        """清空所有胶囊。"""
        for chip in self._chips.values():
            chip.setParent(None)
            chip.deleteLater()
        self._chips.clear()
        self._flow_host.updateGeometry()

    def _refresh_empty(self) -> None:
        """根据是否有标签切换占位文案。"""
        self._empty.setVisible(not self._chips and bool(self._empty_text))


__all__ = ["FlowLayout", "TagInput"]
