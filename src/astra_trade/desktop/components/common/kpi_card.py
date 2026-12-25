"""KPI 卡片：图标 + 指标 + 趋势。"""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from astra_trade.desktop.styles.icons import make_icon
from astra_trade.desktop.styles.tokens import ThemeTokens


class KpiCard(QFrame):
    """仪表盘指标卡。"""

    def __init__(
        self,
        title: str,
        tokens: ThemeTokens,
        parent: QWidget | None = None,
        *,
        icon: str = "dashboard",
        color_scheme: str = "cn",
    ) -> None:
        """创建卡片。"""
        super().__init__(parent)
        self.setObjectName("Card")
        self._tokens = tokens
        self._icon_name = icon
        self._color_scheme = color_scheme if color_scheme in {"cn", "intl"} else "cn"
        self._last_positive: bool | None = None
        self._last_change_positive: bool | None = None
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
        self.value_row = value_row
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
        # 文本行锁定为自身高度：卡片空间不足时 Qt 会把 Preferred 策略的 QLabel
        # 压到 minimumSizeHint，导致同行卡片文字行高不一致而错位；固定高度后
        # 高度不足由尾部的迷你走势线/留白体现，各行位置在所有卡片间保持一致。
        for label in (
            self.title_label,
            self.change_label,
            self.value_label,
            self.unit_label,
            self.hint_label,
        ):
            label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        # 内容统一顶对齐：卡片额外高度由底部留白吸收（追加的迷你走势线等尾部控件
        # 放在留白之后），避免同行卡片因扩展控件不同导致标题/数值/说明行错位。
        layout.addStretch(1)

    def add_value_trailing(self, widget: QWidget, *, stretch: int = 1) -> None:
        """把附加控件（如迷你走势线）插到数值右侧。

        控件放在数值行的子布局中且不高于数值文本，不会改变卡片的最小高度，
        因此同行卡片的标题/数值/说明行位置保持不变。
        """
        index = self.value_row.indexOf(self.unit_label)
        self.value_row.insertWidget(
            index + 1 if index >= 0 else self.value_row.count(),
            widget,
            stretch,
            Qt.AlignmentFlag.AlignVCenter,
        )

    def set_color_scheme(self, scheme: str) -> None:
        """同步盘口配色约定（cn 红涨绿跌 / intl 绿涨红跌）。"""
        self._color_scheme = scheme if scheme in {"cn", "intl"} else "cn"
        self._sync_trends()

    def _trend_key(self, positive: bool | None) -> str:
        if positive is None:
            return ""
        if self._color_scheme == "intl":
            return "down" if positive else "up"
        return "up" if positive else "down"

    def _sync_trends(self) -> None:
        self.value_label.setProperty("trend", self._trend_key(self._last_positive))
        self._repolish(self.value_label)
        change_trend = (
            self._trend_key(self._last_change_positive)
            if self._last_change_positive is not None
            else "flat"
        )
        self.change_label.setProperty("trend", change_trend)
        self._repolish(self.change_label)

    def _apply_icon(self) -> None:
        """按当前主题着色图标（Linear/Stripe 极简中性单色图标）。"""
        icon = make_icon(self._icon_name, self._tokens.muted, size=15)
        self.icon_label.setPixmap(icon.pixmap(QSize(15, 15), 2.0))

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
        self._last_positive = positive
        self._last_change_positive = change_positive

        self.change_label.setText(change)
        self.change_label.setVisible(bool(change))
        self._sync_trends()

    @staticmethod
    def _repolish(widget: QLabel) -> None:
        """刷新动态属性样式。"""
        style = widget.style()
        if style is not None:
            style.unpolish(widget)
            style.polish(widget)


__all__ = ["KpiCard"]
