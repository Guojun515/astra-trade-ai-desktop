"""语义提示横幅：浅蓝 / 浅黄 / 浅红背景的信息条。"""

from __future__ import annotations

from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QWidget


class AlertBanner(QFrame):
    """轻量提示条。

    ``tone`` 支持 ``info``（浅蓝）、``warning``（浅黄）、``danger``（浅红），
    由全局 QSS 按 Token 上色；右侧可附加徽章或按钮。
    """

    def __init__(
        self,
        text: str,
        tone: str = "info",
        parent: QWidget | None = None,
        *,
        trailing: QWidget | None = None,
    ) -> None:
        """创建提示横幅。

        Args:
            text: 提示文案。
            tone: 语义色调。
            parent: 父控件。
            trailing: 右侧附加控件（例如 ``强制开启`` 徽章）。
        """
        super().__init__(parent)
        self.setObjectName("AlertBanner")
        self.setProperty("tone", tone)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(10)
        self.label = QLabel(text, self)
        self.label.setWordWrap(True)
        layout.addWidget(self.label, 1)
        if trailing is not None:
            layout.addWidget(trailing, 0)

    def set_text(self, text: str) -> None:
        """更新提示文案。"""
        self.label.setText(text)


__all__ = ["AlertBanner"]
