"""交易所管理页面：左侧交易所列表 + 右侧对接配置卡与下属账户。"""

from __future__ import annotations

from typing import Any

import shiboken6
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from astra_trade.common.utils.symbols import normalize_symbol, normalize_symbols
from astra_trade.common.utils.time import utc_now_ms
from astra_trade.desktop.api.api_client import SupervisorApiClient
from astra_trade.desktop.components.common.collapsible_card import CollapsibleCard
from astra_trade.desktop.components.common.confirm_dialog import confirm, error
from astra_trade.desktop.components.common.empty_state import EmptyStateWidget
from astra_trade.desktop.components.common.forms import (
    Field,
    FieldGrid,
    ToggleSwitch,
    dialog_header,
    style_form,
    yes_no_combo,
)
from astra_trade.desktop.components.common.inline_actions import InlineAction, InlineActionsCell
from astra_trade.desktop.components.common.loading import LoadingButton, LoadingOverlay
from astra_trade.desktop.components.common.master_list import MasterListItem
from astra_trade.desktop.components.common.panel import Panel
from astra_trade.desktop.components.common.status_badge import StatusBadge
from astra_trade.desktop.components.common.structured_row_card import RowColumn, StructuredRowCard
from astra_trade.desktop.components.common.tag_input import TagInput
from astra_trade.desktop.components.common.toast import show_toast
from astra_trade.desktop.components.common.underline_tabs import UnderlineTabs
from astra_trade.desktop.stores.context import DesktopContext
from astra_trade.desktop.styles.icons import make_icon
from astra_trade.desktop.utils.formatting import decimal_text
from astra_trade.desktop.utils.labels import ACCOUNT_TYPE, MARGIN_MODE, POSITION_MODE
from astra_trade.desktop.views.base import BasePage
from astra_trade.desktop.views.config.exchange.account_leverage_dialog import AccountLeverageDialog
from astra_trade.desktop.views.config.exchange.cash_flow_dialog import CashFlowDialog
from astra_trade.desktop.views.config.exchange.exchange_account_dialog import (
    DepositDialog,
    ExchangeAccountDialog,
    ExchangeDialog,
)

# 页面每 10 秒自动刷新一次，有未保存修改时必须给出明确提示。
_UNSAVED_HINT = "有未保存的修改：自动刷新不会覆盖配置卡，点「保存配置」生效，或切换交易所放弃。"


def _extra_of(item: dict[str, Any]) -> dict[str, Any]:
    """读取扩展字段。"""
    extra = item.get("extra")
    return extra if isinstance(extra, dict) else {}


def _connection_status(item: dict[str, Any]) -> tuple[str, str]:
    """把对接配置转换为连接状态徽章。"""
    if item.get("demo"):
        return "模拟盘", "info"
    if not item.get("enabled", True):
        return "未启用", "neutral"
    if not item.get("has_credentials"):
        return "未配置密钥", "warning"
    return "已连接", "success"


def _mode_text(item: dict[str, Any]) -> str:
    """展示保证金 / 持仓模式摘要。"""
    margin = MARGIN_MODE.get(str(item.get("margin_mode") or "cross"), "全仓")
    position = POSITION_MODE.get(str(item.get("position_mode") or "single_side"), "单向持仓")
    return f"{margin} · {position}"


def _exchange_title(item: dict[str, Any]) -> str:
    """交易所展示名称。"""
    name = str(item.get("exchange_name") or "").strip()
    return name or str(item.get("exchange_no") or "")


def _test_result_text(data: dict[str, Any]) -> str:
    """连接测试成功提示：金额统一格式化，不直接展示数据库精度。"""
    return (
        f"连接成功：权益 {decimal_text(data.get('equity'))} USDT，"
        f"可用 {decimal_text(data.get('available'))} USDT"
    )


def _leverage_sync_result(result: dict[str, Any]) -> tuple[str, str]:
    """汇总杠杆下发结果，返回提示文案与色调。"""
    raw_items = result.get("items")
    items = raw_items if isinstance(raw_items, list) else []
    counts = {"synced": 0, "skipped": 0, "failed": 0}
    for item in items:
        if not isinstance(item, dict):
            continue
        status = str(item.get("status") or "")
        if status in counts:
            counts[status] += 1
    text = f"杠杆已下发：成功 {counts['synced']}，跳过 {counts['skipped']}，失败 {counts['failed']}"
    level = "warning" if counts["failed"] or counts["skipped"] else "success"
    return text, level


class BalanceDialog(QDialog):
    """展示当前运行账户的实时权益与保证金。"""

    def __init__(
        self,
        title: str,
        data: dict[str, Any] | None,
        error_text: str = "",
        parent: QWidget | None = None,
    ) -> None:
        """创建余额对话框。"""
        super().__init__(parent)
        self.setWindowTitle(f"账户余额 · {title}")
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        dialog_header(layout, f"账户余额 · {title}", "实时权益与可用保证金。", self)
        form = QFormLayout()
        if data:
            values = (
                ("币种", str(data.get("currency") or "USDT")),
                ("权益", decimal_text(data.get("equity"))),
                ("可用", decimal_text(data.get("available"))),
                ("保证金", decimal_text(data.get("margin"))),
                ("未实现盈亏", decimal_text(data.get("unrealized_pnl"))),
            )
            for label, value in values:
                form.addRow(label, QLabel(value, self))
        else:
            form.addRow(QLabel(error_text or "暂时无法读取余额", self))
        style_form(form)
        layout.addLayout(form)
        close = QPushButton("关闭", self)
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close)
        layout.addLayout(row)


