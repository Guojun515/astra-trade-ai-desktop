"""卡片面板：带标题与操作区的圆角容器。"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QVBoxLayout,
    QWidget,
)


class Panel(QFrame):
    """统一的内容卡片。

    ``Panel`` 负责标题、说明、右上角操作区与内容布局，
    页面只把表格、表单或图表放进 ``body``。
    """

    def __init__(
        self,
        title: str = "",
        subtitle: str = "",
        parent: QWidget | None = None,
        *,
        spacing: int = 10,
        tone: str | None = None,
        header_gap: int = 12,
    ) -> None:
        """创建卡片。

        Args:
            title: 卡片标题。
            subtitle: 卡片说明。
            parent: 父控件。
            spacing: 内容区间距。
            tone: 语义色调，例如 ``danger`` 用于危险操作区。
            header_gap: 标题栏与内容区的垂直间距。
        """
        super().__init__(parent)
        self.setObjectName("Card")
        if tone:
            self.setProperty("tone", tone)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 16)
        outer.setSpacing(header_gap)

        self._header = QHBoxLayout()
        self._header.setContentsMargins(0, 0, 0, 0)
        self._header.setSpacing(10)
        text_column = QVBoxLayout()
        text_column.setContentsMargins(0, 0, 0, 0)
        text_column.setSpacing(2)
        self.title_label = QLabel(title, self)
        self.title_label.setObjectName("SectionTitle")
        self.subtitle_label = QLabel(subtitle, self)
        self.subtitle_label.setObjectName("Muted")
        text_column.addWidget(self.title_label)
        text_column.addWidget(self.subtitle_label)
        self.actions = QHBoxLayout()
        self.actions.setContentsMargins(0, 0, 0, 0)
        self.actions.setSpacing(8)
        self._header.addLayout(text_column)
        self._header.addStretch(1)
        self._header.addLayout(self.actions)
        if title or subtitle:
            outer.addLayout(self._header)
        else:
            self.title_label.hide()
            self.subtitle_label.hide()

        self.body = QVBoxLayout()
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(spacing)
        outer.addLayout(self.body, 1)

    def add_header_action(self, widget: QWidget) -> None:
        """在标题右侧添加操作控件。"""
        self.actions.addWidget(widget)

    def add_widget(self, widget: QWidget, stretch: int = 0) -> None:
        """把控件加入内容区。"""
        self.body.addWidget(widget, stretch)

    def add_layout(self, layout: QLayout, stretch: int = 0) -> None:
        """把布局加入内容区。"""
        self.body.addLayout(layout, stretch)

    def add_stretch(self, stretch: int = 0) -> None:
        """在内容区底部追加伸缩占位。"""
        self.body.addStretch(stretch)

    def set_subtitle(self, text: str) -> None:
        """更新副标题。"""
        self.subtitle_label.setText(text)
        self.subtitle_label.show()


__all__ = ["Panel"]
