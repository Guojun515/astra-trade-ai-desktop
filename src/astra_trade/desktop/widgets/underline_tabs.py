"""一级页面下划线页签栏控件。"""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QPushButton,
    QSizePolicy,
    QWidget,
)


class UnderlineTabs(QFrame):
    """带底部强调色指示线的一级模块切换栏。

    与 :class:`SegmentedControl`（表格/卡片内二级筛选）在视觉上明确分层：
    一级页签采用透明底 + 底部 ``2px`` 蓝色指示线，底部附通栏细分割线。
    """

    changed = Signal(str)

    def __init__(
        self,
        options: Sequence[str],
        parent: QWidget | None = None,
        *,
        current: str | None = None,
    ) -> None:
        """创建下划线页签栏。

        Args:
            options: 页签标识列表（默认作为展示文案）。
            parent: 父控件。
            current: 初始选中项；缺省时选中第一项。
        """
        super().__init__(parent)
        self.setObjectName("UnderlineTabs")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._buttons: dict[str, QPushButton] = {}
        self._current = ""
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)

        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(20)
        for value in options:
            button = QPushButton(value, self)
            button.setObjectName("UnderlineTab")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, selected=value: self._activate(selected))
            self._group.addButton(button)
            self._buttons[value] = button
            self._layout.addWidget(button)
        self._layout.addStretch(1)

        initial = current if current in self._buttons else next(iter(options), "")
        if initial:
            self._buttons[initial].setChecked(True)
            self._current = initial

    @property
    def current(self) -> str:
        """当前选中的页签标识。"""
        return self._current

    def button(self, value: str) -> QPushButton | None:
        """按页签标识返回对应按钮。"""
        return self._buttons.get(value)

    def set_tab_label(self, value: str, label: str) -> None:
        """更新页签显示文案（例如附带数量角标），不改变内部标识。"""
        button = self._buttons.get(value)
        if button is not None:
            button.setText(label)

    def add_trailing_widget(self, widget: QWidget) -> None:
        """在页签栏最右侧添加操作控件（如筛选器或新增按钮）。"""
        self._layout.addWidget(widget)

    def set_current(self, value: str, *, emit: bool = False) -> None:
        """设置当前选中页签；默认不触发 ``changed`` 信号。"""
        button = self._buttons.get(value)
        if button is None:
            return
        changed = value != self._current
        self._current = value
        button.setChecked(True)
        if emit and changed:
            self.changed.emit(value)

    def _activate(self, value: str) -> None:
        """用户点击页签时更新状态并广播。"""
        if value == self._current:
            return
        self._current = value
        self.changed.emit(value)


__all__ = ["UnderlineTabs"]
