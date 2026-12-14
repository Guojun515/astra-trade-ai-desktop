"""状态圆点/状态胶囊。"""

from __future__ import annotations

from html import escape

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QWidget

from astra_trade.apps.desktop.theme.tokens import ThemeTokens


class StatusDot(QFrame):
    """带文字的进程/连接状态指示灯。"""

    def __init__(
        self,
        label: str,
        tokens: ThemeTokens,
        parent: QWidget | None = None,
        description: str = "",
    ) -> None:
        """创建状态指示器。

        Args:
            label: 灯的展示名。
            tokens: 主题令牌。
            parent: 父控件。
            description: 悬停提示中的服务说明；为空时提示只含状态词。
        """
        super().__init__(parent)
        self.setObjectName("StatusPill")
        self.setFixedHeight(24)
        # 服务说明与错误原因需要阅读时间，避免默认tooltip一闪而过。
        self.setToolTipDuration(8000)
        self._label = label
        self._tokens = tokens
        self._status = "offline"
        self._status_text: str | None = None
        self._description = description
        self._reason = ""

        layout = QHBoxLayout(self)
        layout.setContentsMargins(9, 0, 9, 0)
        layout.setSpacing(6)

        self._dot = QLabel("●", self)
        self._dot.setFixedWidth(8)
        self._dot.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._text = QLabel(label, self)
        self._text.setObjectName("StatusPillText")
        layout.addWidget(self._dot)
        layout.addWidget(self._text)
        self.apply_theme(tokens)

    def set_status(self, status: str, text: str | None = None) -> None:
        """更新状态。"""
        self._status = status
        self._status_text = text
        color = self._tokens.status_color(status)
        self._dot.setStyleSheet(f"color: {color}; font-size: 9px;")
        self._text.setText(f"{self._label} {text}" if text is not None else self._label)
        self._refresh_tip()

    def set_reason(self, reason: str) -> None:
        """更新悬停提示中的原因行；空串表示清除。"""
        if reason == self._reason:
            return
        self._reason = reason
        self._refresh_tip()

    def _refresh_tip(self) -> None:
        """按当前状态与原因重建悬停提示。"""
        tip = {
            "ok": "正常",
            "warning": "警告",
            "error": "异常",
            "offline": "离线",
        }.get(self._status, "未知")
        if not self._description:
            self.setToolTip(f"{self._label}: {tip}")
            return
        # 说明必须拼进提示并由状态刷新重建：外部 setToolTip 会被这里的
        # 赋值覆盖，导致刷新一轮后悬停只剩状态词。固定宽度让较长的服务
        # 说明自然折成两行，避免提示框过窄或横跨整个屏幕。
        parts = [
            f"<b>{escape(self._label)}</b>",
            escape(self._description),
            f"当前状态：{tip}",
        ]
        if self._reason:
            parts.append(f"原因：{escape(self._reason)}")
        content = "<br>".join(parts)
        self.setToolTip(f"<div style='width: 280px; white-space: normal;'>{content}</div>")

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """主题切换后刷新圆点颜色。"""
        self._tokens = tokens
        self.set_status(self._status, self._status_text)


__all__ = ["StatusDot"]
