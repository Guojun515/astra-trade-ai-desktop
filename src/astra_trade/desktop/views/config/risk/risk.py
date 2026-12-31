"""风控配置页面：全局风控与交易对覆盖双页签布局。"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDoubleSpinBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from astra_trade.common.utils.time import utc_now_ms
from astra_trade.desktop.api.api_client import BackendApiClient
from astra_trade.desktop.components.common.alert_banner import AlertBanner
from astra_trade.desktop.components.common.combo import (
    ComboBox,
    current_value,
    fill_mapping,
    set_value,
)
from astra_trade.desktop.components.common.confirm_dialog import confirm, error
from astra_trade.desktop.components.common.data_table import Column, DataTable
from astra_trade.desktop.components.common.forms import (
    Field,
    FieldGrid,
    SwitchRow,
    ToggleSwitch,
    money_decimals,
)
from astra_trade.desktop.components.common.inline_actions import InlineAction, InlineActionsCell
from astra_trade.desktop.components.common.panel import Panel
from astra_trade.desktop.components.common.status_badge import StatusBadge
from astra_trade.desktop.components.common.toast import show_toast
from astra_trade.desktop.components.common.underline_tabs import UnderlineTabs
from astra_trade.desktop.stores.context import DesktopContext
from astra_trade.desktop.styles.tokens import ThemeTokens
from astra_trade.desktop.utils.formatting import decimal_text
from astra_trade.desktop.utils.labels import RISK_TAKE_PROFIT_MODE
from astra_trade.desktop.views.base import BasePage
from astra_trade.desktop.views.config.risk.risk_override_dialog import RiskOverrideDialog

# 置信度是模型自评的把握程度，需要在界面上说清楚它不是胜率或系统测算的风险值。
_REVERSE_CONFIDENCE_HINT = (
    "置信度是 AI 对「现在反手」这一判断的自评把握（0~1），由模型自己给出，"
    "不是历史胜率，也不是系统测算的风险值。低于此值不反手；0 表示不限制。"
)
# 页面每 10 秒自动刷新一次，有未保存修改时必须给出明确提示。
_UNSAVED_HINT = "有未保存的修改：自动刷新不会覆盖表单，点「保存风控配置」生效，或「重置」放弃。"


def _expanding(control: QWidget) -> QWidget:
    """让控件在表单行内水平撑满。"""
    policy = control.sizePolicy()
    policy.setHorizontalPolicy(QSizePolicy.Policy.Expanding)
    control.setSizePolicy(policy)
    return control


def _risk_take_profit_mode(value: object) -> str:
    """风控配置只允许 MANUAL / AGENT，旧版 NONE 回填为 AGENT。"""
    mode = str(value or "").upper()
    return mode if mode in {"MANUAL", "AGENT"} else "AGENT"


class RiskPage(BasePage):
    """系统限额、ATR、止盈模式、AI 反向研判与交易对覆盖。"""

    requires_account = True

    def __init__(self, context: DesktopContext, parent: QWidget | None = None) -> None:
        """创建页面。"""
        super().__init__(
            "风控配置",
            "系统级限额、强制止损与交易对覆盖；风控拦截与止损日志已迁至审计中心。",
            context,
            parent,
        )
        tokens = context.theme.tokens
        self._last_config: dict[str, Any] = {}
        self._overrides: dict[str, dict[str, Any]] = {}
        self._active_cycle: str = ""
        self._global_stop = False
        # 表单存在未保存修改；自动刷新不得回填表单。
        self._dirty = False
        # 正在把配置写回表单，期间控件信号不算用户编辑。
        self._applying = False
        # 最近一次保存时刻；早于它发起的响应可能带着旧配置，直接丢弃。
        self._saved_at_ms = 0

        self.cycle_badge = StatusBadge("跟随周期：--", "info", self)
        self.cycle_badge.setToolTip(
            "风控风格参数跟随「信号配置」中的扫盘周期自动联动；本页保存后会自动记忆到对应周期方案。"
        )
        self.global_stop_state = StatusBadge("全局停止：未知", "warning", self)
        self.kill_button = QPushButton("全局停止新开仓", self)
        self.kill_button.setObjectName("Danger")
        self.kill_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.kill_button.clicked.connect(self.toggle_kill_switch)
        reset = QPushButton("重置", self)
        reset.setObjectName("Ghost")
        reset.setCursor(Qt.CursorShape.PointingHandCursor)
        reset.clicked.connect(self.reset_form)
        save = QPushButton("保存风控配置", self)
        save.setObjectName("Primary")
        save.setFixedWidth(150)
        save.setCursor(Qt.CursorShape.PointingHandCursor)
        save.clicked.connect(self.save)
        self.add_header_action(self.cycle_badge)
        self.add_header_action(self.global_stop_state)
        self.add_header_action(self.kill_button)
        self.add_header_action(reset)
        self.add_header_action(save)

        # 页内一级下划线页签：全局风控 / 交易对覆盖 -------------------------
        self.tabs = UnderlineTabs(["全局风控", "交易对覆盖"], self)
        self.tab_stack = QStackedWidget(self)
        self.tabs.changed.connect(self._on_tab_changed)
        self.content.addWidget(self.tabs)
        self.content.addWidget(self.tab_stack, 1)

        # Tab 1: 全局风控 --------------------------------------------------
        global_tab = QWidget(self.tab_stack)
        global_layout = QVBoxLayout(global_tab)
        global_layout.setContentsMargins(0, 8, 0, 0)
        global_layout.setSpacing(14)

        # 左卡：仓位与限额
        self.params_panel = Panel(
            "仓位与限额",
            "名义金额 = 保证金 × 杠杆；单策略仓位控制单币种敞口，总名义额度控制全账户合计敞口。",
            global_tab,
        )
        self.enable_trading = ToggleSwitch(tokens, self.params_panel)
        self.enable_state = StatusBadge("已启用", "success", self.params_panel)
        self.enable_trading.toggled.connect(self._sync_enable_state)
        self.params_panel.add_widget(
            SwitchRow(
                "系统交易开关",
                "关闭后拒绝所有新开仓；持仓管理、止损与平仓不受影响。",
                self.enable_trading,
                trailing=self.enable_state,
                parent=self.params_panel,
            )
        )
        self.max_leverage = QSpinBox(self.params_panel)
        self.max_leverage.setRange(1, 125)
        self.max_leverage.setValue(10)
        self.max_leverage.setSuffix(" x")
        # 杠杆改由「交易所 → 下属账户 → 杠杆」维护，风控页只读展示上限。
        self.max_leverage.setReadOnly(True)
        self.max_leverage.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.max_leverage.setToolTip("取账户杠杆配置中的最大值；请在账户行「杠杆」里修改")
        self.max_position_amount = self._amount_box()
        self.max_position_amount.setValue(1000)
        self.max_position_amount.setSuffix(" USDT")
        self.max_total_position_amount = self._amount_box()
        self.max_total_position_amount.setValue(5000)
        self.max_total_position_amount.setSuffix(" USDT")
        self._account_equity: float = 0.0
        self.risk_estimate_label = QLabel("加载后自动估算", self.params_panel)
        self.risk_estimate_label.setObjectName("Muted")
        self.risk_estimate_label.setWordWrap(True)
        for label, control, hint in (
            (
                "最大杠杆",
                self.max_leverage,
                "由账户杠杆配置决定，此处只读；修改请到账户行「杠杆」",
            ),
            (
                "单策略最大名义仓位",
                self.max_position_amount,
                "策略预算统一取此值，限制单币种持仓名义金额",
            ),
            (
                "总名义额度仓位",
                self.max_total_position_amount,
                "账户下所有币种持仓名义金额合计上限",
            ),
            (
                "单笔预估止损风险（只读）",
                self.risk_estimate_label,
                "按单策略名义上限 × 典型止损（按 ATR 倍数估算 1.25%/×）自动计算；实际风控以名义上限与强制止损为准",
            ),
        ):
            self.params_panel.add_widget(
                Field(label, _expanding(control), width=0, hint=hint, parent=self.params_panel)
            )
        self.status = QLabel("修改后保存立即生效", self.params_panel)
        self.status.setObjectName("Muted")
        self.params_panel.add_widget(self.status)

        # 右卡：止损与止盈
        self.stop_panel = Panel(
            "止损与止盈",
            "ATR 止损参数与止盈模式。",
            global_tab,
        )
        self.stop_loss_enabled = ToggleSwitch(tokens, self.stop_panel)
        self.stop_loss_enabled.setChecked(True)
        self.stop_loss_enabled.setEnabled(False)
        self.stop_loss_enabled.hide()
        self.stop_panel.add_widget(
            AlertBanner(
                "强制止损 · 由后台服务强制执行",
                "info",
                self.stop_panel,
                trailing=StatusBadge("强制开启", "success", self.stop_panel),
            )
        )
        atr = FieldGrid(columns=3, parent=self.stop_panel)
        self.atr_timeframe = ComboBox(self.stop_panel)
        self.atr_timeframe.addItems(["15m", "1h", "4h"])
        self.atr_timeframe.setCurrentText("1h")
        self.atr_period = QSpinBox(self.stop_panel)
        self.atr_period.setRange(2, 200)
        self.atr_period.setValue(14)
        self.atr_period.setSuffix(" 根")
        self.atr_multiplier = QDoubleSpinBox(self.stop_panel)
        self.atr_multiplier.setRange(0.1, 20)
        self.atr_multiplier.setDecimals(2)
        self.atr_multiplier.setSingleStep(0.1)
        self.atr_multiplier.setValue(2.0)
        self.atr_multiplier.setSuffix(" ×")
        atr.add(Field("ATR 周期", _expanding(self.atr_timeframe), width=0, parent=self.stop_panel))
        atr.add(Field("ATR 根数", _expanding(self.atr_period), width=0, parent=self.stop_panel))
        atr.add(Field("ATR 倍数", _expanding(self.atr_multiplier), width=0, parent=self.stop_panel))
        self.stop_panel.add_widget(atr)

        take_profit = FieldGrid(columns=3, parent=self.stop_panel)
        self.take_profit_mode = ComboBox(self.stop_panel)
        fill_mapping(self.take_profit_mode, RISK_TAKE_PROFIT_MODE)
        self.take_profit = self._amount_box(minimum=0.0)
        self.take_profit.setSuffix(" USDT")
        self.take_profit_field = Field(
            "固定止盈距离", _expanding(self.take_profit), width=0, parent=self.stop_panel
        )
        self.take_profit_atr_multiplier = QDoubleSpinBox(self.stop_panel)
        self.take_profit_atr_multiplier.setRange(0.0, 50.0)
        self.take_profit_atr_multiplier.setDecimals(2)
        self.take_profit_atr_multiplier.setSingleStep(0.5)
        self.take_profit_atr_multiplier.setValue(4.0)
        self.take_profit_atr_multiplier.setSpecialValueText("不设兜底")
        self.take_profit_atr_multiplier.setSuffix(" ×ATR")
        take_profit.add(
            Field(
                "止盈模式",
                _expanding(self.take_profit_mode),
                hint="Agent 策略继承此模式；固定距离需填写下方数值",
                width=0,
                parent=self.stop_panel,
            )
        )
        take_profit.add(self.take_profit_field)
        take_profit.add(
            Field(
                "兜底止盈",
                _expanding(self.take_profit_atr_multiplier),
                hint="AGENT 模式默认兜底止盈倍数（0=不设兜底；信号有目标价时直接沿用目标价，不裁剪）",
                width=0,
                parent=self.stop_panel,
            )
        )
        self.stop_panel.add_widget(take_profit)
        self.take_profit_mode.currentIndexChanged.connect(self._sync_take_profit)

        self.trailing_stop_enabled = ToggleSwitch(tokens, self.stop_panel)
        self.trailing_stop_enabled.setChecked(True)
        self.stop_panel.add_widget(
            SwitchRow(
                "保本与移动追踪止损",
                "浮盈达到触发倍数后自动上移/下移至保本位，并随盈利方向按 ATR 回撤追踪锁利。",
                self.trailing_stop_enabled,
                parent=self.stop_panel,
            )
        )
        trailing = FieldGrid(columns=3, parent=self.stop_panel)
        self.breakeven_trigger_atr = QDoubleSpinBox(self.stop_panel)
        self.breakeven_trigger_atr.setRange(0.1, 20)
        self.breakeven_trigger_atr.setDecimals(2)
        self.breakeven_trigger_atr.setSingleStep(0.1)
        self.breakeven_trigger_atr.setValue(1.0)
        self.breakeven_trigger_atr.setSuffix(" ×ATR")
        self.breakeven_fee_buffer_pct = QDoubleSpinBox(self.stop_panel)
        self.breakeven_fee_buffer_pct.setRange(0.0, 5.0)
        self.breakeven_fee_buffer_pct.setDecimals(2)
        self.breakeven_fee_buffer_pct.setSingleStep(0.05)
        self.breakeven_fee_buffer_pct.setValue(0.10)
        self.breakeven_fee_buffer_pct.setSuffix(" %")
        self.trailing_stop_atr = QDoubleSpinBox(self.stop_panel)
        self.trailing_stop_atr.setRange(0.1, 20)
        self.trailing_stop_atr.setDecimals(2)
        self.trailing_stop_atr.setSingleStep(0.1)
        self.trailing_stop_atr.setValue(1.0)
        self.trailing_stop_atr.setSuffix(" ×ATR")
        trailing.add(
            Field(
                "保本触发", _expanding(self.breakeven_trigger_atr), width=0, parent=self.stop_panel
            )
        )
        trailing.add(
            Field(
                "手续费缓冲",
                _expanding(self.breakeven_fee_buffer_pct),
                width=0,
                parent=self.stop_panel,
            )
        )
        trailing.add(
            Field("追踪回撤", _expanding(self.trailing_stop_atr), width=0, parent=self.stop_panel)
        )
        self.stop_panel.add_widget(trailing)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(14)
        top.addWidget(self.params_panel, 1)
        top.addWidget(self.stop_panel, 1)
        global_layout.addLayout(top)

        # AI 反向研判
        self.reverse_panel = Panel(
            "AI 反向研判",
            "AI 平仓后是否允许再研判一次并反手开反向单；反手单仍需通过风控预检与强制止损。",
            global_tab,
        )
        self.reverse_probe_enabled = ToggleSwitch(tokens, self.reverse_panel)
        self.reverse_state = StatusBadge("已关闭", "warning", self.reverse_panel)
        self.reverse_probe_enabled.toggled.connect(self._sync_reverse_state)
        self.reverse_panel.add_widget(
            SwitchRow(
                "允许平仓后反向研判",
                "开启后，AI 平掉多单会再研判一次是否反手做空（平空则反手做多）；关闭则只平仓。",
                self.reverse_probe_enabled,
                trailing=self.reverse_state,
                parent=self.reverse_panel,
            )
        )
        reverse_grid = FieldGrid(columns=2, parent=self.reverse_panel)
        self.reverse_min_confidence = QDoubleSpinBox(self.reverse_panel)
        self.reverse_min_confidence.setRange(0.0, 1.0)
        self.reverse_min_confidence.setDecimals(2)
        self.reverse_min_confidence.setSingleStep(0.05)
        self.reverse_min_confidence.setValue(0.6)
        self.reverse_min_confidence.setToolTip(_REVERSE_CONFIDENCE_HINT)
        self.reverse_cooldown_minutes = QSpinBox(self.reverse_panel)
        self.reverse_cooldown_minutes.setRange(0, 1440)
        self.reverse_cooldown_minutes.setValue(15)
        self.reverse_cooldown_minutes.setSuffix(" 分钟")
        reverse_grid.add(
            Field(
                "最低置信度",
                _expanding(self.reverse_min_confidence),
                width=0,
                hint=_REVERSE_CONFIDENCE_HINT,
                parent=self.reverse_panel,
            )
        )
        reverse_grid.add(
            Field(
                "冷却时间",
                _expanding(self.reverse_cooldown_minutes),
                width=0,
                hint="同一交易对两次反手的最小间隔；0 表示不冷却",
                parent=self.reverse_panel,
            )
        )
        self.reverse_panel.add_widget(reverse_grid)
        global_layout.addWidget(self.reverse_panel)
        global_layout.addStretch(1)

        # Tab 2: 交易对覆盖 --------------------------------------------------
        override_tab = QWidget(self.tab_stack)
        override_layout = QVBoxLayout(override_tab)
        override_layout.setContentsMargins(0, 8, 0, 0)
        override_layout.setSpacing(14)

        self.override_panel = Panel(
            "交易对风控覆盖",
            "按交易对覆盖账户默认的单策略最大名义仓位、ATR 与止盈距离；留空即继承账户默认。",
            override_tab,
        )
        add_override = QPushButton("+ 新增覆盖", self.override_panel)
        add_override.setObjectName("Primary")
        add_override.setCursor(Qt.CursorShape.PointingHandCursor)
        add_override.clicked.connect(self.add_override)
        self.override_panel.add_header_action(add_override)
        self.overrides = DataTable(
            [
                Column("交易对", resize=QHeaderView.ResizeMode.Fixed, width=130),
                Column("单策略仓位上限", resize=QHeaderView.ResizeMode.Fixed, width=160),
                Column("ATR", resize=QHeaderView.ResizeMode.Fixed, width=180),
                Column("止盈", resize=QHeaderView.ResizeMode.Fixed, width=160),
                Column("操作", resize=QHeaderView.ResizeMode.Fixed, width=130),
            ],
            self.override_panel,
            sortable=False,
            row_height=42,
        )
        self.overrides.set_empty_state("暂无交易对覆盖", "所有交易对沿用账户默认风控参数")
        self.override_panel.add_widget(self.overrides, 1)
        override_layout.addWidget(self.override_panel, 1)

        self.tab_stack.addWidget(global_tab)
        self.tab_stack.addWidget(override_tab)

        context.theme.add_listener(self._apply_theme)
        self._sync_enable_state(self.enable_trading.isChecked())
        self._sync_take_profit()
        self._connect_dirty_signals()

    def _on_tab_changed(self, name: str) -> None:
        """切换全局风控与交易对覆盖页签。"""
        self.tab_stack.setCurrentIndex(0 if name == "全局风控" else 1)

    def _connect_dirty_signals(self) -> None:
        """把可编辑控件的变更信号接到未保存标记上。"""
        for box in (
            self.max_position_amount,
            self.max_total_position_amount,
            self.atr_period,
            self.atr_multiplier,
            self.take_profit,
            self.take_profit_atr_multiplier,
            self.breakeven_trigger_atr,
            self.breakeven_fee_buffer_pct,
            self.trailing_stop_atr,
            self.reverse_min_confidence,
            self.reverse_cooldown_minutes,
        ):
            box.valueChanged.connect(self._mark_dirty)
        self.max_position_amount.valueChanged.connect(self._refresh_risk_estimate)
        self.atr_multiplier.valueChanged.connect(self._refresh_risk_estimate)
        for combo in (self.atr_timeframe, self.take_profit_mode):
            combo.currentIndexChanged.connect(self._mark_dirty)
        for toggle in (
            self.enable_trading,
            self.trailing_stop_enabled,
            self.reverse_probe_enabled,
        ):
            toggle.toggled.connect(self._mark_dirty)

    def _mark_dirty(self, *_args: Any) -> None:
        """标记表单存在未保存修改：自动刷新只更新只读区域，不回填表单。"""
        if self._applying:
            return
        self._dirty = True
        self.status.setText(_UNSAVED_HINT)

    def _amount_box(self, minimum: float = 1.0) -> QDoubleSpinBox:
        """创建带千分位的金额输入框（保留 8 位小数）。"""
        box = QDoubleSpinBox(self)
        box.setRange(minimum, 10_000_000)
        box.setDecimals(8)
        box.setSingleStep(100)
        box.setGroupSeparatorShown(True)
        return money_decimals(box)

    def _apply_theme(self, tokens: ThemeTokens) -> None:
        """主题切换后刷新自绘开关。"""
        self.enable_trading.set_tokens(tokens)
        self.stop_loss_enabled.set_tokens(tokens)
        self.reverse_probe_enabled.set_tokens(tokens)

    def _refresh_risk_estimate(self) -> None:
        """根据单策略名义上限、ATR 倍数与当前账户权益动态估算只读单笔止损风险。"""
        max_pos = float(self.max_position_amount.value())
        atr_mult = float(self.atr_multiplier.value())
        # 以典型 1H 加密资产波动率 1.25% / ATR 估算止损幅度，仅作只读参考。
        est_stop_pct = atr_mult * 0.0125
        est_loss = max_pos * est_stop_pct
        if self._account_equity > 0:
            pct = est_loss / self._account_equity * 100.0
            self.risk_estimate_label.setText(
                f"约 {est_loss:,.2f} USDT（占权益约 {pct:.2f}% · 按 {est_stop_pct * 100:.2f}% 参考止损幅度）"
            )
        else:
            self.risk_estimate_label.setText(
                f"约 {est_loss:,.2f} USDT（按 {est_stop_pct * 100:.2f}% 参考止损幅度估算）"
            )

    def _sync_reverse_state(self, enabled: bool) -> None:
        """同步反向研判开关状态徽章与衍生参数未生效提示。"""
        self.reverse_state.set_status("已开启" if enabled else "已关闭", None)
        self.reverse_state.set_tone("success" if enabled else "warning")
        self.reverse_min_confidence.setEnabled(enabled)
        self.reverse_cooldown_minutes.setEnabled(enabled)
        if enabled:
            self.reverse_min_confidence.setToolTip(_REVERSE_CONFIDENCE_HINT)
            self.reverse_cooldown_minutes.setToolTip("同一币种连续两次反向探测的最小冷却时间")
        else:
            disabled_tip = "未生效：当前已关闭「反向探测」，开启后此参数才生效"
            self.reverse_min_confidence.setToolTip(disabled_tip)
            self.reverse_cooldown_minutes.setToolTip(disabled_tip)

    def _sync_enable_state(self, enabled: bool) -> None:
        """同步交易开关状态徽章。"""
        self.enable_state.set_status("已启用" if enabled else "已关闭", None)
        self.enable_state.set_tone("success" if enabled else "warning")

    def _sync_take_profit(self) -> None:
        """固定止盈距离仅在 MANUAL 模式下可编辑。"""
        manual = current_value(self.take_profit_mode) == "MANUAL"
        self.take_profit_field.set_control_enabled(manual)
        self.take_profit_field.set_hint(
            "仅固定距离模式生效" if manual else "切换到固定距离后可填写"
        )

    def add_override(self) -> None:
        """新增交易对覆盖。"""
        if not list(self.context.symbols):
            show_toast(
                self, "请先在交易所配置中添加交易对", self.context.theme.tokens, level="warning"
            )
            return
        self._open_override_dialog(None)

    def _open_override_dialog(self, symbol: str | None) -> None:
        """新增或编辑某个交易对的覆盖。"""
        dialog = RiskOverrideDialog(
            list(self.context.symbols),
            self._last_config,
            self.context.theme.tokens,
            self,
            symbol=symbol,
            override=self._overrides.get(symbol) if symbol else None,
        )
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        target = dialog.selected_symbol()
        if not target:
            error(self, "保存失败", "请选择交易对")
            return
        result = self.context.call(
            "save_risk_override", target, dialog.value(), **self.account_args()
        )
        if not isinstance(result, dict):
            error(self, "保存失败", self.context.last_error_exc or self.context.last_error)
            return
        show_toast(self, f"{target} 风控覆盖已保存", self.context.theme.tokens, level="success")
        self.refresh(force=True)

    def _on_override_action(self, key: str) -> None:
        """分发覆盖表行内操作。"""
        action, _, symbol = key.partition("|")
        if action == "edit":
            self._open_override_dialog(symbol)
        elif action == "clear":
            self._clear_override(symbol)

    def _clear_override(self, symbol: str) -> None:
        """删除交易对覆盖，回到账户默认。"""
        if not confirm(
            self, "清除交易对覆盖", f"删除 {symbol} 的覆盖，恢复账户默认风控？", danger=True
        ):
            return
        result = self.context.call("delete_risk_override", symbol, **self.account_args())
        if not isinstance(result, dict):
            error(self, "清除失败", self.context.last_error_exc or self.context.last_error)
            return
        show_toast(self, f"{symbol} 已恢复账户默认", self.context.theme.tokens, level="success")
        self.refresh(force=True)

    def _render_overrides(self, overrides: dict[str, Any]) -> None:
        """渲染交易对覆盖表；未覆盖字段显示继承值。"""
        self._overrides = {
            str(symbol).upper(): item
            for symbol, item in overrides.items()
            if isinstance(item, dict)
        }
        symbols = sorted(self._overrides)
        rows = [
            [
                symbol,
                _override_amount(self._overrides[symbol], "max_position_amount", self._last_config),
                _override_atr(self._overrides[symbol], self._last_config),
                _override_take_profit(self._overrides[symbol], self._last_config),
                "",
            ]
            for symbol in symbols
        ]
        self.overrides.set_rows(rows)
        for index, symbol in enumerate(symbols):
            cell = InlineActionsCell(
                [
                    InlineAction("编辑", f"edit|{symbol}"),
                    InlineAction("清除", f"clear|{symbol}", "danger"),
                ]
            )
            cell.action_triggered.connect(self._on_override_action)
            self.overrides.set_cell_widget(index, 4, cell, text="")
        if not rows:
            self.overrides.set_empty_state("暂无交易对覆盖", "所有交易对沿用账户默认风控参数")

    def on_account_scope_changed(self) -> None:
        """切换账户后丢弃上一账户的快照与未保存标记，避免回填到错误的账户。"""
        self._last_config = {}
        self._overrides = {}
        self._dirty = False
        self._saved_at_ms = 0
        self.status.setText("修改后保存立即生效")

    def fetch_data(self, client: BackendApiClient) -> Any:
        """后台读取当前账户的风控配置。

        Returns:
            含配置与请求发起时刻的字典；发起时刻用于丢弃保存前的过期响应。
        """
        account_args = self.account_args()
        started_ms = utc_now_ms()
        equity = 0.0
        try:
            acct = client.account(**account_args)
            if isinstance(acct, dict):
                equity = float(acct.get("equity") or acct.get("available") or 0.0)
        except Exception:
            equity = 0.0
        active_cycle = ""
        try:
            ex_id = int(self.context.exchange_id) or None
            acc_id = int(self.context.account_id) or None
            setup_cfg = client.setup_config(exchange_id=ex_id, account_id=acc_id)
            if isinstance(setup_cfg, dict):
                active_cycle = str(setup_cfg.get("scan_profile") or "")
        except Exception:
            active_cycle = ""
        return {
            "config": client.risk_config(**account_args),
            "equity": equity,
            "active_cycle": active_cycle,
            "fetched_at_ms": started_ms,
        }

    def apply_data(self, data: Any) -> None:
        """更新风控页面；未保存的编辑与过期响应都不会覆盖表单。

        页面由主窗口每 10 秒自动刷新一次，回填表单前必须确认用户没有未保存的
        修改，否则正在编辑的内容会被后台配置顶掉。
        """
        if not isinstance(data, dict):
            return
        config = data.get("config") if isinstance(data.get("config"), dict) else {}
        active_cycle = str(data.get("active_cycle") or "").strip().lower()
        if active_cycle:
            self._active_cycle = active_cycle
            labels = {"intraday": "日内", "swing": "波段", "position": "中长线", "custom": "自定义"}
            self.cycle_badge.set_status(
                f"跟随周期：{labels.get(active_cycle, active_cycle)}", "info"
            )
        fetched_at_ms = int(data.get("fetched_at_ms") or 0)
        raw_equity = data.get("equity")
        if isinstance(raw_equity, (int, float)) and raw_equity > 0:
            self._account_equity = float(raw_equity)
        # 保存前发起的请求可能带着旧配置回来，直接丢弃，避免刚保存的内容被改回去。
        stale = bool(config) and 0 < fetched_at_ms < self._saved_at_ms
        if config and not stale:
            self._last_config = dict(config)
            self._apply_global_stop(config)
            if self._dirty:
                self.status.setText(_UNSAVED_HINT)
            else:
                self._apply_config(config)
            overrides = config.get("symbol_overrides")
            self._render_overrides(overrides if isinstance(overrides, dict) else {})
        elif not config:
            self._render_overrides({})

    def _apply_config(self, config: dict[str, Any]) -> None:
        """把配置值写入表单；回填期间不触发未保存标记。"""
        self._applying = True
        try:
            self.max_leverage.setValue(int(config.get("max_leverage", 10)))
            self.max_position_amount.setValue(float(config.get("max_position_amount", "1000")))
            self.max_total_position_amount.setValue(
                float(config.get("max_total_position_amount", "5000"))
            )
            self._refresh_risk_estimate()
            self.atr_timeframe.setCurrentText(str(config.get("atr_timeframe", "1h")))
            self.atr_period.setValue(int(config.get("atr_period", 14)))
            self.atr_multiplier.setValue(float(config.get("atr_multiplier", "2")))
            set_value(self.take_profit_mode, _risk_take_profit_mode(config.get("take_profit_mode")))
            self._sync_take_profit()
            if config.get("take_profit") is not None:
                self.take_profit.setValue(float(config["take_profit"]))
            self.enable_trading.setChecked(bool(config.get("enable_trading")))
            self._sync_enable_state(self.enable_trading.isChecked())
            self.reverse_probe_enabled.setChecked(bool(config.get("reverse_probe_enabled")))
            self._sync_reverse_state(self.reverse_probe_enabled.isChecked())
            confidence = config.get("reverse_min_confidence")
            self.reverse_min_confidence.setValue(
                float(confidence) if confidence not in (None, "") else 0.6
            )
            cooldown = config.get("reverse_cooldown_seconds")
            self.reverse_cooldown_minutes.setValue(round(float(cooldown or 0) / 60))
            self.stop_loss_enabled.setChecked(bool(config.get("stop_loss_enabled", True)))
            self.trailing_stop_enabled.setChecked(bool(config.get("trailing_stop_enabled", True)))
            trigger_atr = config.get("breakeven_trigger_atr")
            self.breakeven_trigger_atr.setValue(
                float(trigger_atr) if trigger_atr not in (None, "") else 1.0
            )
            fee_buffer = config.get("breakeven_fee_buffer")
            self.breakeven_fee_buffer_pct.setValue(
                (float(fee_buffer) * 100.0) if fee_buffer not in (None, "") else 0.10
            )
            trail_atr = config.get("trailing_stop_atr")
            self.trailing_stop_atr.setValue(
                float(trail_atr) if trail_atr not in (None, "") else 1.0
            )
            tp_atr = config.get("take_profit_atr_multiplier")
            self.take_profit_atr_multiplier.setValue(
                float(tp_atr) if tp_atr not in (None, "") else 0.0
            )
        finally:
            self._applying = False

    def _apply_global_stop(self, config: dict[str, Any]) -> None:
        """更新全局停止徽章与按钮；属于只读展示，不受未保存修改影响。"""
        self._global_stop = bool(config.get("global_stop"))
        self.global_stop_state.set_status(
            "全局停止：已停止新开仓" if self._global_stop else "全局停止：正常",
            "warning" if self._global_stop else "success",
        )
        self.kill_button.setText("恢复新开仓" if self._global_stop else "全局停止新开仓")
        self.kill_button.setObjectName("Primary" if self._global_stop else "Danger")
        style = self.kill_button.style()
        if style is not None:
            style.unpolish(self.kill_button)
            style.polish(self.kill_button)

    def reset_form(self) -> None:
        """放弃未保存修改，恢复为最近一次加载的配置。"""
        if self._last_config:
            self._dirty = False
            self._apply_config(self._last_config)
            self.status.setText("已恢复为上次加载的配置")

    def _collect_risk_style_params(self) -> dict[str, Any]:
        """收集当前风控页面的风格参数（不含安全底线字段），供交易方案保存/更新使用。"""
        return {
            "atr_timeframe": self.atr_timeframe.currentText(),
            "atr_period": self.atr_period.value(),
            "atr_multiplier": str(self.atr_multiplier.value()),
            "take_profit_mode": current_value(self.take_profit_mode),
            "take_profit": (
                str(self.take_profit.value())
                if current_value(self.take_profit_mode) == "MANUAL"
                else None
            ),
            "take_profit_atr_multiplier": (
                str(self.take_profit_atr_multiplier.value())
                if self.take_profit_atr_multiplier.value() > 0
                else None
            ),
            "trailing_stop_enabled": self.trailing_stop_enabled.isChecked(),
            "breakeven_trigger_atr": str(self.breakeven_trigger_atr.value()),
            "breakeven_fee_buffer": str(round(self.breakeven_fee_buffer_pct.value() / 100.0, 6)),
            "trailing_stop_atr": str(self.trailing_stop_atr.value()),
            "reverse_probe_enabled": self.reverse_probe_enabled.isChecked(),
            "reverse_min_confidence": str(self.reverse_min_confidence.value()),
            "reverse_cooldown_seconds": int(self.reverse_cooldown_minutes.value() * 60),
        }

    def save(self) -> None:
        """保存配置。"""
        if not confirm(
            self,
            "修改风控参数",
            "风控上限会影响所有策略，确认保存？",
            danger=True,
        ):
            return
        payload = {
            "max_position_amount": self.max_position_amount.value(),
            "max_total_position_amount": self.max_total_position_amount.value(),
            "stop_loss_enabled": True,
            "atr_timeframe": self.atr_timeframe.currentText(),
            "atr_period": self.atr_period.value(),
            "atr_multiplier": self.atr_multiplier.value(),
            "take_profit_mode": current_value(self.take_profit_mode),
            "take_profit": (
                self.take_profit.value()
                if current_value(self.take_profit_mode) == "MANUAL"
                else None
            ),
            "take_profit_atr_multiplier": (
                self.take_profit_atr_multiplier.value()
                if self.take_profit_atr_multiplier.value() > 0
                else None
            ),
            "enable_trading": self.enable_trading.isChecked(),
            "trailing_stop_enabled": self.trailing_stop_enabled.isChecked(),
            "breakeven_trigger_atr": self.breakeven_trigger_atr.value(),
            "breakeven_fee_buffer": round(self.breakeven_fee_buffer_pct.value() / 100.0, 6),
            "trailing_stop_atr": self.trailing_stop_atr.value(),
            "reverse_probe_enabled": self.reverse_probe_enabled.isChecked(),
            "reverse_min_confidence": self.reverse_min_confidence.value(),
            "reverse_cooldown_seconds": int(self.reverse_cooldown_minutes.value() * 60),
        }
        result = self.context.call("update_risk_config", payload, **self.account_args())
        if not isinstance(result, dict):
            error(self, "保存失败", self.context.last_error_exc or self.context.last_error)
            return
        # 同步记忆风格参数到当前扫盘周期对应的方案（下次在信号配置切回该周期时自动还原）
        cycle_map = {
            "intraday": "builtin_intraday",
            "swing": "builtin_swing",
            "position": "builtin_position",
        }
        prof_id = cycle_map.get(self._active_cycle)
        if prof_id:
            self.context.call(
                "update_trading_profile",
                prof_id,
                {"risk_params": self._collect_risk_style_params()},
            )
        self._dirty = False
        self._saved_at_ms = utc_now_ms()
        self.status.setText("已保存，正在刷新…")
        cycle_labels = {"intraday": "日内", "swing": "波段", "position": "中长线"}
        suffix = (
            f"并记忆到「{cycle_labels[self._active_cycle]}」方案"
            if self._active_cycle in cycle_labels
            else ""
        )
        show_toast(self, f"风控配置已保存{suffix}", self.context.theme.tokens, level="success")
        self.refresh(force=True)

    def toggle_kill_switch(self) -> None:
        """切换全局停止。"""
        stopped = self._global_stop
        if not stopped and not confirm(
            self,
            "全局停止",
            "将停止所有策略的新开仓，但撤单、减仓、止损和平仓仍可用。确认？",
            danger=True,
        ):
            return
        result = self.context.call("kill_switch", not stopped, "ui", **self.account_args())
        if not isinstance(result, dict):
            error(self, "操作失败", self.context.last_error_exc or self.context.last_error)
            return
        show_toast(
            self,
            "已恢复新开仓" if stopped else "已全局停止新开仓",
            self.context.theme.tokens,
            level="success",
        )
        self.refresh(force=True)


def _override_amount(item: dict[str, Any], key: str, default: dict[str, Any]) -> str:
    """金额类覆盖值；未设置时显示继承的账户默认。"""
    value = item.get(key)
    if value not in (None, ""):
        return decimal_text(value)
    return f"继承 {decimal_text(default.get(key))}"


def _override_atr(item: dict[str, Any], default: dict[str, Any]) -> str:
    """ATR 覆盖摘要；全未设置时标注继承。"""
    timeframe = item.get("atr_timeframe") or default.get("atr_timeframe")
    period = item.get("atr_period") or default.get("atr_period")
    multiplier = item.get("atr_multiplier") or default.get("atr_multiplier")
    text = f"{timeframe} / {period} / ×{decimal_text(multiplier)}"
    changed = any(
        item.get(key) not in (None, "") for key in ("atr_timeframe", "atr_period", "atr_multiplier")
    )
    return text if changed else f"继承 {text}"


def _override_take_profit(item: dict[str, Any], default: dict[str, Any]) -> str:
    """止盈模式与距离的覆盖摘要。"""
    mode = (
        str(item.get("take_profit_mode") or "").upper()
        or str(default.get("take_profit_mode") or "").upper()
    )
    label = {"MANUAL": "固定距离", "AGENT": "跟随 Agent"}.get(mode, mode or "—")
    if mode == "MANUAL":
        distance = item.get("take_profit")
        if distance in (None, ""):
            distance = default.get("take_profit")
        return f"{label} · {decimal_text(distance)}"
    changed = bool(item.get("take_profit_mode"))
    return label if changed else f"继承 {label}"


__all__ = ["RiskPage"]
