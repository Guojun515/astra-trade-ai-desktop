"""语义状态徽章。"""

from __future__ import annotations

from typing import Literal

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QSizePolicy, QWidget

StatusTone = Literal["success", "warning", "danger", "info", "neutral"]
_TONES = {"success", "warning", "danger", "info", "neutral"}


class StatusBadge(QLabel):
    """带可选圆点的圆角状态徽章。"""

    def __init__(
        self,
        text: str = "",
        tone: StatusTone = "neutral",
        parent: QWidget | None = None,
        *,
        dot: bool = False,
    ) -> None:
        """创建状态徽章。"""
        super().__init__(parent)
        self.setObjectName("StatusBadge")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(
            QSizePolicy.Policy.Maximum,
            QSizePolicy.Policy.Fixed,
        )
        self._dot = dot
        self._text = text
        self.set_tone(tone)
        self._refresh()

    def set_tone(self, tone: str) -> None:
        """切换语义色调。"""
        value = tone if tone in _TONES else "neutral"
        self.setProperty("tone", value)
        style = self.style()
        if style is not None:
            style.unpolish(self)
            style.polish(self)

    def set_status(self, text: str, tone: str | None = None) -> None:
        """更新文案与可选语义色调。"""
        self._text = text
        if tone is not None:
            self.set_tone(tone)
        self._refresh()

    def _refresh(self) -> None:
        """按圆点选项刷新文本。"""
        prefix = "●  " if self._dot else ""
        super().setText(f"{prefix}{self._text}")


__all__ = ["StatusBadge", "StatusTone"]
