"""交易所对接与账户配置对话框。"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from astra_trade.apps.desktop.theme.tokens import LIGHT_TOKENS, ThemeTokens
from astra_trade.apps.desktop.viewmodels.formatting import decimal_text
from astra_trade.apps.desktop.viewmodels.labels import ACCOUNT_TYPE, MARGIN_MODE, POSITION_MODE
from astra_trade.apps.desktop.widgets.collapsible_card import CollapsibleCard
from astra_trade.apps.desktop.widgets.combo import (
    ComboBox,
    current_value,
    fill_mapping,
    set_value,
)
from astra_trade.apps.desktop.widgets.forms import (
    Field,
    FieldGrid,
    ToggleSwitch,
    dialog_buttons,
    dialog_header,
    money_decimals,
    style_form,
    yes_no_combo,
)
from astra_trade.apps.desktop.widgets.tag_input import TagInput
from astra_trade.libs.common.symbols import DEFAULT_EXCHANGE_SYMBOLS, normalize_symbol

# 本期只开放合约账户，其余类型留作后续扩展。
ACCOUNT_TYPE_OPTIONS: tuple[tuple[str, str], ...] = (("futures", "合约账户"),)


class ExchangeDialog(QDialog):
    """新增或编辑交易所对接（一个 UID 及其凭证）。"""

    def __init__(
        self,
        parent: QWidget | None = None,
        exchange: dict[str, Any] | None = None,
        *,
        tokens: ThemeTokens | None = None,
    ) -> None:
        """创建对话框。"""
        super().__init__(parent)
        self._tokens = tokens or LIGHT_TOKENS
        self._exchange = exchange or {}
        editing = bool(exchange)
        self.setWindowTitle("编辑交易所" if editing else "新增交易所")
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)
        dialog_header(
            layout,
            "编辑交易所" if editing else "新增交易所",
            "当前版本仅支持 HTX（火币网）；编号由系统自动生成且不可修改，"
            "API 凭证加密保存；带红色星号的为必填项，灰色星号表示当前可不填。",
            self,
        )

        self.exchange_code = ComboBox(self)
        self.exchange_code.addItem("HTX（火币网）", "htx")
        # 交易所编码由系统固定，当前版本只支持 HTX，不允许用户修改。
        self.exchange_code.setEnabled(False)
        self.exchange_code.setToolTip("当前版本仅支持 HTX（火币网），编码不可修改")
        self.exchange_no = QLineEdit(self)
        self.exchange_no.setReadOnly(True)
        self.exchange_no.setPlaceholderText("保存后自动生成")
        # 编号由系统生成且不放入弹窗布局，必须隐藏并禁用焦点，避免浮在左上角遮挡标题。
        self.exchange_no.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.exchange_no.hide()
        self.exchange_name = QLineEdit(self)
        self.exchange_name.setPlaceholderText("留空自动生成，例如 HTX htx-1")
        self.rest_host = QLineEdit(self)
        self.rest_host.hide()
        self.request_timeout_seconds = QDoubleSpinBox(self)
        self.request_timeout_seconds.setRange(1.0, 120.0)
        self.request_timeout_seconds.setDecimals(1)
        self.request_timeout_seconds.setValue(10.0)
        self.rate_limit_enabled = QCheckBox("启用本地限频", self)
        self.rate_limit_enabled.setChecked(True)
        self.read_rate_limit = QSpinBox(self)
        self.read_rate_limit.setRange(1, 10000)
        self.read_rate_limit.setValue(72)
        self.trade_rate_limit = QSpinBox(self)
        self.trade_rate_limit.setRange(1, 10000)
        self.trade_rate_limit.setValue(72)
        self.public_rate_limit = QSpinBox(self)
        self.public_rate_limit.setRange(1, 10000)
        self.public_rate_limit.setValue(240)
        self.rate_limit_period_seconds = QDoubleSpinBox(self)
        self.rate_limit_period_seconds.setRange(0.5, 60.0)
        self.rate_limit_period_seconds.setDecimals(1)
        self.rate_limit_period_seconds.setValue(3.0)
        self.max_retries = QSpinBox(self)
        self.max_retries.setRange(0, 10)
        self.max_retries.setValue(2)
        self.retry_backoff_seconds = QDoubleSpinBox(self)
        self.retry_backoff_seconds.setRange(0.0, 30.0)
        self.retry_backoff_seconds.setDecimals(1)
        self.retry_backoff_seconds.setValue(0.5)
        self.enabled = ToggleSwitch(self._tokens, self)
        self.enabled.setChecked(True)
        self.demo = yes_no_combo(self)
        self.is_default = yes_no_combo(self)
        self.api_key = QLineEdit(self)
        self.api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_secret = QLineEdit(self)
        self.api_secret.setEchoMode(QLineEdit.EchoMode.Password)
        self._key_hint = (
            "留空表示保持现有 Key"
            if exchange and exchange.get("has_credentials")
            else "凭证将加密保存到 SQLite（模拟盘可不填）"
        )
        self.api_key.setPlaceholderText(self._key_hint)
        self.api_secret.setPlaceholderText(self._key_hint)

        info_grid = FieldGrid(columns=2, parent=self, spacing=14)
        info_grid.add(Field("交易所", self.exchange_code, width=0, parent=self))
        info_grid.add(Field("名称", self.exchange_name, width=0, parent=self))
        layout.addWidget(info_grid)

        mode_grid = FieldGrid(columns=2, parent=self, spacing=14)
        mode_grid.add(Field("模拟盘（使用本地虚拟资金）", self.demo, width=0, parent=self))
        mode_grid.add(Field("设为默认交易所", self.is_default, width=0, parent=self))
        layout.addWidget(mode_grid)

        copy_key = QPushButton("复制", self)
        copy_key.setCursor(Qt.CursorShape.PointingHandCursor)
        copy_key.clicked.connect(self._copy_key)
        self.copy_key_button = copy_key
        self.key_toggle = QPushButton("显示", self)
        self.key_toggle.setCheckable(True)
        self.key_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.key_toggle.toggled.connect(self._toggle_key_visible)
        key_row = QWidget(self)
        key_layout = QHBoxLayout(key_row)
        key_layout.setContentsMargins(0, 0, 0, 0)
        key_layout.setSpacing(6)
        key_layout.addWidget(self.api_key, 1)
        key_layout.addWidget(copy_key)
        secret_row = QWidget(self)
        secret_layout = QHBoxLayout(secret_row)
        secret_layout.setContentsMargins(0, 0, 0, 0)
        secret_layout.setSpacing(6)
        secret_layout.addWidget(self.api_secret, 1)
        secret_layout.addWidget(self.key_toggle)
        key_grid = FieldGrid(columns=2, parent=self, spacing=14)
        key_field = Field("API Key", key_row, width=0, required=True, parent=self)
        secret_field = Field("API Secret", secret_row, width=0, required=True, parent=self)
        self.api_key_label = key_field.label
        self.api_secret_label = secret_field.label
        key_grid.add(key_field)
        key_grid.add(secret_field)
        layout.addWidget(key_grid)

        self.demo_mode_hint = QLabel(
            "当前为模拟盘模式，余额取自本地虚拟资金，无需配置真实 API 密钥",
            self,
        )
        self.demo_mode_hint.setObjectName("Muted")
        self.demo_mode_hint.setWordWrap(True)
        self.demo_mode_hint.hide()
        layout.addWidget(self.demo_mode_hint)

        self.symbol_input = QLineEdit(self)
        self.symbol_input.setPlaceholderText("输入合约代码，如 BTC-USDT")
        self.symbol_input.setClearButtonEnabled(True)
        self.symbol_input.returnPressed.connect(lambda: self._add_symbol(self.symbol_input.text()))
        add_symbol = QPushButton("添加", self)
        add_symbol.setCursor(Qt.CursorShape.PointingHandCursor)
        add_symbol.clicked.connect(lambda: self._add_symbol(self.symbol_input.text()))
        self.symbol_tags = TagInput(self, empty_text="暂无交易对，请添加", max_height=68)
        self.symbol_hint = QLabel(
            "至少保留一个交易对；保存后 Agent、市场与策略统一使用。",
            self,
        )
        self.symbol_hint.setObjectName("Muted")
        self.symbol_hint.setWordWrap(True)
        symbol_editor = QWidget(self)
        symbol_layout = QVBoxLayout(symbol_editor)
        symbol_layout.setContentsMargins(0, 0, 0, 0)
        symbol_layout.setSpacing(6)
        symbol_layout.addWidget(self.symbol_tags)
        symbol_row = QHBoxLayout()
        symbol_row.setContentsMargins(0, 0, 0, 0)
        symbol_row.setSpacing(6)
        symbol_row.addWidget(self.symbol_input, 1)
        symbol_row.addWidget(add_symbol)
        symbol_layout.addLayout(symbol_row)
        symbol_layout.addWidget(self.symbol_hint)
        layout.addWidget(Field("交易对管理", symbol_editor, width=0, parent=self))

        # 高级限频与重试：默认折叠，与交易所配置卡一致。
        self.advanced_card = CollapsibleCard("高级限频与重试", self)
        rate_grid = FieldGrid(columns=4, parent=self.advanced_card, spacing=12)
        rate_grid.add(
            Field(
                "请求超时",
                self.request_timeout_seconds,
                unit="秒",
                width=0,
                parent=self.advanced_card,
            )
        )
        rate_grid.add(Field("读限频", self.read_rate_limit, width=0, parent=self.advanced_card))
        rate_grid.add(Field("交易限频", self.trade_rate_limit, width=0, parent=self.advanced_card))
        rate_grid.add(Field("公共限频", self.public_rate_limit, width=0, parent=self.advanced_card))
        rate_grid.add(
            Field(
                "限频周期",
                self.rate_limit_period_seconds,
                unit="秒",
                width=0,
                parent=self.advanced_card,
            )
        )
        rate_grid.add(Field("最大重试", self.max_retries, width=0, parent=self.advanced_card))
        rate_grid.add(
            Field(
                "重试退避",
                self.retry_backoff_seconds,
                unit="秒",
                width=0,
                parent=self.advanced_card,
            )
        )
        rate_grid.add(
            Field("本地限频", self.rate_limit_enabled, width=0, parent=self.advanced_card)
        )
        self.advanced_card.add_widget(rate_grid)
        self.advanced_card.set_expanded(False, animated=False)
        layout.addWidget(self.advanced_card)

        enabled_row = QWidget(self)
        enabled_layout = QHBoxLayout(enabled_row)
        enabled_layout.setContentsMargins(0, 0, 0, 0)
        enabled_layout.setSpacing(8)
        enabled_label = QLabel("启用", enabled_row)
        enabled_label.setObjectName("FieldLabel")
        enabled_layout.addWidget(enabled_label)
        enabled_layout.addWidget(self.enabled)
        enabled_layout.addStretch(1)
        layout.addWidget(enabled_row)

        self.demo.currentIndexChanged.connect(self._on_demo_changed)

        dialog_buttons(
            layout,
            accept_text="保存",
            on_accept=self.accept,
            on_reject=self.reject,
            parent=self,
        )

        if editing:
            set_value(self.exchange_code, str(exchange.get("exchange_code") or "htx"))
            self.exchange_no.setText(str(exchange.get("exchange_no") or ""))
            self.exchange_name.setText(str(exchange.get("exchange_name") or ""))
            self.rest_host.setText(str(exchange.get("rest_host") or ""))
            self.request_timeout_seconds.setValue(
                float(exchange.get("request_timeout_seconds") or 10.0)
            )
            self.rate_limit_enabled.setChecked(bool(exchange.get("rate_limit_enabled", True)))
            self.read_rate_limit.setValue(int(exchange.get("read_rate_limit") or 72))
            self.trade_rate_limit.setValue(int(exchange.get("trade_rate_limit") or 72))
            self.public_rate_limit.setValue(int(exchange.get("public_rate_limit") or 240))
            self.rate_limit_period_seconds.setValue(
                float(exchange.get("rate_limit_period_seconds") or 3.0)
            )
            self.max_retries.setValue(int(exchange.get("max_retries") or 2))
            self.retry_backoff_seconds.setValue(float(exchange.get("retry_backoff_seconds") or 0.5))
            self.enabled.setChecked(bool(exchange.get("enabled", True)))
            self.demo.setCurrentIndex(1 if exchange.get("demo") else 0)
            self.is_default.setCurrentIndex(1 if exchange.get("is_default") else 0)
            symbols = exchange.get("symbols")
            self.symbol_tags.set_values(
                [str(item) for item in symbols] if isinstance(symbols, list) else []
            )
        else:
            set_value(self.exchange_code, "htx")
            self.symbol_tags.set_values(DEFAULT_EXCHANGE_SYMBOLS)
        self._sync_field_marks(bool(self.demo.currentData()))

    def _on_demo_changed(self, _index: int) -> None:
        """模拟盘下拉变化后同步凭证字段。"""
        self._sync_field_marks(bool(self.demo.currentData()))

    def _sync_field_marks(self, demo: bool) -> None:
        """模拟盘不强制凭证：星号置灰、输入框与按钮禁用并显示提示。"""
        self.api_key_label.set_required(not demo)
        self.api_secret_label.set_required(not demo)
        for widget in (
            self.api_key,
            self.api_secret,
            self.copy_key_button,
            self.key_toggle,
        ):
            widget.setEnabled(not demo)
        if demo:
            self.key_toggle.setChecked(False)
        self.demo_mode_hint.setVisible(demo)

    def _copy_key(self) -> None:
        """复制输入框中的 API Key。"""
        text = self.api_key.text().strip()
        if text:
            QGuiApplication.clipboard().setText(text)

    def _toggle_key_visible(self, visible: bool) -> None:
        """切换 API Secret 的显隐。"""
        self.api_secret.setEchoMode(
            QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
        )
        self.key_toggle.setText("隐藏" if visible else "显示")

    def _add_symbol(self, text: str) -> None:
        """添加一个可选交易对，自动大写并去重。"""
        try:
            symbol = normalize_symbol(text)
        except ValueError as exc:
            self.symbol_hint.setText(str(exc))
            return
        if symbol in self.symbol_tags.values():
            self.symbol_hint.setText(f"{symbol} 已在交易对列表中")
            self.symbol_input.clear()
            return
        self.symbol_tags.add_value(symbol)
        self.symbol_input.clear()
        self.symbol_input.setFocus()
        self.symbol_hint.setText(f"已添加 {symbol}，保存后生效")

    def payload(self) -> dict[str, Any]:
        """生成 API 请求体。"""
        payload: dict[str, Any] = {
            "exchange_code": current_value(self.exchange_code) or "htx",
            "exchange_name": self.exchange_name.text().strip(),
            "rest_host": str(self._exchange.get("rest_host") or ""),
            "request_timeout_seconds": self.request_timeout_seconds.value(),
            "rate_limit_enabled": self.rate_limit_enabled.isChecked(),
            "read_rate_limit": self.read_rate_limit.value(),
            "trade_rate_limit": self.trade_rate_limit.value(),
            "public_rate_limit": self.public_rate_limit.value(),
            "rate_limit_period_seconds": self.rate_limit_period_seconds.value(),
            "max_retries": self.max_retries.value(),
            "retry_backoff_seconds": self.retry_backoff_seconds.value(),
            "enabled": self.enabled.isChecked(),
            "is_default": bool(self.is_default.currentData()),
            "demo": bool(self.demo.currentData()),
            "symbols": self.symbol_tags.values() or list(DEFAULT_EXCHANGE_SYMBOLS),
            "extra": self._exchange.get("extra")
            if isinstance(self._exchange.get("extra"), dict)
            else {},
        }
        exchange_id = self._exchange.get("exchange_id")
        if exchange_id:
            payload["exchange_id"] = exchange_id
        api_key = self.api_key.text().strip()
        api_secret = self.api_secret.text().strip()
        if not self.demo.currentData():
            if api_key:
                payload["api_key"] = api_key
            if api_secret:
                payload["api_secret"] = api_secret
        return payload


class ExchangeAccountDialog(QDialog):
    """新增或编辑交易所下的资金账户。"""

    def __init__(
        self,
        parent: QWidget | None = None,
        account: dict[str, Any] | None = None,
        *,
        exchange_id: int = 0,
        demo: bool = False,
        tokens: ThemeTokens | None = None,
    ) -> None:
        """创建对话框。

        ``demo`` 表示所属交易所是否为模拟盘：模拟盘账户的余额取自本地虚拟资金，
        新建时可直接设置初始值，后续通过交易所页的「充入金额」追加。

        Args:
            parent: 父控件。
            account: 编辑时的账户数据；为空表示新建。
            exchange_id: 新建账户所属交易所 ID。
            demo: 所属交易所是否为模拟盘。
            tokens: 主题令牌，用于自绘开关配色。
        """
        super().__init__(parent)
        self._tokens = tokens or LIGHT_TOKENS
        self._account = account or {}
        self._exchange_id = exchange_id or int(self._account.get("exchange_id") or 0)
        editing = bool(account)
        self._demo = bool(self._account.get("demo", demo)) if editing else demo
        self.setWindowTitle("编辑账户" if editing else "新增账户")
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)
        dialog_header(
            layout,
            "编辑账户" if editing else "新增账户",
            "账户编码由系统按交易所编号与账户类型生成；"
            "保证金模式、持仓模式与交易开关属于账户级配置。",
            self,
        )
        form = QFormLayout()

        self.account_code = QLineEdit(self)
        self.account_code.setReadOnly(True)
        self.account_code.setPlaceholderText("保存后自动生成")
        # 自动生成的编码不参与键盘焦点，避免弹框一打开就聚焦到只读框。
        self.account_code.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.account_type = ComboBox(self)
        for value, label in ACCOUNT_TYPE_OPTIONS:
            self.account_type.addItem(label, value)
        self.account_name = QLineEdit(self)
        self.account_name.setPlaceholderText("留空自动生成")
        self.margin_mode = ComboBox(self)
        fill_mapping(self.margin_mode, MARGIN_MODE)
        self.position_mode = ComboBox(self)
        fill_mapping(self.position_mode, POSITION_MODE)
        self.demo_balance = QDoubleSpinBox(self)
        self.demo_balance.setRange(0.0, 1_000_000_000.0)
        self.demo_balance.setDecimals(8)
        self.demo_balance.setSingleStep(100.0)
        self.demo_balance.setValue(float(self._account.get("demo_balance") or 0.0))
        money_decimals(self.demo_balance)
        self.demo_balance.setSuffix(" USDT")
        # 开关与是否下拉和其他页面保持一致，不再使用老式方形复选框。
        self.allow_trading = yes_no_combo(self, bool(self._account.get("trading_enabled", False)))
        self.default_account = yes_no_combo(self, bool(self._account.get("is_default", False)))
        self.enabled = ToggleSwitch(self._tokens, self)
        self.enabled.setChecked(bool(self._account.get("enabled", True)))
        # 编辑模拟账户时用只读标签展示当前余额。
        self.demo_balance_label: QLabel | None = None

        form.addRow("账户编码", self.account_code)
        form.addRow("账户类型", self.account_type)
        form.addRow("账户名称", self.account_name)
        form.addRow("保证金模式", self.margin_mode)
        form.addRow("持仓模式", self.position_mode)
        if self._demo and not editing:
            form.addRow("初始模拟资金", self.demo_balance)
        elif self._demo:
            # 编辑态只读展示余额，追加资金走列表「充入金额」，避免误覆盖已充入金额。
            balance_label = QLabel(
                f"{decimal_text(self._account.get('demo_balance'))} USDT",
                self,
            )
            self.demo_balance_label = balance_label
            form.addRow("当前模拟资金", balance_label)
            self.demo_balance.hide()
        else:
            # 实盘账户没有虚拟资金：不在布局里的控件必须隐藏，否则会浮在弹框左上角。
            self.demo_balance.hide()
        form.addRow("允许交易", self.allow_trading)
        form.addRow("设为该交易所默认账户", self.default_account)
        form.addRow("启用", self.enabled)
        style_form(form)
        layout.addLayout(form)

        if self._demo:
            demo_hint = QLabel(
                "模拟交易所：账户余额取本地虚拟资金，可通过列表中的「充入金额」追加。",
                self,
            )
            demo_hint.setObjectName("Muted")
            demo_hint.setWordWrap(True)
            layout.addWidget(demo_hint)

        dialog_buttons(
            layout,
            accept_text="保存",
            on_accept=self.accept,
            on_reject=self.reject,
            parent=self,
        )

        if editing:
            self.account_code.setText(str(account.get("account_code") or ""))
            set_value(self.account_type, str(account.get("account_type") or "futures"))
            self.account_type.setEnabled(False)
            self.account_name.setText(str(account.get("account_name") or ""))
            set_value(self.margin_mode, str(account.get("margin_mode") or "cross"))
            set_value(self.position_mode, str(account.get("position_mode") or "single_side"))
        else:
            self.account_type.setCurrentIndex(0)

    def payload(self) -> dict[str, Any]:
        """生成 API 请求体。"""
        payload: dict[str, Any] = {
            "exchange_id": self._exchange_id,
            "account_type": current_value(self.account_type) or "futures",
            "account_name": self.account_name.text().strip(),
            "margin_mode": current_value(self.margin_mode) or "cross",
            "position_mode": current_value(self.position_mode) or "single_side",
            "enabled": self.enabled.isChecked(),
            "trading_enabled": bool(self.allow_trading.currentData()),
            "is_default": bool(self.default_account.currentData()),
            "extra": self._account.get("extra")
            if isinstance(self._account.get("extra"), dict)
            else {},
        }
        account_id = self._account.get("account_id")
        if account_id:
            payload["account_id"] = account_id
        elif self._demo:
            payload["demo_balance"] = self.demo_balance.value()
        return payload


class DepositDialog(QDialog):
    """给模拟账户充入本地虚拟资金。"""

    def __init__(
        self,
        account_name: str,
        balance: object,
        parent: QWidget | None = None,
    ) -> None:
        """创建对话框。

        Args:
            account_name: 账户展示名称。
            balance: 当前模拟资金。
            parent: 父控件。
        """
        super().__init__(parent)
        self.setWindowTitle("充入模拟资金")
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)
        dialog_header(
            layout,
            "充入模拟资金",
            f"为账户 {account_name} 追加本地虚拟资金；充入后立即计入可用保证金，不涉及真实资金。",
            self,
        )

        self.current_balance = QLabel(f"{decimal_text(balance)} USDT", self)
        self.amount = QDoubleSpinBox(self)
        self.amount.setRange(0.0, 1_000_000_000.0)
        self.amount.setSingleStep(100.0)
        self.amount.setValue(1000.0)
        self.amount.setSuffix(" USDT")
        money_decimals(self.amount)

        form = QFormLayout()
        form.addRow("当前模拟资金", self.current_balance)
        form.addRow("充入金额", self.amount)
        style_form(form)
        layout.addLayout(form)

        self.hint = QLabel("", self)
        self.hint.setObjectName("FieldError")
        self.hint.setWordWrap(True)
        self.hint.hide()
        layout.addWidget(self.hint)

        dialog_buttons(
            layout,
            accept_text="确定",
            on_accept=self._submit,
            on_reject=self.reject,
            parent=self,
        )

    def value(self) -> float:
        """充入金额（最多保留 8 位小数）。"""
        return round(self.amount.value(), 8)

    def _submit(self) -> None:
        """金额必须大于 0 才允许提交。"""
        if self.value() <= 0:
            self.hint.setText("充入金额必须大于 0")
            self.hint.show()
            return
        self.accept()


__all__ = [
    "ACCOUNT_TYPE",
    "ACCOUNT_TYPE_OPTIONS",
    "DepositDialog",
    "ExchangeAccountDialog",
    "ExchangeDialog",
]
