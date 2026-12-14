"""可折叠卡片：固定高度头部 + 可平滑收起的内容区。

收起后内容区隐藏，父布局中 ``stretch`` 更大的下方卡片自动占满释放的空间。
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractButton,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

_HEADER_HEIGHT = 52
_MAX_HEIGHT = 16_777_215


class CollapsibleCard(QFrame):
    """带摘要插槽与折叠切换的白色卡片。

    头部左侧为标题与摘要插槽（收起态展示关键状态徽章与标签），
    右侧为快捷动作插槽与 ``展开配置 ⌄ / 收起配置 ⌃`` 切换按钮；
    点击头部空白区域同样可以切换。
    """

    toggled = Signal(bool)

    def __init__(
        self,
        title: str,
        parent: QWidget | None = None,
        *,
        collapsed_text: str = "展开配置 ⌄",
        expanded_text: str = "收起配置 ⌃",
    ) -> None:
        """创建可折叠卡片。

        Args:
            title: 头部标题，可后续通过 :meth:`set_title` 更新。
            parent: 父控件。
            collapsed_text: 收起态切换按钮文案。
            expanded_text: 展开态切换按钮文案。
        """
        super().__init__(parent)
        self.setObjectName("Card")
        self._expanded = True
        self._collapsed_text = collapsed_text
        self._expanded_text = expanded_text
        self._anim: QPropertyAnimation | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 0, 18, 16)
        outer.setSpacing(0)

        header = QFrame(self)
        header.setObjectName("CardHeader")
        header.setFixedHeight(_HEADER_HEIGHT)
        header.setCursor(Qt.CursorShape.PointingHandCursor)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(10)

        self.title_label = QLabel(title, header)
        self.title_label.setObjectName("SectionTitle")
        header_layout.addWidget(self.title_label)

        self.summary_layout = QHBoxLayout()
        self.summary_layout.setContentsMargins(0, 0, 0, 0)
        self.summary_layout.setSpacing(6)
        header_layout.addLayout(self.summary_layout)

        header_layout.addStretch(1)

        self.actions_layout = QHBoxLayout()
        self.actions_layout.setContentsMargins(0, 0, 0, 0)
        self.actions_layout.setSpacing(8)
        header_layout.addLayout(self.actions_layout)

        self.toggle_button = QPushButton(self._expanded_text, header)
        self.toggle_button.setObjectName("CollapseToggle")
        self.toggle_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle_button.setFlat(True)
        self.toggle_button.clicked.connect(self._on_toggle_clicked)
        header_layout.addWidget(self.toggle_button)

        header.mousePressEvent = self._on_header_press  # type: ignore[method-assign]
        self._header = header
        outer.addWidget(header)

        self._content = QWidget(self)
        self.content_layout = QVBoxLayout(self._content)
        self.content_layout.setContentsMargins(0, 4, 0, 0)
        self.content_layout.setSpacing(10)
        outer.addWidget(self._content, 1)

    def is_expanded(self) -> bool:
        """当前是否处于展开状态。"""
        return self._expanded

    def set_expanded(self, expanded: bool, animated: bool = True) -> None:
        """展开或收起内容区。

        Args:
            expanded: 目标状态。
            animated: 是否使用平滑动画。
        """
        expanded = bool(expanded)
        if expanded == self._expanded:
            return
        self._expanded = expanded
        self.toggle_button.setText(self._expanded_text if expanded else self._collapsed_text)
        if self._anim is not None:
            self._anim.stop()
            self._anim.deleteLater()
            self._anim = None
        if not animated or not self.isVisible():
            self._content.setVisible(expanded)
            self._content.setMaximumHeight(_MAX_HEIGHT)
            self.toggled.emit(expanded)
            return

        if expanded:
            self._content.setMaximumHeight(0)
            self._content.setVisible(True)
            start, end = 0, max(1, self._content.sizeHint().height())
        else:
            self._content.setVisible(True)
            start, end = max(1, self._content.height()), 0
        animation = QPropertyAnimation(self._content, b"maximumHeight", self)
        animation.setDuration(160)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        animation.setStartValue(start)
        animation.setEndValue(end)
        animation.finished.connect(self._on_animation_finished)
        self._anim = animation
        animation.start()

    def set_title(self, title: str) -> None:
        """更新头部标题。"""
        self.title_label.setText(title)

    def add_summary_widget(self, widget: QWidget) -> None:
        """在头部标题右侧添加摘要控件（徽章、标签等）。"""
        self.summary_layout.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)

    def clear_summary(self) -> None:
        """清空摘要插槽。"""
        while self.summary_layout.count():
            item = self.summary_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()

    def add_header_action(self, widget: QWidget) -> None:
        """在折叠按钮左侧添加快捷动作控件。"""
        self.actions_layout.addWidget(widget)

    def add_layout(self, layout: QLayout, stretch: int = 0) -> None:
        """把布局加入内容区。"""
        self.content_layout.addLayout(layout, stretch)

    def add_widget(self, widget: QWidget, stretch: int = 0) -> None:
        """把控件加入内容区。"""
        self.content_layout.addWidget(widget, stretch)

    def _on_toggle_clicked(self) -> None:
        """点击切换按钮。"""
        self.set_expanded(not self._expanded)

    def _on_header_press(self, event: Any) -> None:
        """点击头部空白区域切换；按钮事件会被子控件自行消费。

        Note:
            头部里的快捷按钮（如「测试连接」）会自己处理鼠标事件，
            但鼠标事件仍可能冒泡到头部，这里显式跳过，避免点按钮时
            配置卡跟着展开/收起。
        """
        if event.button() == Qt.MouseButton.LeftButton and not self._hit_action(
            event.position().toPoint()
        ):
            self.set_expanded(not self._expanded)
        QFrame.mousePressEvent(self, event)

    def _hit_action(self, point: Any) -> bool:
        """判断头部坐标是否落在按钮等交互子控件上。"""
        child = self._header.childAt(point)
        while child is not None and child is not self._header:
            if isinstance(child, QAbstractButton):
                return True
            child = child.parentWidget()
        return False

    def _on_animation_finished(self) -> None:
        """动画结束后恢复高度约束并按需隐藏内容区。"""
        if not self._expanded:
            self._content.setVisible(False)
        self._content.setMaximumHeight(_MAX_HEIGHT)


__all__ = ["CollapsibleCard"]
