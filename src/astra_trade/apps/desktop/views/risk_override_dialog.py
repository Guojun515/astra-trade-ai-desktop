"""交易对风控覆盖编辑对话框。

只编辑「按交易对有意义」的字段：单笔/仓位名义上限、ATR 参数与止盈距离；
留空表示继承账户默认值。杠杆与开关类参数不属于本对话框。
"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from astra_trade.apps.desktop.theme.tokens import ThemeTokens
from astra_trade.apps.desktop.widgets.combo import ComboBox, current_value, fill_mapping, set_value
from astra_trade.apps.desktop.widgets.forms import dialog_buttons, dialog_header, style_form

_TAKE_PROFIT_OPTIONS = {"": "继承账户默认", "AGENT": "跟随 Agent", "MANUAL": "固定距离"}
_ATR_TIMEFRAME_OPTIONS = {"": "继承账户默认", "15m": "15m", "1h": "1h", "4h": "4h"}


class RiskOverrideDialog(QDialog):
    """新增或编辑某个交易对的风控覆盖。"""

    def __init__(
        self,
        symbols: list[str],
        default_config: dict[str, Any],
        tokens: ThemeTokens,
        parent: QWidget | None = None,
        *,
        symbol: str | None = None,
        override: dict[str, Any] | None = None,
    ) -> None:
        """创建对话框。

        Args:
            symbols: 可选交易对（来自当前交易所交易对配置）。
            default_config: 账户默认风控配置，用于占位提示。
            tokens: 主题令牌。
            parent: 父控件。
            symbol: 编辑时的交易对；新建时为空。
            override: 编辑时的已有覆盖值。
        """
        super().__init__(parent)
        self._tokens = tokens
        self._default = default_config if isinstance(default_config, dict) else {}
        self._override = override if isinstance(override, dict) else {}
        self.setWindowTitle("编辑交易对风控" if symbol else "新增交易对覆盖")
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)
        dialog_header(
            layout,
            "编辑交易对风控" if symbol else "新增交易对覆盖",
            "留空即继承账户默认；单笔上限不能大于仓位上限。杠杆与开关类参数仍按账户生效。",
            self,
        )
        form = QFormLayout()
        self.symbol = ComboBox(self)
        for item in symbols:
            self.symbol.addItem(item, item)
        if symbol and self.symbol.findData(symbol) < 0:
            self.symbol.addItem(symbol, symbol)
        if symbol:
            set_value(self.symbol, symbol)
            self.symbol.setEnabled(False)
        self.max_order_amount = self._line("单笔上限", "max_order_amount")
        self.max_position_amount = self._line("仓位上限", "max_position_amount")
        self.atr_timeframe = ComboBox(self)
        fill_mapping(self.atr_timeframe, _ATR_TIMEFRAME_OPTIONS)
        self.atr_period = self._line("ATR 根数", "atr_period")
        self.atr_multiplier = self._line("ATR 倍数", "atr_multiplier")
        self.take_profit_mode = ComboBox(self)
        fill_mapping(self.take_profit_mode, _TAKE_PROFIT_OPTIONS)
        self.take_profit = self._line("止盈距离", "take_profit")
        form.addRow("交易对", self.symbol)
        form.addRow("单笔上限 (USDT)", self.max_order_amount)
        form.addRow("仓位上限 (USDT)", self.max_position_amount)
        form.addRow("ATR 周期", self.atr_timeframe)
        form.addRow("ATR 根数", self.atr_period)
        form.addRow("ATR 倍数", self.atr_multiplier)
        form.addRow("止盈模式", self.take_profit_mode)
        form.addRow("止盈距离 (USDT)", self.take_profit)
        style_form(form)
        layout.addLayout(form)
        self.hint = QLabel("", self)
        self.hint.setObjectName("FieldError")
        self.hint.setWordWrap(True)
        self.hint.hide()
        layout.addWidget(self.hint)
        self.take_profit_mode.currentIndexChanged.connect(self._sync_take_profit)
        self._fill()
        self._sync_take_profit()
        dialog_buttons(
            layout,
            accept_text="保存",
            on_accept=self.accept,
            on_reject=self.reject,
            parent=self,
        )

    def value(self) -> dict[str, Any]:
        """生成保存请求；空字符串表示继承账户默认。"""
        manual = current_value(self.take_profit_mode) == "MANUAL"
        return {
            "max_order_amount": self.max_order_amount.text().strip(),
            "max_position_amount": self.max_position_amount.text().strip(),
            "atr_timeframe": current_value(self.atr_timeframe),
            "atr_period": self.atr_period.text().strip(),
            "atr_multiplier": self.atr_multiplier.text().strip(),
            "take_profit_mode": current_value(self.take_profit_mode),
            "take_profit": self.take_profit.text().strip() if manual else "",
        }

    def selected_symbol(self) -> str:
        """当前交易对。"""
        return str(current_value(self.symbol) or "").strip().upper()

    # ------------------------------------------------------------------ 内部
    def _line(self, label: str, key: str) -> QLineEdit:
        """创建带继承占位提示的输入框。"""
        edit = QLineEdit(self)
        inherited = self._default.get(key)
        edit.setPlaceholderText(
            f"继承 {inherited}" if inherited not in (None, "") else "继承账户默认"
        )
        edit.setToolTip(label)
        return edit

    def _fill(self) -> None:
        """编辑时回填已有覆盖值。"""
        for key, edit in (
            ("max_order_amount", self.max_order_amount),
            ("max_position_amount", self.max_position_amount),
            ("atr_period", self.atr_period),
            ("atr_multiplier", self.atr_multiplier),
            ("take_profit", self.take_profit),
        ):
            value = self._override.get(key)
            if value is not None:
                edit.setText(str(value))
        for key, combo in (
            ("atr_timeframe", self.atr_timeframe),
            ("take_profit_mode", self.take_profit_mode),
        ):
            value = self._override.get(key)
            if value:
                set_value(combo, str(value))

    def _sync_take_profit(self) -> None:
        """固定距离模式下才允许填写止盈距离。"""
        manual = current_value(self.take_profit_mode) == "MANUAL"
        self.take_profit.setEnabled(manual)
        if not manual:
            self.take_profit.clear()


__all__ = ["RiskOverrideDialog"]
