"""紧凑指标汇总卡。"""

from __future__ import annotations

from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget


class SummaryCard(QFrame):
    """标题 + 数值 + 说明的小卡片。"""

    def __init__(
        self,
        title: str,
        parent: QWidget | None = None,
    ) -> None:
        """创建汇总卡。"""
        super().__init__(parent)
        self.setObjectName("Card")
        self.setMinimumHeight(84)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(3)
        self.title_label = QLabel(title, self)
        self.title_label.setObjectName("KpiLabel")
        self.value_label = QLabel("--", self)
        self.value_label.setObjectName("SummaryValue")
        self.hint_label = QLabel("", self)
        self.hint_label.setObjectName("SummaryHint")
        layout.addWidget(self.title_label)
        layout.addWidget(self.value_label)
        layout.addWidget(self.hint_label)

    def set_value(self, value: str, hint: str = "") -> None:
        """更新数值与说明。"""
        self.value_label.setText(value)
        self.hint_label.setText(hint)


__all__ = ["SummaryCard"]
