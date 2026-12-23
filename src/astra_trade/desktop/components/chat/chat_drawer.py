"""全局 Ctrl+K 对话抽屉组件（ChatDrawer）。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from astra_trade.desktop.components.chat.chat_view import ChatView


class ChatDrawer(QDialog):
    """全局快捷唤起的 AI 助手对话抽屉。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        """创建全局对话抽屉。"""
        super().__init__(parent)
        self.setWindowTitle("AI 助手（快捷抽屉）")
        self.resize(520, 680)
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        title = QLabel("AI 助手快捷抽屉 · Ctrl+K", self)
        title.setObjectName("SectionTitle")
        close_btn = QPushButton("关闭", self)
        close_btn.setObjectName("Ghost")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.close)
        bar.addWidget(title)
        bar.addStretch(1)
        bar.addWidget(close_btn)
        root.addLayout(bar)

        self.chat_view = ChatView(self)
        root.addWidget(self.chat_view, 1)


__all__ = ["ChatDrawer"]
