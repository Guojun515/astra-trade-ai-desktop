"""通用两段式行卡片：浅灰摘要条 + 多列主体。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

_SUMMARY_HEIGHT = 30
_BODY_HEIGHT = 50


@dataclass(frozen=True, slots=True)
class RowColumn:
    """主体区的一列。

    Attributes:
        title: 浅灰小标题。
        content: 内容控件（QLabel、徽章行等）。
        stretch: 弹性占比；设置了 ``width`` 时忽略。
        width: 固定列宽；为空表示按 ``stretch`` 分配。
    """

    title: str
    content: QWidget
    stretch: int = 1
    width: int | None = None


class StructuredRowCard(QFrame):
    """通用信息行卡片。

    上层为浅灰摘要条，左右插槽分别放主信息与状态；
    下层为主体区，按列渲染浅灰标题 + 内容值，最右侧为固定宽度操作区。
    """

    def __init__(
        self,
        summary_left: Sequence[QWidget],
        summary_right: Sequence[QWidget] | None = None,
        columns: Sequence[RowColumn] = (),
        actions: QWidget | None = None,
        *,
        actions_width: int = 0,
        parent: QWidget | None = None,
        summary_height: int = _SUMMARY_HEIGHT,
        body_height: int = _BODY_HEIGHT,
    ) -> None:
        """创建行卡片。

        Args:
            summary_left: 摘要条左侧控件（名称、编码、类型徽章等）。
            summary_right: 摘要条右侧控件（状态徽章等）。
            columns: 主体区列配置。
            actions: 固定宽度操作区控件，例如 ``InlineActionsCell``。
            actions_width: 操作区固定宽度；0 表示按控件尺寸。
            parent: 父控件。
            summary_height: 摘要条高度。
            body_height: 主体区高度。
        """
        super().__init__(parent)
        self.setObjectName("StructuredRowCard")
        self.setFixedHeight(summary_height + body_height)
        self.summary_left = list(summary_left)
        self.summary_right = list(summary_right or ())
        self.columns = list(columns)
        self.actions = actions

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_summary(summary_height))
        outer.addWidget(self._build_body(body_height, actions, actions_width))

    def _build_summary(self, height: int) -> QWidget:
        """构建浅灰摘要条。"""
        bar = QWidget(self)
        bar.setObjectName("StructuredSummaryBar")
        bar.setFixedHeight(height)
        row = QHBoxLayout(bar)
        row.setContentsMargins(14, 0, 14, 0)
        row.setSpacing(8)
        for widget in self.summary_left:
            row.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addStretch(1)
        for widget in self.summary_right:
            row.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)
        return bar

    def _build_body(
        self,
        height: int,
        actions: QWidget | None,
        actions_width: int,
    ) -> QWidget:
        """构建多列主体区与右侧操作区。"""
        body = QWidget(self)
        body.setObjectName("StructuredBody")
        body.setFixedHeight(height)
        row = QHBoxLayout(body)
        row.setContentsMargins(14, 4, 14, 4)
        row.setSpacing(18)

        for column in self.columns:
            box = QWidget(body)
            if column.width is not None:
                box.setFixedWidth(column.width)
            layout = QVBoxLayout(box)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(1)
            title = QLabel(column.title, box)
            title.setObjectName("StructuredColumnTitle")
            layout.addWidget(title)
            layout.addWidget(column.content)
            if column.width is not None:
                row.addWidget(box)
            else:
                row.addWidget(box, max(1, column.stretch))

        if actions is not None:
            if actions_width > 0:
                actions.setFixedWidth(actions_width)
            row.addWidget(actions, 0, Qt.AlignmentFlag.AlignRight)
        return body


__all__ = ["RowColumn", "StructuredRowCard"]