class ExchangePage(BasePage):
    """交易所列表、对接配置卡与下属账户管理。

    Note:
        ``account_scoped = False``：本页是全局配置，页头不跟随顶部账户联动；
        但账户行的「切换」动作会通过 ``account_switch_requested`` 回到主窗口，
        走统一的确认 + 重载 Worker 流程。
    """

    account_scoped = False
    account_switch_requested = Signal(int)
    accounts_changed = Signal()

    def __init__(self, context: DesktopContext, parent: QWidget | None = None) -> None:
        """创建页面。"""
        super().__init__(
            "交易所配置",
            "全局配置：左侧选择交易所对接；右侧通过页签切换下属账户与连接配置。"
            "模拟交易所的账户可充入本地虚拟资金。",
            context,
            parent,
        )
        self._exchanges: list[dict[str, Any]] = []
        self._accounts: list[dict[str, Any]] = []
        self._balance: dict[str, Any] = {}
        self._selected = 0
        # 配置卡存在未保存修改；自动刷新不得回填表单。
        self._dirty = False
        # 正在把后台数据写回表单，期间控件信号不算用户编辑。
        self._applying = False
        # 最近一次保存时刻；早于它发起的响应可能带着旧配置，直接丢弃表单回填。
        self._saved_at_ms = 0
        self._busy_count = 0
        self._rows: dict[int, MasterListItem] = {}
        tokens = context.theme.tokens

        refresh = LoadingButton("刷新", self, color=tokens.muted)
        refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        refresh.setIcon(make_icon("refresh", tokens.muted, size=15))
        refresh.setIconSize(QSize(15, 15))
        refresh.clicked.connect(self._refresh_with_loading)
        self.refresh_button = refresh
        add_exchange = QPushButton("新增交易所", self)
        add_exchange.setObjectName("Primary")
        add_exchange.setCursor(Qt.CursorShape.PointingHandCursor)
        add_exchange.setIcon(make_icon("plus", tokens.on_accent, size=15))
        add_exchange.setIconSize(QSize(15, 15))
        add_exchange.clicked.connect(self.add_exchange)
        self.add_header_action(refresh)
        self.add_header_action(add_exchange)

        # 左侧列表 --------------------------------------------------------
        self.list_panel = Panel("交易所列表", "点击切换交易所", self)
        self.list_panel.setFixedWidth(270)
        scroll = QScrollArea(self.list_panel)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        list_content = QWidget(scroll)
        list_content.setObjectName("MarketListContent")
        self._list_layout = QVBoxLayout(list_content)
        self._list_layout.setContentsMargins(4, 2, 4, 2)
        self._list_layout.setSpacing(2)
        self._list_layout.addStretch(1)
        scroll.setWidget(list_content)
        self.list_panel.add_widget(scroll, 1)

        # 右侧：对接配置卡 ------------------------------------------------
        self.config_card = CollapsibleCard("交易所配置", self)
        self.config_badge = StatusBadge("", "neutral", self.config_card)
        self.config_card.add_summary_widget(self.config_badge)
        test_button = LoadingButton("测试连接", self.config_card, color=tokens.accent)
        test_button.setCursor(Qt.CursorShape.PointingHandCursor)
        test_button.clicked.connect(self.test_connection)
        self.test_button = test_button
        self.config_delete = QPushButton("删除", self.config_card)
        self.config_delete.setObjectName("Ghost")
        self.config_delete.setProperty("tone", "danger")
        self.config_delete.setCursor(Qt.CursorShape.PointingHandCursor)
        self.config_delete.clicked.connect(self.delete_current)
        self.config_card.add_header_action(self.config_delete)
        self.config_card.add_header_action(test_button)

        self.exchange_no = QLineEdit(self.config_card)
        self.exchange_no.setReadOnly(True)
        self.exchange_no.setPlaceholderText("保存后自动生成")
        self.exchange_no.setToolTip("交易所编号由系统自动生成，不可修改")
        self.exchange_name = QLineEdit(self.config_card)
        self.exchange_name.setPlaceholderText("留空自动生成，例如 HTX htx-1")
        self.api_key = QLineEdit(self.config_card)
        self.api_key.setPlaceholderText("未配置，粘贴后保存")
        copy_key = QPushButton("复制", self.config_card)
        copy_key.setCursor(Qt.CursorShape.PointingHandCursor)
        copy_key.setToolTip("复制输入框中的 API Key")
        copy_key.clicked.connect(self._copy_api_key)
        self.copy_key_button = copy_key
        self.api_secret = QLineEdit(self.config_card)
        self.api_secret.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_secret.setPlaceholderText("未配置，粘贴后保存")
        self.secret_toggle = QPushButton("显示", self.config_card)
        self.secret_toggle.setCheckable(True)
        self.secret_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.secret_toggle.toggled.connect(self._toggle_secret_visible)

        key_row = QWidget(self.config_card)
        key_layout = QHBoxLayout(key_row)
        key_layout.setContentsMargins(0, 0, 0, 0)
        key_layout.setSpacing(6)
        key_layout.addWidget(self.api_key, 1)
        key_layout.addWidget(copy_key)
        secret_row = QWidget(self.config_card)
        secret_layout = QHBoxLayout(secret_row)
        secret_layout.setContentsMargins(0, 0, 0, 0)
        secret_layout.setSpacing(6)
        secret_layout.addWidget(self.api_secret, 1)
        secret_layout.addWidget(self.secret_toggle)

        # 第一行：交易所编号 + 名称。
        info_grid = FieldGrid(columns=2, parent=self.config_card, spacing=14)
        info_grid.add(Field("交易所编号", self.exchange_no, width=0, parent=self.config_card))
        info_grid.add(Field("名称", self.exchange_name, width=0, parent=self.config_card))
        self.config_card.add_widget(info_grid)

        # 第二行：模拟盘 + 设为默认交易所（下拉选择）。
        mode_grid = FieldGrid(columns=2, parent=self.config_card, spacing=14)
        self.demo = yes_no_combo(self.config_card)
        self.is_default = yes_no_combo(self.config_card)
        mode_grid.add(
            Field(
                "模拟盘（使用本地虚拟资金）",
                self.demo,
                width=0,
                parent=self.config_card,
            )
        )
        mode_grid.add(Field("设为默认交易所", self.is_default, width=0, parent=self.config_card))
        self.config_card.add_widget(mode_grid)

        # 第三行：API 密钥 2 列网格，模拟盘时自动禁用。
        key_grid = FieldGrid(columns=2, parent=self.config_card, spacing=14)
        key_field = Field("API Key", key_row, width=0, required=True, parent=self.config_card)
        secret_field = Field(
            "API Secret", secret_row, width=0, required=True, parent=self.config_card
        )
        # 必填星号由 Field 内部的 FormLabel 提供；模拟盘时置灰。
        self.api_key_label = key_field.label
        self.api_secret_label = secret_field.label
        key_grid.add(key_field)
        key_grid.add(secret_field)
        self.config_card.add_widget(key_grid)

        self.demo_mode_hint = QLabel(
            "当前为模拟盘模式，余额取自本地虚拟资金，无需配置真实 API 密钥",
            self.config_card,
        )
        self.demo_mode_hint.setObjectName("Muted")
        self.demo_mode_hint.setWordWrap(True)
        self.demo_mode_hint.hide()
        self.config_card.add_widget(self.demo_mode_hint)

        # 交易对管理：紧凑胶囊标签区，不再使用占高的大列表。
        self.symbol_input = QLineEdit(self.config_card)
        self.symbol_input.setPlaceholderText("输入合约代码，如 BTC-USDT")
        self.symbol_input.setClearButtonEnabled(True)
        self.symbol_input.returnPressed.connect(lambda: self._add_symbol(self.symbol_input.text()))
        add_symbol = QPushButton("添加", self.config_card)
        add_symbol.setCursor(Qt.CursorShape.PointingHandCursor)
        add_symbol.clicked.connect(lambda: self._add_symbol(self.symbol_input.text()))
        self.symbol_tags = TagInput(
            self.config_card, empty_text="暂无交易对，请添加", max_height=68
        )
        self.symbol_tags.setToolTip("Agent、行情中心与策略表单仅展示这里配置的交易对")
        self.symbol_tags.changed.connect(self._on_symbol_changed)
        symbol_editor = QWidget(self.config_card)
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
        self.symbol_hint = QLabel(
            "至少保留一个交易对；保存后 Agent、市场和策略统一使用。", self.config_card
        )
        self.symbol_hint.setObjectName("Muted")
        self.symbol_hint.setWordWrap(True)
        symbol_layout.addWidget(self.symbol_hint)
        self.config_card.add_widget(
            Field("交易对管理", symbol_editor, width=0, parent=self.config_card)
        )

        # 高级限频与重试：默认折叠，展开后 4 列两行排完。
        self.advanced_card = CollapsibleCard("高级限频与重试", self.config_card)
        self.request_timeout_seconds = QDoubleSpinBox(self.advanced_card)
        self.request_timeout_seconds.setRange(1.0, 120.0)
        self.request_timeout_seconds.setDecimals(1)
        self.request_timeout_seconds.setValue(10.0)
        self.rate_limit_enabled = QCheckBox("启用本地限频", self.advanced_card)
        self.rate_limit_enabled.setChecked(True)
        self.read_rate_limit = QSpinBox(self.advanced_card)
        self.read_rate_limit.setRange(1, 10000)
        self.read_rate_limit.setValue(72)
        self.trade_rate_limit = QSpinBox(self.advanced_card)
        self.trade_rate_limit.setRange(1, 10000)
        self.trade_rate_limit.setValue(72)
        self.public_rate_limit = QSpinBox(self.advanced_card)
        self.public_rate_limit.setRange(1, 10000)
        self.public_rate_limit.setValue(240)
        self.rate_limit_period_seconds = QDoubleSpinBox(self.advanced_card)
        self.rate_limit_period_seconds.setRange(0.5, 60.0)
        self.rate_limit_period_seconds.setDecimals(1)
        self.rate_limit_period_seconds.setValue(3.0)
        self.max_retries = QSpinBox(self.advanced_card)
        self.max_retries.setRange(0, 10)
        self.max_retries.setValue(2)
        self.retry_backoff_seconds = QDoubleSpinBox(self.advanced_card)
        self.retry_backoff_seconds.setRange(0.0, 30.0)
        self.retry_backoff_seconds.setDecimals(1)
        self.retry_backoff_seconds.setValue(0.5)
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
        self.config_card.add_widget(self.advanced_card)

        # 最后一行：启用开关（与其它页面的 Toggle 保持一致）。
        enabled_row = QWidget(self.config_card)
        enabled_layout = QHBoxLayout(enabled_row)
        enabled_layout.setContentsMargins(0, 0, 0, 0)
        enabled_layout.setSpacing(8)
        enabled_label = QLabel("启用", enabled_row)
        enabled_label.setObjectName("FieldLabel")
        self.enabled = ToggleSwitch(tokens, enabled_row)
        self.enabled.setChecked(True)
        enabled_layout.addWidget(enabled_label)
        enabled_layout.addWidget(self.enabled)
        enabled_layout.addStretch(1)
        self.config_card.add_widget(enabled_row)

        footer = QHBoxLayout()
        self.config_hint = QLabel("", self.config_card)
        self.config_hint.setObjectName("Muted")
        save_button = LoadingButton("保存配置", self.config_card)
        save_button.setObjectName("Primary")
        save_button.setCursor(Qt.CursorShape.PointingHandCursor)
        save_button.clicked.connect(self.save_config)
        self.save_button = save_button
        footer.addWidget(self.config_hint, 1)
        footer.addWidget(save_button)
        self.config_card.add_layout(footer)
        self.demo.currentIndexChanged.connect(self._on_demo_changed)
        context.theme.add_listener(self._apply_theme)
        # 配置卡默认收起，展开后可直接编辑。
        self.config_card.set_expanded(False, animated=False)
        self._connect_dirty_signals()

        # 右侧：下属账户 --------------------------------------------------
        self.accounts_panel = Panel(
            "下属账户",
            "保证金模式、持仓模式与交易开关属于账户级配置；模拟交易所的账户可充入模拟资金",
            self,
        )
        add_account = QPushButton("+ 新增账户", self.accounts_panel)
        add_account.setCursor(Qt.CursorShape.PointingHandCursor)
        add_account.clicked.connect(self.add_account)
        self.accounts_panel.add_header_action(add_account)

        self._account_cards: dict[int, StructuredRowCard] = {}
        self.accounts_scroll = QScrollArea(self.accounts_panel)
        self.accounts_scroll.setWidgetResizable(True)
        self.accounts_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.accounts_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        accounts_content = QWidget(self.accounts_scroll)
        accounts_content.setObjectName("AccountListContent")
        self._account_list_layout = QVBoxLayout(accounts_content)
        self._account_list_layout.setContentsMargins(0, 0, 0, 0)
        self._account_list_layout.setSpacing(0)
        self._account_rows = QVBoxLayout()
        self._account_rows.setContentsMargins(0, 0, 0, 0)
        self._account_rows.setSpacing(8)
        self._account_list_layout.addLayout(self._account_rows)
        self._account_list_layout.addStretch(1)
        self.account_empty = EmptyStateWidget(
            "暂无下属账户",
            "为当前交易所添加第一个账户",
            accounts_content,
            action_text="+ 新增账户",
        )
        self.account_empty.action_clicked.connect(self.add_account)
        self.account_empty.hide()
        self._account_list_layout.addWidget(self.account_empty)
        self._account_list_layout.addStretch(1)
        self.accounts_scroll.setWidget(accounts_content)
        self.accounts_panel.add_widget(self.accounts_scroll, 1)

        self.right_tabs = UnderlineTabs(["下属账户", "连接配置"], self)
        self.right_stack = QStackedWidget(self)
        self.right_stack.addWidget(self.accounts_panel)

        config_scroll = QScrollArea(self.right_stack)
        config_scroll.setWidgetResizable(True)
        config_scroll.setFrameShape(QFrame.Shape.NoFrame)
        config_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        config_container = QWidget(config_scroll)
        config_container.setObjectName("AccountListContent")
        config_layout = QVBoxLayout(config_container)
        config_layout.setContentsMargins(0, 0, 0, 0)
        config_layout.setSpacing(0)
        config_layout.addWidget(self.config_card)
        config_layout.addStretch(1)
        config_scroll.setWidget(config_container)
        self.right_stack.addWidget(config_scroll)
        self.right_tabs.changed.connect(self._on_right_tab_changed)
        self.overlay = LoadingOverlay(self.right_stack, text="正在刷新…", color=tokens.accent)

        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(10)
        right.addWidget(self.right_tabs)
        right.addWidget(self.right_stack, 1)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(14)
        body.addWidget(self.list_panel, 0)
        body.addLayout(right, 1)
        self.content.addLayout(body, 1)

    # ------------------------------------------------------------------ 数据
    def fetch_data(self, client: SupervisorApiClient) -> Any:
        """后台读取交易所对接、账户与余额。

        Returns:
            含列表数据与请求发起时刻的字典；发起时刻用于丢弃保存前的过期响应。
        """
        started_ms = utc_now_ms()
        return {
            "exchanges": client.exchanges(),
            "accounts": client.exchange_accounts(),
            "account": client.account(),
            "fetched_at_ms": started_ms,
        }

    def apply_data(self, data: Any) -> None:
        """更新左侧列表、配置卡与账户表；未保存的编辑与过期响应不回填表单。

        页面由主窗口每 10 秒自动刷新一次，回填配置卡前必须确认用户没有未保存的
        修改，否则正在编辑的内容（含刚粘贴的 API 密钥）会被后台数据顶掉。
        """
        if not isinstance(data, dict):
            return
        fetched_at_ms = int(data.get("fetched_at_ms") or 0)
        # 保存前发起的请求可能带着旧配置回来，只更新只读区域，不回填表单。
        stale = 0 < fetched_at_ms < self._saved_at_ms
        exchanges = data.get("exchanges")
        self._exchanges = (
            [item for item in exchanges if isinstance(item, dict)]
            if isinstance(exchanges, list)
            else []
        )
        accounts = data.get("accounts")
        self._accounts = (
            [item for item in accounts if isinstance(item, dict)]
            if isinstance(accounts, list)
            else []
        )
        balance = data.get("account")
        self._balance = balance if isinstance(balance, dict) else {}
        self._sync_left_rows()
        previous = self._selected
        self._ensure_selection()
        self._render_config_header()
        if self._dirty:
            self.config_hint.setText(_UNSAVED_HINT)
        elif self._selected != previous or not stale:
            # 选中项变了必须回填，否则新交易所会顶着上一家的表单值。
            self._apply_config_form()
        self._render_accounts()

    def _connect_dirty_signals(self) -> None:
        """把配置卡可编辑控件的变更信号接到未保存标记上。"""
        for edit in (self.exchange_name, self.api_key, self.api_secret):
            edit.textChanged.connect(self._mark_dirty)
        for combo in (self.demo, self.is_default):
            combo.currentIndexChanged.connect(self._mark_dirty)
        for box in (
            self.request_timeout_seconds,
            self.rate_limit_period_seconds,
            self.retry_backoff_seconds,
            self.read_rate_limit,
            self.trade_rate_limit,
            self.public_rate_limit,
            self.max_retries,
        ):
            box.valueChanged.connect(self._mark_dirty)
        self.rate_limit_enabled.toggled.connect(self._mark_dirty)
        self.enabled.toggled.connect(self._mark_dirty)

    def _mark_dirty(self, *_args: Any) -> None:
        """标记配置卡存在未保存修改：自动刷新只更新只读区域，不回填表单。"""
        if self._applying:
            return
        self._dirty = True
        self.config_hint.setText(_UNSAVED_HINT)

    # -------------------------------------------------------------- 左侧列表
    def _sync_left_rows(self) -> None:
        """增量维护左侧交易所列表项。"""
        alive = {int(item.get("exchange_id") or 0) for item in self._exchanges}
        for key in list(self._rows):
            if key not in alive:
                self._rows.pop(key).deleteLater()
        for item in self._exchanges:
            key = int(item.get("exchange_id") or 0)
            row = self._rows.get(key)
            if row is None:
                row = MasterListItem(str(key), str(item.get("exchange_no") or ""), self.list_panel)
                row.clicked.connect(self._select)
                self._list_layout.insertWidget(self._list_layout.count() - 1, row)
                self._rows[key] = row
            row.set_title(_exchange_title(item))
            badge_text, badge_tone = _connection_status(item)
            row.set_status(badge_text, badge_tone)
            row.set_chips([str(item.get("exchange_code") or "").upper()])

    def _ensure_selection(self) -> None:
        """保证选中项有效；切换选中项时配置卡恢复默认收起。"""
        if not self._exchanges:
            self._selected = 0
            self._dirty = False
            self._collapse_config()
            return
        ids = {int(item.get("exchange_id") or 0) for item in self._exchanges}
        if self._selected not in ids:
            default_item = next(
                (item for item in self._exchanges if item.get("is_default")),
                self._exchanges[0],
            )
            self._selected = int(default_item.get("exchange_id") or 0)
            # 选中项变了：上一家交易所的未保存修改不再有意义。
            self._dirty = False
            for key, row in self._rows.items():
                row.set_selected(key == self._selected)
            self._collapse_config()

    def _select(self, key: str) -> None:
        """切换选中的交易所。"""
        try:
            exchange_id = int(key)
        except (TypeError, ValueError):
            return
        if exchange_id == self._selected:
            return
        self._selected = exchange_id
        # 用户主动切换：丢弃上一家交易所的未保存修改。
        self._dirty = False
        for other, row in self._rows.items():
            row.set_selected(other == exchange_id)
        self._collapse_config()
        self._render_config()
        self._render_accounts()

    def _collapse_config(self) -> None:
        """配置卡默认收起，需要时由用户展开编辑。"""
        self.config_card.set_expanded(False, animated=False)

    # -------------------------------------------------------------- 右侧渲染
    def _selected_exchange(self) -> dict[str, Any] | None:
        """当前选中的交易所对接。"""
        return next(
            (
                item
                for item in self._exchanges
                if int(item.get("exchange_id") or 0) == self._selected
            ),
            None,
        )

    def _selected_accounts(self) -> list[dict[str, Any]]:
        """当前交易所的下属账户。"""
        return [
            item for item in self._accounts if int(item.get("exchange_id") or 0) == self._selected
        ]

    def _render_config(self) -> None:
        """把选中的交易所渲染到配置卡（只读信息 + 表单回填）。"""
        self._render_config_header()
        self._apply_config_form()

    def _render_config_header(self) -> None:
        """更新配置卡的只读信息：标题、状态徽章、编号与凭证占位提示。"""
        item = self._selected_exchange()
        if item is None:
            self.config_card.set_title("交易所配置")
            self.config_badge.set_status("", "neutral")
            self.config_badge.hide()
            self.exchange_no.clear()
            self.api_key.setPlaceholderText("请先创建交易所")
            self.api_secret.setPlaceholderText("请先创建交易所")
            self.config_delete.hide()
            return
        self.config_card.set_title(f"{_exchange_title(item)} · 交易所配置")
        badge_text, badge_tone = _connection_status(item)
        self.config_badge.set_status(badge_text, badge_tone)
        self.config_badge.show()
        self.exchange_no.setText(str(item.get("exchange_no") or ""))
        hint = str(item.get("api_key_hint") or "").strip()
        placeholder = f"已配置 {hint}，留空保持不变" if hint else "未配置，粘贴后保存"
        self.api_key.setPlaceholderText(placeholder)
        self.api_secret.setPlaceholderText(placeholder)
        self.config_delete.setVisible(True)

    def _apply_config_form(self) -> None:
        """把选中交易所的可编辑参数写回配置卡；回填期间不触发未保存标记。"""
        item = self._selected_exchange()
        self._applying = True
        try:
            if item is None:
                self.exchange_name.clear()
                self.symbol_tags.clear()
                self.symbol_input.clear()
                self.demo.setCurrentIndex(0)
                self.is_default.setCurrentIndex(0)
                self.api_key.clear()
                self.api_secret.clear()
                self._sync_field_marks(False)
                return
            self.exchange_name.setText(str(item.get("exchange_name") or ""))
            values = item.get("symbols") if isinstance(item.get("symbols"), list) else []
            self.symbol_tags.set_values([str(value) for value in values])
            self.request_timeout_seconds.setValue(
                float(item.get("request_timeout_seconds") or 10.0)
            )
            self.rate_limit_enabled.setChecked(bool(item.get("rate_limit_enabled", True)))
            self.read_rate_limit.setValue(int(item.get("read_rate_limit") or 72))
            self.trade_rate_limit.setValue(int(item.get("trade_rate_limit") or 72))
            self.public_rate_limit.setValue(int(item.get("public_rate_limit") or 240))
            self.rate_limit_period_seconds.setValue(
                float(item.get("rate_limit_period_seconds") or 3.0)
            )
            max_retries = item.get("max_retries")
            self.max_retries.setValue(int(max_retries) if max_retries is not None else 2)
            backoff = item.get("retry_backoff_seconds")
            self.retry_backoff_seconds.setValue(float(backoff) if backoff is not None else 0.5)
            self.enabled.setChecked(bool(item.get("enabled", True)))
            self.demo.setCurrentIndex(1 if item.get("demo") else 0)
            self.is_default.setCurrentIndex(1 if item.get("is_default") else 0)
            # 凭证只回填占位提示：粘贴的新密钥在保存前不能被自动刷新清掉。
            self.api_key.clear()
            self.api_secret.clear()
            self._sync_field_marks(bool(self.demo.currentData()))
        finally:
            self._applying = False

    def _sync_field_marks(self, demo: bool) -> None:
        """模拟盘不强制凭证：星号置灰、输入框与按钮禁用并显示提示。"""
        self.api_key_label.set_required(not demo)
        self.api_secret_label.set_required(not demo)
        for widget in (
            self.api_key,
            self.api_secret,
            self.copy_key_button,
            self.secret_toggle,
        ):
            widget.setEnabled(not demo)
        if demo:
            self.secret_toggle.setChecked(False)
        self.demo_mode_hint.setVisible(demo)

    def _on_demo_changed(self, _index: int) -> None:
        """模拟盘下拉变化后同步 API 字段状态。"""
        self._sync_field_marks(bool(self.demo.currentData()))

    def _apply_theme(self, tokens: Any) -> None:
        """主题切换后刷新自绘开关颜色。"""
        self.enabled.set_tokens(tokens)

    def _on_symbol_changed(self) -> None:
        """胶囊增加或删除后标记待保存。"""
        self._mark_dirty()
        self.symbol_hint.setText("交易对已调整，保存配置后生效")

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
        self.symbol_hint.setText(f"已添加 {symbol}，保存配置后生效")

    def _symbol_values(self) -> list[str]:
        """读取当前交易对列表。"""
        return self.symbol_tags.values()

    def _render_accounts(self) -> None:
        """渲染当前交易所的下属账户卡片。"""
        accounts = self._selected_accounts()
        while self._account_rows.count():
            entry = self._account_rows.takeAt(0)
            widget = entry.widget() if entry is not None else None
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        self._account_cards.clear()

        for item in accounts:
            account_id = int(item.get("account_id") or 0)
            type_text = ACCOUNT_TYPE.get(str(item.get("account_type") or ""), "账户")
            name_text = str(item.get("account_name") or item.get("account_code") or "")
            type_badge = StatusBadge(type_text, "info")
            name_label = QLabel(name_text)
            name_label.setObjectName("StructuredTitle")
            default_badge = (
                StatusBadge("默认", "success")
                if item.get("is_default")
                else StatusBadge("非默认", "neutral")
            )
            trading_badge = (
                StatusBadge("允许交易", "success")
                if item.get("trading_enabled")
                else StatusBadge("禁止交易", "neutral")
            )
            mode_label = QLabel(_mode_text(item))
            # 模拟账户展示可充值的虚拟资金，实盘账户本地不持有余额。
            demo_balance = (
                f"{decimal_text(item.get('demo_balance'))} USDT" if item.get("demo") else "—"
            )
            balance_label = QLabel(demo_balance)

            actions = [
                InlineAction("编辑", f"edit|{account_id}"),
                InlineAction("杠杆", f"leverage|{account_id}"),
                InlineAction(
                    "切换",
                    f"switch|{account_id}",
                    enabled=not (item.get("is_default") and item.get("exchange_is_default")),
                ),
                InlineAction(
                    "设为默认",
                    f"default|{account_id}",
                    enabled=not item.get("is_default"),
                ),
            ]
            if item.get("demo"):
                # 只有模拟交易所的账户可以充入本地虚拟资金，也只有它有资金流水。
                actions.append(InlineAction("充入金额", f"deposit|{account_id}"))
                actions.append(InlineAction("资金流水", f"cashflow|{account_id}"))
            actions.append(InlineAction("删除", f"delete|{account_id}", "danger"))
            cell = InlineActionsCell(actions)
            cell.action_triggered.connect(self._on_account_action)

            card = StructuredRowCard(
                [type_badge, name_label],
                [default_badge, trading_badge],
                [
                    RowColumn("账户模式", mode_label, 2),
                    RowColumn("模拟资金 / 余额", balance_label, 2),
                ],
                cell,
                actions_width=400,
            )
            self._account_rows.addWidget(card)
            self._account_cards[account_id] = card
        self.account_empty.setVisible(not accounts)

    def _on_account_action(self, key: str) -> None:
        """分发账户行内操作。"""
        action, _, raw_id = key.partition("|")
        try:
            account_id = int(raw_id)
        except (TypeError, ValueError):
            return
        item = next(
            (entry for entry in self._accounts if int(entry.get("account_id") or 0) == account_id),
            None,
        )
        if item is None:
            return
        if action == "edit":
            self.edit_account(item)
        elif action == "leverage":
            self.edit_leverage(item)
        elif action == "switch":
            self.account_switch_requested.emit(account_id)
        elif action == "default":
            self.set_default_account(item)
        elif action == "deposit":
            self.deposit_funds(item)
        elif action == "cashflow":
            self.show_cash_flows(item)
        elif action == "delete":
            self.delete_account(item)

    # ------------------------------------------------------------------ 操作
    def add_exchange(self) -> None:
        """新增交易所对接。"""
        dialog = ExchangeDialog(self, tokens=self.context.theme.tokens)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        self._save_exchange(dialog.payload())

    def _on_right_tab_changed(self, name: str) -> None:
        """切换下属账户与连接配置页签；切到连接配置时自动展开配置卡。"""
        if name == "连接配置":
            self.right_stack.setCurrentIndex(1)
            self.config_card.set_expanded(True, animated=False)
        else:
            self.right_stack.setCurrentIndex(0)

    def edit_exchange(self) -> None:
        """切换到连接配置页签并展开配置卡进入编辑态。"""
        if self._selected_exchange() is None:
            return
        self.right_tabs.set_current("连接配置", emit=True)
        self.config_card.set_expanded(True)
        self.exchange_name.setFocus()

    def _upsert_account_local(self, account: dict[str, Any]) -> None:
        """写操作成功后立即把返回账户合并进本地列表并重绘，不等待异步刷新。"""
        account_id = int(account.get("account_id") or 0)
        if account_id <= 0:
            return
        exchange_id = int(account.get("exchange_id") or 0)
        is_default = bool(account.get("is_default"))
        updated: list[dict[str, Any]] = []
        replaced = False
        for item in self._accounts:
            item_id = int(item.get("account_id") or 0)
            if item_id == account_id:
                updated.append(account)
                replaced = True
                continue
            if is_default and int(item.get("exchange_id") or 0) == exchange_id:
                updated.append({**item, "is_default": False})
            else:
                updated.append(item)
        if not replaced:
            updated.append(account)
        self._accounts = updated
        self._render_accounts()

    def _begin_busy(self, text: str) -> None:
        """显示耗时操作遮罩，使用引用计数避免自动刷新提前关闭。"""
        self._busy_count += 1
        self.overlay.show_overlay(text)

    def _end_busy(self) -> None:
        """结束一次耗时操作，计数归零且无刷新按钮加载时隐藏遮罩。"""
        self._busy_count = max(0, self._busy_count - 1)
        if self._busy_count == 0 and not self.refresh_button.is_loading():
            self.overlay.hide_overlay()

    def add_account(self) -> None:
        """为当前交易所新增账户。"""
        item = self._selected_exchange()
        if item is None:
            show_toast(self, "请先创建交易所", self.context.theme.tokens, level="warning")
            return
        dialog = ExchangeAccountDialog(
            self,
            exchange_id=int(item.get("exchange_id") or 0),
            demo=bool(item.get("demo")),
            tokens=self.context.theme.tokens,
        )
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        payload = dialog.payload()
        self._begin_busy("正在保存账户并重载运行环境…")

        def done(result: Any) -> None:
            self._end_busy()
            if not isinstance(result, dict):
                error(self, "保存失败", "后台未返回有效账户数据")
                return
            self._upsert_account_local(result)
            show_toast(self, "账户已保存", self.context.theme.tokens, level="success")
            self.accounts_changed.emit()
            self.refresh(force=True)

        def failed(message: str) -> None:
            self._end_busy()
            error(self, "保存失败", message or "请求失败")

        self.context.fetch_async(lambda client: client.save_exchange_account(payload), done, failed)

    def edit_account(self, account: dict[str, Any]) -> None:
        """编辑指定账户。"""
        dialog = ExchangeAccountDialog(
            self,
            account,
            tokens=self.context.theme.tokens,
        )
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        payload = dialog.payload()
        self._begin_busy("正在更新账户并重载运行环境…")

        def done(result: Any) -> None:
            self._end_busy()
            if not isinstance(result, dict):
                error(self, "保存失败", "后台未返回有效账户数据")
                return
            self._upsert_account_local(result)
            show_toast(self, "账户已更新", self.context.theme.tokens, level="success")
            self.accounts_changed.emit()
            self.refresh(force=True)

        def failed(message: str) -> None:
            self._end_busy()
            error(self, "保存失败", message or "请求失败")

        self.context.fetch_async(lambda client: client.save_exchange_account(payload), done, failed)

    def edit_leverage(self, account: dict[str, Any]) -> None:
        """编辑账户的合约杠杆；改杠杆是唯一的人工入口。"""
        account_id = int(account.get("account_id") or 0)
        if account_id <= 0:
            return
        # 先用本地配置秒开弹窗，交易所当前值再后台回填，避免逐合约查询阻塞界面。
        data = self.context.call("exchange_leverages", account_id)
        if not isinstance(data, dict):
            error(self, "读取失败", self.context.last_error_exc or self.context.last_error)
            return
        dialog = AccountLeverageDialog(account, data, self.context.theme.tokens, self)

        def refresh_fetch(client: SupervisorApiClient) -> Any:
            return client.exchange_leverages(account_id, refresh=True)

        def refresh_success(result: Any) -> None:
            if not shiboken6.isValid(dialog):
                return
            if isinstance(result, dict):
                dialog.apply_actuals(result)
            else:
                dialog.apply_refresh_error("后台未返回有效数据")

        def refresh_failure(message: str) -> None:
            if shiboken6.isValid(dialog):
                dialog.apply_refresh_error(message)

        self.context.fetch_async(refresh_fetch, refresh_success, refresh_failure)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        items = dialog.items()
        sync = dialog.sync_requested
        force = dialog.force
        if (
            sync
            and force
            and not confirm(
                self,
                "确认修改持仓中的杠杆",
                "目标合约仍有持仓：改杠杆会立即改变保证金占用与强平价，可能触发强制平仓。确认继续？",
                danger=True,
            )
        ):
            return

        def fetch(client: SupervisorApiClient) -> Any:
            if sync:
                return client.sync_exchange_leverages(account_id, items, force=force)
            return client.save_exchange_leverages(account_id, items)

        def success(result: Any) -> None:
            self._end_busy()
            if not isinstance(result, dict):
                error(self, "操作失败", "后台未返回有效结果")
                return
            if sync:
                text, level = _leverage_sync_result(result)
            else:
                text, level = "杠杆配置已保存（尚未下发交易所）", "success"
            show_toast(self, text, self.context.theme.tokens, level=level)
            self.refresh(force=True)

        def failure(message: str) -> None:
            self._end_busy()
            error(self, "同步失败" if sync else "保存失败", message)

        self._begin_busy("正在下发杠杆到交易所…" if sync else "正在保存杠杆配置…")
        self.context.fetch_async(fetch, success, failure)

    def set_default_account(self, account: dict[str, Any]) -> None:
        """设置交易所内默认账户。"""
        account_id = int(account.get("account_id") or 0)
        self._begin_busy("正在设置默认账户…")

        def done(result: Any) -> None:
            self._end_busy()
            if not isinstance(result, dict):
                error(self, "设置失败", "后台未返回有效账户数据")
                return
            self._upsert_account_local(result)
            show_toast(self, "默认账户已更新", self.context.theme.tokens, level="success")
            self.accounts_changed.emit()
            self.refresh(force=True)

        def failed(message: str) -> None:
            self._end_busy()
            error(self, "设置失败", message or "请求失败")

        self.context.fetch_async(
            lambda client: client.set_default_exchange_account(account_id), done, failed
        )

    def deposit_funds(self, account: dict[str, Any]) -> None:
        """给模拟交易所的账户充入虚拟资金。"""
        account_id = int(account.get("account_id") or 0)
        name = str(account.get("account_name") or account.get("account_code") or "")
        dialog = DepositDialog(name, account.get("demo_balance"), self)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        amount = dialog.value()
        self._begin_busy("正在充入模拟资金…")

        def done(result: Any) -> None:
            self._end_busy()
            if not isinstance(result, dict):
                error(self, "充值失败", "后台未返回有效账户数据")
                return
            self._upsert_account_local(result)
            show_toast(
                self,
                f"已充入 {decimal_text(amount)} USDT，"
                f"当前模拟资金 {decimal_text(result.get('demo_balance'))} USDT",
                self.context.theme.tokens,
                level="success",
            )
            self.accounts_changed.emit()
            self.refresh(force=True)

        def failed(message: str) -> None:
            self._end_busy()
            error(self, "充值失败", message or "请求失败")

        self.context.fetch_async(
            lambda client: client.deposit_demo_funds(account_id, amount), done, failed
        )

    def show_cash_flows(self, account: dict[str, Any]) -> None:
        """查看账户的资金流水，用于核对本金与余额。"""
        account_id = int(account.get("account_id") or 0)
        name = str(account.get("account_name") or account.get("account_code") or "")
        self._begin_busy("正在读取资金流水…")

        def done(result: Any) -> None:
            self._end_busy()
            flows = result if isinstance(result, list) else []
            CashFlowDialog(
                self,
                name,
                [item for item in flows if isinstance(item, dict)],
                balance=account.get("demo_balance"),
            ).exec()

        def failed(message: str) -> None:
            self._end_busy()
            error(self, "读取失败", message or "请求失败")

        self.context.fetch_async(
            lambda client: client.exchange_cash_flows(account_id), done, failed
        )

    def delete_account(self, account: dict[str, Any]) -> None:
        """删除账户。"""
        account_id = int(account.get("account_id") or 0)
        name = str(account.get("account_code") or "")
        if not confirm(
            self,
            "删除账户",
            f"将删除账户 {name}，操作不可恢复。确认？",
            danger=True,
        ):
            return
        self._begin_busy(f"正在删除账户 {name}…")

        def done(result: Any) -> None:
            self._end_busy()
            if not isinstance(result, dict):
                error(self, "删除失败", "后台未返回有效结果")
                return
            self._accounts = [
                entry for entry in self._accounts if int(entry.get("account_id") or 0) != account_id
            ]
            self._render_accounts()
            show_toast(self, "账户已删除", self.context.theme.tokens, level="success")
            self.accounts_changed.emit()
            self.refresh(force=True)

        def failed(message: str) -> None:
            self._end_busy()
            error(self, "删除失败", message or "请求失败")

        self.context.fetch_async(
            lambda client: client.delete_exchange_account(account_id), done, failed
        )

    def delete_current(self) -> None:
        """删除当前交易所对接及其全部账户。"""
        item = self._selected_exchange()
        if item is None:
            return
        exchange_id = int(item.get("exchange_id") or 0)
        title = _exchange_title(item)
        if not confirm(
            self,
            "删除交易所",
            f"将删除 {title} 及其全部下属账户与加密凭证，操作不可恢复。确认？",
            danger=True,
        ):
            return
        self._begin_busy(f"正在删除交易所 {title}…")

        def done(result: Any) -> None:
            self._end_busy()
            if not isinstance(result, dict):
                error(self, "删除失败", "后台未返回有效结果")
                return
            self._selected = 0
            self._dirty = False
            show_toast(self, "交易所已删除", self.context.theme.tokens, level="success")
            self.accounts_changed.emit()
            self.refresh(force=True)

        def failed(message: str) -> None:
            self._end_busy()
            error(self, "删除失败", message or "请求失败")

        self.context.fetch_async(lambda client: client.delete_exchange(exchange_id), done, failed)

    def _default_account_for_selected(self) -> dict[str, Any] | None:
        """当前交易所的默认账户；无默认时回退到第一个账户。"""
        accounts = self._selected_accounts()
        if not accounts:
            return None
        return next(
            (item for item in accounts if item.get("is_default")),
            accounts[0],
        )

    def test_connection(self) -> None:
        """测试当前交易所默认账户的连接，结果在页面上方中间提示。"""
        account = self._default_account_for_selected()
        account_id = int((account or {}).get("account_id") or 0) or None
        self.test_button.set_loading(True, "测试中...")
        self._begin_busy("正在测试交易所连接…")

        def done(result: Any) -> None:
            self.test_button.set_loading(False)
            self._end_busy()
            data = result if isinstance(result, dict) else {}
            if data.get("ok"):
                self._notify_test_result(_test_result_text(data), ok=True)
            else:
                self._notify_test_result(f"连接失败：{data.get('error')}", ok=False)

        def failed(message: str) -> None:
            self.test_button.set_loading(False)
            self._end_busy()
            self._notify_test_result(message or "测试失败", ok=False)

        self.context.fetch_async(
            lambda client: client.test_exchange(account_id=account_id), done, failed
        )

    def _notify_test_result(self, message: str, *, ok: bool) -> None:
        """测试结果写回配置卡文案，并在页面上方中间浮出 Toast。

        Note:
            不改变配置卡的展开状态：点「测试连接」只是探活，
            不该连带把配置卡展开或收起，需要编辑时用户自己展开。
        """
        self.config_hint.setText(message)
        show_toast(
            self,
            message,
            self.context.theme.tokens,
            level="success" if ok else "error",
        )

    def save_config(self) -> None:
        """保存配置卡中的对接参数与凭证。"""
        item = self._selected_exchange()
        if item is None:
            return
        symbols = self._symbol_values()
        if not symbols:
            self.config_card.set_expanded(True)
            self.symbol_hint.setText("请至少保留一个交易对")
            return
        payload: dict[str, Any] = {
            "exchange_id": int(item.get("exchange_id") or 0),
            "exchange_code": item.get("exchange_code"),
            "exchange_name": self.exchange_name.text().strip(),
            # 连接地址由系统固定，界面不暴露编辑入口。
            "rest_host": item.get("rest_host"),
            "ws_public_url": item.get("ws_public_url"),
            "ws_private_url": item.get("ws_private_url"),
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
            "symbols": symbols,
            "extra": _extra_of(item),
        }
        api_key = self.api_key.text().strip()
        api_secret = self.api_secret.text().strip()
        # 模拟盘使用本地虚拟资金，不提交真实凭证。
        if not self.demo.currentData():
            if api_key:
                payload["api_key"] = api_key
            if api_secret:
                payload["api_secret"] = api_secret
        self._save_exchange(payload)

    def _save_exchange(self, payload: dict[str, Any]) -> None:
        """在后台保存交易所，按钮与遮罩同时显示加载态。"""
        self.save_button.set_loading(True, "保存中...")
        self._begin_busy("正在保存交易所配置…")

        def done(result: Any) -> None:
            self.save_button.set_loading(False)
            self._end_busy()
            self._dirty = False
            self._saved_at_ms = utc_now_ms()
            if (
                not payload.get("exchange_id")
                and isinstance(result, dict)
                and int(result.get("exchange_id") or 0) > 0
            ):
                self._selected = int(result["exchange_id"])
            if int(payload.get("exchange_id") or 0) == self.context.exchange_id:
                self.context.symbols = normalize_symbols(payload.get("symbols") or [])
            self.config_hint.setText("已保存，正在刷新…")
            show_toast(self, "交易所配置已保存", self.context.theme.tokens, level="success")
            self._collapse_config()
            self.accounts_changed.emit()
            self.refresh(force=True)

        def failed(message: str) -> None:
            self.save_button.set_loading(False)
            self._end_busy()
            error(self, "保存失败", message)

        self.context.fetch_async(lambda client: client.save_exchange(payload), done, failed)

    def _refresh_with_loading(self) -> None:
        """刷新按钮与账户区遮罩同时进入加载态。"""
        self.refresh_button.set_loading(True)
        self.overlay.show_overlay("正在刷新交易所配置…")
        self.refresh(force=True)

    def _finish_refresh_loading(self) -> None:
        """结束刷新加载态；若仍有其它耗时操作在途则保留遮罩。"""
        self.refresh_button.set_loading(False)
        if self._busy_count == 0:
            self.overlay.hide_overlay()

    def _on_data(self, data: Any) -> None:
        """数据回来后结束加载态。"""
        self._finish_refresh_loading()
        super()._on_data(data)

    def _on_error(self, message: str) -> None:
        """失败也要结束加载态，避免遮罩卡住。"""
        self._finish_refresh_loading()
        super()._on_error(message)

    def _copy_api_key(self) -> None:
        """复制输入框中的 API Key。"""
        text = self.api_key.text().strip()
        if text:
            QGuiApplication.clipboard().setText(text)

    def _toggle_secret_visible(self, visible: bool) -> None:
        """切换 Secret 的显隐。"""
        self.api_secret.setEchoMode(
            QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
        )
        self.secret_toggle.setText("隐藏" if visible else "显示")


__all__ = ["BalanceDialog", "ExchangePage"]
