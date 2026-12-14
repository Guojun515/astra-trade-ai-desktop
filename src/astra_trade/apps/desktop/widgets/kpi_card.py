"""KPI 卡片：图标 + 指标 + 趋势。"""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from astra_trade.apps.desktop.theme.icons import make_icon
from astra_trade.apps.desktop.theme.tokens import ThemeTokens


class KpiCard(QFrame):
    """仪表盘指标卡。"""

    def __init__(
        self,
        title: str,
        tokens: ThemeTokens,
        parent: QWidget | None = None,
        *,
        icon: str = "dashboard",
    ) -> None:
        """创建卡片。"""
        super().__init__(parent)
        self.setObjectName("Card")
        self._tokens = tokens
        self._icon_name = icon
        self.setMinimumHeight(124)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(6)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)
        self.icon_label = QLabel(self)
        self.icon_label.setObjectName("KpiIcon")
        self.icon_label.setFixedSize(28, 28)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._apply_icon()
        self.title_label = QLabel(title, self)
        self.title_label.setObjectName("KpiLabel")
        self.change_label = QLabel("", self)
        self.change_label.setObjectName("KpiChange")
        self.change_label.hide()
        top.addWidget(self.icon_label)
        top.addWidget(self.title_label)
        top.addStretch(1)
        top.addWidget(self.change_label, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(top)

        value_row = QHBoxLayout()
        value_row.setContentsMargins(0, 0, 0, 0)
        value_row.setSpacing(6)
        self.value_label = QLabel("--", self)
        self.value_label.setObjectName("KpiValue")
        self.unit_label = QLabel("", self)
        self.unit_label.setObjectName("KpiUnit")
        value_row.addWidget(self.value_label)
        value_row.addWidget(
            self.unit_label,
            0,
            Qt.AlignmentFlag.AlignBottom,
        )
        value_row.addStretch(1)
        layout.addLayout(value_row)

        self.hint_label = QLabel("", self)
        self.hint_label.setObjectName("KpiHint")
        layout.addWidget(self.hint_label)

    def _apply_icon(self) -> None:
        """按当前主题着色图标。"""
        icon = make_icon(self._icon_name, self._tokens.accent, size=16)
        self.icon_label.setPixmap(icon.pixmap(QSize(16, 16), 2.0))

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """主题切换后刷新图标颜色。"""
        self._tokens = tokens
        self._apply_icon()

    def set_value(
        self,
        value: str,
        hint: str = "",
        positive: bool | None = None,
        *,
        unit: str = "",
        change: str = "",
        change_positive: bool | None = None,
    ) -> None:
        """更新数值、单位、说明与涨跌幅胶囊。"""
        self.value_label.setText(value)
        self.unit_label.setText(unit)
        self.unit_label.setVisible(bool(unit))
        self.hint_label.setText(hint)
        trend = "up" if positive is True else "down" if positive is False else ""
        self.value_label.setProperty("trend", trend)
        self._repolish(self.value_label)

        self.change_label.setText(change)
        self.change_label.setVisible(bool(change))
        change_trend = (
            "up" if change_positive is True else "down" if change_positive is False else "flat"
        )
        self.change_label.setProperty("trend", change_trend)
        self._repolish(self.change_label)

    @staticmethod
    def _repolish(widget: QLabel) -> None:
        """刷新动态属性样式。"""
        style = widget.style()
        if style is not None:
            style.unpolish(widget)
            style.polish(widget)


__all__ = ["KpiCard"]
