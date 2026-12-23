"""业务页「问 AI」快捷入口按钮辅助函数。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton, QWidget


def make_ask_ai_button(parent: QWidget, prompt: str = "") -> QPushButton:
    """创建「问 AI」按钮，优先唤起主窗口 ``Ctrl+K`` 对话抽屉并预填提示词。"""
    btn = QPushButton("问 AI", parent)
    btn.setObjectName("Ghost")
    btn.setCursor(Qt.CursorShape.PointingHandCursor)

    def _open() -> None:
        win = parent.window()
        opener = getattr(win, "_open_chat_drawer", None)
        if callable(opener):
            opener(prompt)
            return
        nav = getattr(parent, "navigation_requested", None)
        if nav is not None and hasattr(nav, "emit"):
            nav.emit("ai_agent")

    btn.clicked.connect(_open)
    return btn


__all__ = ["make_ask_ai_button"]
