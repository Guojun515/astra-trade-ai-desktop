"""策略创建与编辑向导。"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import shiboken6
from PySide6.QtWidgets import (
    QAbstractSpinBox,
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

from astra_trade.apps.desktop.theme.tokens import ThemeTokens
from astra_trade.apps.desktop.viewmodels.labels import (
    GRID_MODE,
    RISK_TAKE_PROFIT_MODE,
    STRATEGY_MODE,
    TAKE_PROFIT_MODE,
)
from astra_trade.apps.desktop.widgets.combo import ComboBox, current_value, fill_mapping, set_value
from astra_trade.apps.desktop.widgets.forms import money_decimals, set_money_value, style_form
from astra_trade.libs.common.symbols import DEFAULT_EXCHANGE_SYMBOLS

if TYPE_CHECKING:
    from astra_trade.apps.desktop.viewmodels.context import DesktopContext


class StrategyWizard(QDialog):
    """策略创建与编辑对话框（单页表单）。"""

    def __init__(
        self,
        tokens: ThemeTokens,
        parent: QWidget | None = None,
        *,
        initial_symbol: str | None = None,
        strategy: dict[str, Any] | None = None,
        context: DesktopContext | None = None,
    ) -> None:
        """创建向导；传入策略时进入编辑模式。"""
        super().__init__(parent)
        editing = strategy is not None
        self._editing = editing
        self._agent_strategy = str((strategy or {}).get("source") or "").upper() == "AGENT"
        self._strategy_id = ""
        self._context = context
        self._contract_request = 0
        self._contract_ready = context is None
        self._risk_ready = context is None
        self._max_order_amount = 0.0
        self._max_leverage = 0
        self._max_position_amount = 0.0
        self._risk_default: dict[str, Any] = {}
        self._risk_overrides: dict[str, dict[str, Any]] = {}
        self._leverage_by_symbol: dict[str, int] = {}
        self._amount_over_limit = False
        self._symbols_available = False
        self.setWindowTitle("编辑策略" if editing else "创建策略")
        self.setMinimumWidth(520)
        self.setModal(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(16)

        title = QLabel("编辑策略" if editing else "创建策略", self)
        title.setObjectName("DialogTitle")
        if editing and self._agent_strategy:
            subtitle_text = (
                "Agent 策略的止盈模式与距离由风控管理统一决定；"
                "交易对、模式、强制止损与合约面值不可修改。"
            )
        elif editing:
            subtitle_text = "修改未启动策略的参数；交易对、模式、强制止损与合约面值不可修改。"
        else:
            subtitle_text = (
                "合约面值自动从交易所获取；预算取风控单策略最大名义仓位；"
                "止损保护默认开启且不可关闭。"
            )
        subtitle = QLabel(subtitle_text, self)
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(subtitle)

        form = QFormLayout()
        self._form = form
        self.name = QLineEdit(self)
        self.name.setPlaceholderText("例如：BTC 趋势")
        self.symbol = ComboBox(self)
        available_symbols = (
            list(context.symbols) if context is not None else list(DEFAULT_EXCHANGE_SYMBOLS)
        )
        self.symbol.addItems(available_symbols)
        self._symbols_available = bool(available_symbols)
        self.symbol.setToolTip("可选币种来自当前交易所的币种管理")
        if not available_symbols:
            self.symbol.addItem("请先在交易所配置中添加币种")
        if initial_symbol and initial_symbol not in {
            self.symbol.itemText(index) for index in range(self.symbol.count())
        }:
            self.symbol.addItem(initial_symbol)
        if initial_symbol:
            self.symbol.setCurrentText(initial_symbol)
        self.mode = ComboBox(self)
        fill_mapping(self.mode, STRATEGY_MODE)
        self.budget = QDoubleSpinBox(self)
        self.budget.setRange(1, 10_000_000)
        self.budget.setDecimals(8)
        self.budget.setValue(1000)
        money_decimals(self.budget)
        # 预算统一取风控『单策略最大名义仓位』，不允许在策略里单独设置。
        self.budget.setReadOnly(True)
        self.budget.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.budget.setToolTip("由风控『单策略最大名义仓位』统一决定")
        form.addRow("策略名称", self.name)
        form.addRow("交易对", self.symbol)
        form.addRow("模式", self.mode)
        form.addRow("预算 (USDT)", self.budget)

        self.direction = ComboBox(self)
        fill_mapping(self.direction, {"long": "做多", "short": "做空"})
        self.direction.setToolTip("手工选择做多或做空；AI 策略由 Agent 根据决策自动创建")
        self.amount = QDoubleSpinBox(self)
        self.amount.setRange(1, 1_000_000)
        self.amount.setDecimals(8)
        self.amount.setValue(100)
        money_decimals(self.amount)
        self.amount_hint = QLabel(self)
        self.amount_hint.setObjectName("Muted")
        self.amount_hint.setWordWrap(True)
        self.leverage = QSpinBox(self)
        self.leverage.setRange(1, 125)
        self.leverage.setValue(3)
        # 杠杆统一由账户-合约配置决定，策略里只读展示。
        self.leverage.setReadOnly(True)
        self.leverage.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.leverage.setToolTip("由账户杠杆配置决定；修改请到「交易所 → 下属账户 → 杠杆」")
        self.contract_size = QDoubleSpinBox(self)
        self.contract_size.setDecimals(6)
        self.contract_size.setRange(0.000001, 1000)
        self.contract_size.setValue(1)
        self.contract_size.setEnabled(False)
        self.contract_status = QLabel("正在读取交易所合约规则…", self)
        self.contract_status.setObjectName("Muted")
        self.contract_status.setWordWrap(True)
        self.take_profit_mode = ComboBox(self)
        fill_mapping(
            self.take_profit_mode,
            RISK_TAKE_PROFIT_MODE if self._agent_strategy else TAKE_PROFIT_MODE,
        )
        self.take_profit_distance = QDoubleSpinBox(self)
        self.take_profit_distance.setRange(0, 10_000_000)
        self.take_profit_distance.setDecimals(8)
        money_decimals(self.take_profit_distance)
        form.addRow("交易方向", self.direction)
        form.addRow("保证金金额", self.amount)
        form.addRow("杠杆", self.leverage)
        form.addRow("名义金额", self.amount_hint)
        form.addRow("合约面值", self.contract_size)
        form.addRow("合约规则", self.contract_status)
        form.addRow("止盈模式", self.take_profit_mode)
        form.addRow("止盈距离", self.take_profit_distance)

        self.grid_mode = ComboBox(self)
        fill_mapping(self.grid_mode, GRID_MODE)
        self.lower = QDoubleSpinBox(self)
        self.lower.setRange(0.000001, 10_000_000)
        self.lower.setDecimals(8)
        self.lower.setValue(90000)
        money_decimals(self.lower)
        self.upper = QDoubleSpinBox(self)
        self.upper.setRange(0.000001, 10_000_000)
        self.upper.setDecimals(8)
        self.upper.setValue(100000)
        money_decimals(self.upper)
        self.grid_count = QSpinBox(self)
        self.grid_count.setRange(2, 200)
        self.grid_count.setValue(10)
        self.quantity = QDoubleSpinBox(self)
        self.quantity.setDecimals(8)
        self.quantity.setRange(0.000001, 1_000_000)
        self.quantity.setValue(1)
        money_decimals(self.quantity)
        self.stop_multiplier = QDoubleSpinBox(self)
        self.stop_multiplier.setRange(0.1, 20)
        self.stop_multiplier.setValue(2.0)
        form.addRow("GRID 模式", self.grid_mode)
        form.addRow("网格下限", self.lower)
        form.addRow("网格上限", self.upper)
        form.addRow("网格数量", self.grid_count)
        form.addRow("单格数量", self.quantity)
        form.addRow("整体止损 ATR 倍数", self.stop_multiplier)
        style_form(form)

        layout.addLayout(form)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch(1)
        cancel = QPushButton("取消", self)
        cancel.clicked.connect(self.reject)
        create = QPushButton("保存修改" if editing else "创建策略", self)
        create.setObjectName("Primary")
        create.setDefault(True)
        create.setEnabled(False)
        create.clicked.connect(self.accept)
        self._submit_button = create
        buttons.addWidget(cancel)
        buttons.addWidget(create)
        layout.addLayout(buttons)

        self.mode.currentIndexChanged.connect(self._sync_mode)
        self.take_profit_mode.currentIndexChanged.connect(self._sync_take_profit)
        self.amount.valueChanged.connect(self._sync_amount_limit)
        self.leverage.valueChanged.connect(self._sync_amount_limit)
        if strategy is not None:
            self._load_strategy(strategy)
        self._sync_mode()
        self._sync_take_profit()
        if self._agent_strategy:
            # Agent 策略的止盈配置由风控管理统一决定，编辑时只读展示。
            self.take_profit_mode.setEnabled(False)
            self.take_profit_distance.setEnabled(False)
        self.symbol.currentTextChanged.connect(self._reload_contract)
        self.symbol.currentTextChanged.connect(self._apply_symbol_leverage)
        self.symbol.currentTextChanged.connect(self._apply_risk_limits)
        self._reload_contract()
        self._sync_amount_limit()
        self._load_risk_limits()

    def accept(self) -> None:
        """合约规则读取成功且名义金额未超限时才允许提交。"""
        if self._context is not None and not self._contract_ready:
            return
        if self._amount_over_limit:
            return
        super().accept()

    def _reload_contract(self) -> None:
        """按当前交易对异步读取交易所合约规格。"""
        self._contract_request += 1
        request = self._contract_request
        symbol = self.symbol.currentText()
        if self._context is not None and not self._context.symbols and not self._editing:
            self._set_contract_error("请先在交易所配置中添加币种")
            return
        self._contract_ready = False
        self._sync_submit_state()
        self.contract_size.setEnabled(False)
        self.contract_status.setText("正在读取交易所合约规则…")
        if self._context is None:
            self._contract_ready = True
            self._sync_submit_state()
            self.contract_status.setText("未连接后台，将使用当前合约面值")
            return

        def fetch(client: Any) -> dict[str, Any]:
            return client.contract_info(
                symbol,
                timeout=5.0,
                account_id=self._context.account_id,
            )

        def success(data: dict[str, Any]) -> None:
            if not self._contract_result_is_current(request, symbol):
                return
            value = _number(data.get("contract_size"), 0)
            if value <= 0:
                self._set_contract_error("交易所未返回有效的合约面值")
                return
            if data.get("tradable") is False:
                self._set_contract_error("该合约当前不可交易")
                return
            self.contract_size.setValue(value)
            self._contract_ready = True
            self._sync_submit_state()
            self.contract_status.setText(f"交易所合约面值：{value:g} / 张（自动获取）")

        def failure(message: str) -> None:
            if self._contract_result_is_current(request, symbol):
                self._set_contract_error(f"合约规则读取失败：{message}")

        self._context.fetch_async(fetch, success, failure)

    def _contract_result_is_current(self, request: int, symbol: str) -> bool:
        """忽略已关闭对话框或已切换交易对的过期请求结果。"""
        return (
            shiboken6.isValid(self)
            and request == self._contract_request
            and symbol == self.symbol.currentText()
        )

    def _set_contract_error(self, message: str) -> None:
        """显示合约规则错误并保持提交禁用。"""
        self._contract_ready = False
        self._sync_submit_state()
        self.contract_status.setText(message)

    def _load_risk_limits(self) -> None:
        """读取当前账户风控上限，用于校验名义金额与收敛默认值。

        读取失败不阻塞创建：Worker 在真正下单前仍会执行风控校验。
        """
        context = self._context
        if context is None:
            self._risk_ready = True
            return

        def fetch(client: Any) -> dict[str, Any]:
            risk = client.risk_config(account_id=context.account_id or None)
            leverages: dict[str, Any] = {}
            if context.account_id:
                leverages = client.exchange_leverages(context.account_id)
            return {"risk": risk, "leverages": leverages}

        def success(data: dict[str, Any]) -> None:
            if not shiboken6.isValid(self):
                return
            risk = data.get("risk") if isinstance(data.get("risk"), dict) else {}
            leverages = data.get("leverages") if isinstance(data.get("leverages"), dict) else {}
            raw_overrides = risk.get("symbol_overrides")
            self._risk_default = dict(risk)
            self._risk_overrides = {
                str(symbol).upper(): item
                for symbol, item in (raw_overrides or {}).items()
                if isinstance(item, dict)
            }
            self._leverage_by_symbol = _leverage_map(leverages)
            self._risk_ready = True
            self._apply_risk_limits()
            self._apply_symbol_leverage()

        def failure(_message: str) -> None:
            if not shiboken6.isValid(self):
                return
            self._risk_ready = True
            self._sync_amount_limit()

        context.fetch_async(fetch, success, failure)

    def _apply_risk_defaults(self) -> None:
        """按风控上限同步策略预算并收敛新建策略的默认杠杆与保证金。"""
        if self._max_position_amount > 0:
            set_money_value(self.budget, self._max_position_amount)
        if self._editing:
            return
        if self._max_leverage > 0:
            self.leverage.setValue(min(self.leverage.value(), self._max_leverage))
        if self._max_order_amount > 0:
            cap = self._max_order_amount / max(1, self.leverage.value())
            # 先放宽小数位，否则 100/3 会被 2 位小数截成 33.33。
            set_money_value(self.amount, min(self.amount.value(), max(1.0, cap)))

    def _apply_risk_limits(self) -> None:
        """按当前交易对合并账户默认与币种覆盖，刷新上限与预览。"""
        base = dict(self._risk_default)
        override = self._risk_overrides.get(self.symbol.currentText().strip().upper(), {})
        base.update({key: value for key, value in override.items() if value not in (None, "")})
        self._max_order_amount = _number(base.get("max_order_amount"), 0)
        self._max_leverage = int(_number(base.get("max_leverage"), 0))
        self._max_position_amount = _number(base.get("max_position_amount"), 0)
        self._apply_risk_defaults()
        self._sync_amount_limit()

    def _apply_symbol_leverage(self) -> None:
        """杠杆跟随账户-合约配置：切换交易对或配置回填时刷新只读值。"""
        symbol = self.symbol.currentText().strip().upper()
        rate = self._leverage_by_symbol.get(symbol)
        if not rate:
            return
        if self.leverage.value() != rate:
            self.leverage.setValue(rate)
        self._sync_amount_limit()

    def _sync_amount_limit(self) -> None:
        """校验「保证金 × 杠杆」是否超过风控单笔名义金额上限。"""
        direct = current_value(self.mode) == "DIRECT"
        notional = self.amount.value() * max(1, self.leverage.value())
        self._amount_over_limit = bool(
            direct and self._max_order_amount > 0 and notional > self._max_order_amount + 1e-9
        )
        if direct:
            text = f"名义金额 {notional:,.2f} USDT"
            if self._max_order_amount > 0:
                text += f" / 单笔上限 {self._max_order_amount:,.2f} USDT"
            self.amount_hint.setText(text)
            tone = "Danger" if self._amount_over_limit else "Muted"
            if self.amount_hint.objectName() != tone:
                self.amount_hint.setObjectName(tone)
                self.amount_hint.style().unpolish(self.amount_hint)
                self.amount_hint.style().polish(self.amount_hint)
        self._sync_submit_state()

    def _sync_submit_state(self) -> None:
        """汇总合约、账户与风控状态，决定提交按钮是否可用。"""
        self._submit_button.setEnabled(
            self._contract_ready
            and self._risk_ready
            and not self._amount_over_limit
            and (self._symbols_available or self._editing)
        )

    def _load_strategy(self, strategy: dict[str, Any]) -> None:
        """把策略详情回填到表单，并锁定不可修改的标识字段。"""
        self._strategy_id = str(strategy.get("strategy_id") or "")
        self.name.setText(str(strategy.get("name") or ""))
        symbol = str(strategy.get("symbol") or "BTC-USDT")
        if self.symbol.findText(symbol) < 0:
            self.symbol.addItem(symbol)
        self.symbol.setCurrentText(symbol)
        self.symbol.setEnabled(False)
        set_value(self.mode, str(strategy.get("mode") or "DIRECT"))
        self.mode.setEnabled(False)
        self.budget.setValue(_number(strategy.get("budget"), self.budget.value()))

        direct = strategy.get("direct")
        if isinstance(direct, dict):
            direction = str(direct.get("direction") or "long")
            if direction not in {"long", "short"}:
                # 兼容历史 AI 方向策略：不再提供该选项，编辑保存时转为手工方向。
                direction = "long"
                self.direction.setToolTip(
                    "原 AI 方向已停用，当前回填为做多；保存后策略将使用手工方向"
                )
            set_value(self.direction, direction)
            set_money_value(self.amount, _number(direct.get("amount"), self.amount.value()))
            self.leverage.setValue(int(_number(direct.get("leverage"), self.leverage.value())))
            self.contract_size.setValue(
                _number(direct.get("contract_size"), self.contract_size.value())
            )
            set_value(
                self.take_profit_mode,
                _take_profit_mode_value(direct.get("take_profit_mode"), self._agent_strategy),
            )
            set_money_value(
                self.take_profit_distance,
                _number(direct.get("take_profit_distance"), 0),
            )

        grid = strategy.get("grid")
        if isinstance(grid, dict):
            set_value(self.grid_mode, str(grid.get("grid_mode") or "NEUTRAL"))
            self.lower.setValue(_number(grid.get("lower_price"), self.lower.value()))
            self.upper.setValue(_number(grid.get("upper_price"), self.upper.value()))
            self.grid_count.setValue(int(_number(grid.get("grid_count"), self.grid_count.value())))
            set_money_value(
                self.quantity,
                _number(grid.get("quantity_per_grid"), self.quantity.value()),
            )
            self.stop_multiplier.setValue(
                _number(grid.get("stop_atr_multiplier"), self.stop_multiplier.value())
            )
            self.contract_size.setValue(
                _number(grid.get("contract_size"), self.contract_size.value())
            )
            set_value(
                self.take_profit_mode,
                _take_profit_mode_value(grid.get("take_profit_mode"), self._agent_strategy),
            )
            self.take_profit_distance.setValue(_number(grid.get("take_profit_distance"), 0))

    def _set_row_visible(self, field: QWidget, visible: bool) -> None:
        """按需显示/隐藏表单行。"""
        field.setVisible(visible)
        label = self._form.labelForField(field)
        if label is not None:
            label.setVisible(visible)
        self._form.invalidate()

    def _sync_mode(self) -> None:
        """按直接交易 / 网格交易显示对应参数。"""
        direct = current_value(self.mode) == "DIRECT"
        for field in (self.direction, self.amount, self.leverage, self.amount_hint):
            self._set_row_visible(field, direct)
        for field in (
            self.grid_mode,
            self.lower,
            self.upper,
            self.grid_count,
            self.quantity,
            self.stop_multiplier,
        ):
            self._set_row_visible(field, not direct)
        self._sync_amount_limit()

    def _sync_take_profit(self) -> None:
        """仅固定距离止盈需要填写距离。"""
        self._set_row_visible(
            self.take_profit_distance, current_value(self.take_profit_mode) == "MANUAL"
        )

    def payload(self) -> dict[str, Any]:
        """生成创建或编辑策略请求体。"""
        mode = current_value(self.mode)
        payload: dict[str, Any] = {
            "name": self.name.text().strip() or f"{mode} {self.symbol.currentText()}",
            "symbol": self.symbol.currentText(),
            "mode": mode,
            "budget": self.budget.value(),
            "contract_size": self.contract_size.value(),
            "auto_start": False,
        }
        if self._strategy_id:
            payload["strategy_id"] = self._strategy_id
        # Agent 策略不提交止盈字段，由 Worker 继承风控管理当前配置。
        if not self._agent_strategy:
            payload["take_profit_mode"] = current_value(self.take_profit_mode)
            if current_value(self.take_profit_mode) == "MANUAL":
                payload["take_profit_distance"] = self.take_profit_distance.value()
        if mode == "DIRECT":
            payload.update(
                {
                    "direction": current_value(self.direction),
                    "amount": self.amount.value(),
                    "leverage": self.leverage.value(),
                }
            )
        else:
            payload.update(
                {
                    "grid_mode": current_value(self.grid_mode),
                    "lower_price": self.lower.value(),
                    "upper_price": self.upper.value(),
                    "grid_count": self.grid_count.value(),
                    "quantity_per_grid": self.quantity.value(),
                    "stop_atr_multiplier": self.stop_multiplier.value(),
                }
            )
        return payload


def _leverage_map(payload: dict[str, Any]) -> dict[str, int]:
    """从账户杠杆接口返回中提取 交易对 → 期望杠杆。"""
    raw_items = payload.get("items")
    items = raw_items if isinstance(raw_items, list) else []
    result: dict[str, int] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        symbol = str(item.get("symbol") or "").strip().upper()
        rate = int(_number(item.get("lever_rate"), 0))
        if symbol and rate > 0:
            result[symbol] = rate
    return result


def _number(value: Any, default: float) -> float:
    """把 API 数值转换为浮点数；缺失或非法时使用默认值。"""
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _take_profit_mode_value(value: Any, agent_strategy: bool) -> str:
    """回填止盈模式；Agent 策略只允许 MANUAL / AGENT，历史 NONE 归一为 AGENT。"""
    mode = str(value or "").upper()
    if agent_strategy:
        return mode if mode in {"MANUAL", "AGENT"} else "AGENT"
    return mode or "NONE"


__all__ = ["StrategyWizard"]
