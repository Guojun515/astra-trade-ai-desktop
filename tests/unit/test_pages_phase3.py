"""第三阶段配置与风控页面无头冒烟测试。"""

from __future__ import annotations

import importlib.util

import pytest

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None,
    reason="未安装 PySide6（uv sync --extra ui）",
)


def _app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_collapsible_card_toggle_and_animation_api() -> None:
    """验证可折叠卡片的展开状态、按钮文案与切换信号。"""
    from astra_trade.desktop.components.common.collapsible_card import CollapsibleCard

    app = _app()
    card = CollapsibleCard("测试卡片")
    assert card.is_expanded()
    card.set_expanded(False, animated=False)
    assert not card.is_expanded()
    assert "展开" in card.toggle_button.text()
    card.set_expanded(True, animated=False)
    assert card.is_expanded()
    assert "收起" in card.toggle_button.text()

    events: list[bool] = []
    card.toggled.connect(events.append)
    card.toggle_button.click()
    app.processEvents()
    assert events == [False]
    card.deleteLater()
    app.processEvents()


def test_header_action_click_does_not_toggle_card() -> None:
    """验证点卡片头部的动作按钮不会连带展开或收起卡片。"""
    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QPushButton

    from astra_trade.desktop.components.common.collapsible_card import CollapsibleCard

    app = _app()
    card = CollapsibleCard("交易所配置")
    card.resize(640, 320)
    button = QPushButton("测试连接", card)
    card.add_header_action(button)
    card.show()
    app.processEvents()
    assert card.is_expanded()

    def press(point: QPoint) -> None:
        """在头部坐标系里模拟一次左键按下。"""
        card._on_header_press(
            QMouseEvent(
                QEvent.Type.MouseButtonPress,
                QPointF(point),
                QPointF(point),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
        )

    # 按在快捷按钮上：只触发按钮，不改折叠状态。
    press(button.mapTo(card._header, button.rect().center()))
    assert card.is_expanded()
    # 按在头部空白处：仍然可以切换。
    press(QPoint(4, card._header.height() // 2))
    assert not card.is_expanded()
    card.deleteLater()
    app.processEvents()


def test_chip_group_multi_select() -> None:
    """验证胶囊复选框组的多选语义。"""
    from astra_trade.desktop.components.common.chip_group import ChipGroup

    app = _app()
    group = ChipGroup([("DIRECT", "直接交易 DIRECT"), ("GRID", "网格交易 GRID")])
    assert group.selected_values() == []
    group.set_selected(["GRID"])
    assert group.selected_values() == ["GRID"]
    group.set_selected(["DIRECT", "GRID"])
    assert group.selected_values() == ["DIRECT", "GRID"]
    group.deleteLater()
    app.processEvents()


def test_master_list_item_selection() -> None:
    """验证主列表项的选中态属性。"""
    from astra_trade.desktop.components.common.master_list import MasterListItem

    app = _app()
    item = MasterListItem("htx", "HTX")
    seen: list[str] = []
    item.clicked.connect(seen.append)
    item.set_selected(True)
    assert item.property("selected") == "true"
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    QTest.mouseClick(item, Qt.MouseButton.LeftButton)
    assert seen == ["htx"]
    item.deleteLater()
    app.processEvents()


def test_message_dialog_structure() -> None:
    """验证消息弹窗的图标语义、详情折叠与中文按钮。"""
    from astra_trade.desktop.components.common.message_dialog import MessageDialog

    app = _app()
    dialog = MessageDialog(
        title="创建策略失败",
        message="止盈距离必须大于 0，请检查填写内容。",
        tone="error",
        detail="HTTP 400 · POST http://127.0.0.1:8100/api/strategies",
    )
    assert dialog._icon.property("tone") == "error"
    assert dialog._detail_box is not None and dialog._detail_box.isHidden()
    dialog._toggle.click()
    assert not dialog._detail_box.isHidden()
    assert "收起" in dialog._toggle.text()
    ok = dialog.add_button("我知道了", object_name="Primary", result=1, default=True)
    assert ok.text() == "我知道了"
    dialog.deleteLater()

    confirm_dialog = MessageDialog(title="删除账户", message="确认？", tone="warning")
    confirm_dialog.add_button("取消", object_name="Ghost", result=0, default=True)
    confirm_dialog.add_button("确认", object_name="Danger", result=1)
    buttons = confirm_dialog.findChildren(
        __import__("PySide6.QtWidgets", fromlist=["QPushButton"]).QPushButton
    )
    assert [button.text() for button in buttons] == ["取消", "确认"]
    confirm_dialog.deleteLater()
    app.processEvents()


def test_message_dialog_note_line() -> None:
    """验证正文下方的灰色小字（服务名等补充说明）单行显示并撑开弹窗。"""
    from astra_trade.desktop.components.common.message_dialog import MessageDialog

    app = _app()
    note_text = "将停止：后台服务、AI 研判、交易执行（含止损监控）"
    dialog = MessageDialog(
        title="退出程序",
        message="退出将停止后台服务与自动交易，确认退出？",
        note=note_text,
        tone="warning",
    )
    note = dialog.findChild(
        __import__("PySide6.QtWidgets", fromlist=["QLabel"]).QLabel,
        "MessageNote",
    )
    assert note is not None
    assert "后台服务" in note.text()
    assert "交易执行" in note.text()
    assert "Supervisor" not in note.text()
    # 单行不换行；弹窗宽度覆盖小字宽度。
    assert note.wordWrap() is False
    note_hint = note.fontMetrics().horizontalAdvance(note_text)
    assert dialog.width() >= note_hint
    dialog.deleteLater()
    app.processEvents()


_EXCHANGES = [
    {
        "exchange_id": 1,
        "exchange_code": "htx",
        "exchange_no": "htx-1",
        "exchange_name": "HTX 主账户",
        "rest_host": "https://api.htx.com",
        "enabled": True,
        "is_default": True,
        "demo": False,
        "has_credentials": True,
        "api_key_hint": "ab****cd",
        "extra": {"trade_modes": ["DIRECT"]},
    },
    {
        "exchange_id": 2,
        "exchange_code": "htx",
        "exchange_no": "htx-2",
        "exchange_name": "",
        "rest_host": "",
        "enabled": True,
        "is_default": False,
        "demo": True,
        "has_credentials": False,
        "api_key_hint": "",
        "extra": {},
    },
]

_ACCOUNTS = [
    {
        "account_id": 11,
        "exchange_id": 1,
        "account_code": "htx-1-futures",
        "account_name": "HTX 合约",
        "account_type": "futures",
        "margin_mode": "cross",
        "position_mode": "single_side",
        "demo": False,
        "demo_balance": "0",
        "enabled": True,
        "trading_enabled": True,
        "is_default": True,
        "extra": {},
    },
    {
        "account_id": 21,
        "exchange_id": 2,
        "account_code": "htx-2-futures",
        "account_name": "HTX 备用",
        "account_type": "futures",
        "margin_mode": "cross",
        "position_mode": "single_side",
        "demo": True,
        "demo_balance": "10000.00",
        "enabled": True,
        "trading_enabled": False,
        "is_default": True,
        "extra": {},
    },
]


def test_exchange_page_master_detail() -> None:
    """验证交易所主列表、配置卡默认收起与下属账户行内操作。"""
    from astra_trade.desktop.components.common.inline_actions import InlineActionsCell
    from astra_trade.desktop.components.common.status_badge import StatusBadge
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.exchange.exchange import ExchangePage

    app = _app()
    context = DesktopContext()
    page = ExchangePage(context)
    page.apply_data({"exchanges": _EXCHANGES, "accounts": _ACCOUNTS, "account": {}})
    assert set(page._rows) == {1, 2}
    assert page._selected == 1
    # 连接地址由系统固定，页面不暴露编辑入口。
    assert not hasattr(page, "rest_host")
    # 配置卡默认收起；展开后可直接编辑对接参数与凭证。
    assert not page.config_card.is_expanded()
    assert page.exchange_no.text() == "htx-1"
    assert page.exchange_name.text() == "HTX 主账户"
    assert page.request_timeout_seconds.value() == 10.0
    assert page.enabled.isChecked() is True
    assert page.demo.currentData() is False
    assert page.is_default.currentData() is True
    assert not page.api_key.isHidden()
    # 真实交易所的凭证带红色星号（颜色由 QSS 提供，文字不含星号）。
    assert page.api_key_label.required is True
    assert page.api_secret_label.required is True
    assert page.api_key_label.text() == "API Key"
    assert page.api_key_label.mark.isHidden() is False
    assert page.api_key.isEnabled()
    assert page.demo_mode_hint.isHidden()
    assert not hasattr(page, "demo_hint")
    assert not page.config_delete.isHidden()
    assert set(page._account_cards) == {11}
    card = page._account_cards[11]
    assert isinstance(card.summary_left[0], StatusBadge)
    assert card.summary_left[1].text() == "HTX 合约"
    assert card.summary_right[0].text() == "默认"
    assert card.summary_right[1].text() == "允许交易"
    assert card.columns[0].content.text() == "全仓 · 单向持仓"
    # 非模拟交易所的账户不展示模拟资金，也不提供充值动作。
    assert card.columns[1].content.text() == "—"
    actions = card.actions
    assert isinstance(actions, InlineActionsCell)
    assert actions.button("edit|11") is not None
    assert actions.button("default|11") is not None
    assert actions.button("delete|11") is not None
    assert actions.button("deposit|11") is None
    assert actions.button("delete|11").property("tone") == "danger"
    assert actions.button("default|11").isEnabled() is False

    page.edit_exchange()
    assert page.config_card.is_expanded()

    # 测试连接只写文案与提示，不应改变配置卡展开状态。
    page.edit_exchange()
    page._notify_test_result("连接失败：未配置 HTX API Key/Secret", ok=False)
    assert page.config_card.is_expanded()
    page._collapse_config()
    page._notify_test_result("连接失败：未配置 HTX API Key/Secret", ok=False)
    assert not page.config_card.is_expanded()
    assert page.config_hint.text() == "连接失败：未配置 HTX API Key/Secret"

    page._select("2")
    assert not page.config_card.is_expanded()
    assert page.exchange_no.text() == "htx-2"
    assert page.demo.currentData() is True
    # 勾选模拟盘不改变表单结构（不插/删行），只把星号置灰。
    assert not page.api_key.isHidden()
    assert not page.api_secret.isHidden()
    assert page.api_key_label.required is False
    assert page.api_secret_label.required is False
    assert page.api_key_label.mark.isHidden() is False
    assert page.api_key_label.mark.property("required") == "false"
    assert not page.api_key.isEnabled()
    assert not page.api_secret.isEnabled()
    assert not page.copy_key_button.isEnabled()
    assert not page.secret_toggle.isEnabled()
    assert not page.demo_mode_hint.isHidden()
    assert not hasattr(page, "demo_hint")
    assert set(page._account_cards) == {21}
    # 模拟交易所的账户展示虚拟资金，并可充入金额。
    demo_card = page._account_cards[21]
    assert demo_card.columns[1].content.text() == "10,000.00 USDT"
    assert demo_card.summary_right[1].text() == "禁止交易"
    demo_actions = demo_card.actions
    assert isinstance(demo_actions, InlineActionsCell)
    assert demo_actions.button("deposit|21") is not None
    page.deleteLater()
    context.close()
    app.processEvents()


def test_exchange_page_cash_flow_action_only_on_demo_accounts() -> None:
    """资金流水入口只出现在模拟账户上，真实账户没有可查的本地流水。"""
    from astra_trade.desktop.components.common.inline_actions import InlineActionsCell
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.exchange.exchange import ExchangePage

    app = _app()
    context = DesktopContext()
    page = ExchangePage(context)
    page.apply_data({"exchanges": _EXCHANGES, "accounts": _ACCOUNTS, "account": {}})
    page._select("2")

    demo_actions = page._account_cards[21].actions
    assert isinstance(demo_actions, InlineActionsCell)
    # 模拟账户既能充入，也能核对流水。
    assert demo_actions.button("deposit|21") is not None
    assert demo_actions.button("cashflow|21") is not None

    page._select("1")
    real_actions = page._account_cards[11].actions
    assert isinstance(real_actions, InlineActionsCell)
    assert real_actions.button("cashflow|11") is None
    page.deleteLater()
    context.close()
    app.processEvents()


def test_exchange_test_result_formats_amounts() -> None:
    """测试连接的成功提示统一金额格式，不出现 18 位小数。"""
    from astra_trade.desktop.views.config.exchange.exchange import _test_result_text

    text = _test_result_text(
        {
            "ok": True,
            "equity": "15419.200000000000000000",
            "available": "15419.200000000000000000",
        }
    )
    assert text == "连接成功：权益 15,419.20 USDT，可用 15,419.20 USDT"
    # 缺值时占位，不会报错。
    assert "--" in _test_result_text({"ok": True})


def test_exchange_account_dialog_omits_fixed_endpoints() -> None:
    """验证账户表单不再暴露由系统固定的连接地址。"""
    from astra_trade.desktop.views.config.exchange.exchange_account_dialog import (
        ExchangeAccountDialog,
    )

    app = _app()
    dialog = ExchangeAccountDialog(None, exchange_id=7)
    payload = dialog.payload()
    assert "rest_host" not in payload
    assert "ws_public_url" not in payload
    assert "ws_private_url" not in payload
    assert payload["exchange_id"] == 7
    assert payload["account_type"] == "futures"
    assert not hasattr(dialog, "rest_host")
    dialog.deleteLater()
    app.processEvents()


def test_exchange_dialog_exposes_demo_switch() -> None:
    """验证模拟开关位于交易所选择后，且模拟盘无需填写凭证。"""
    from PySide6.QtWidgets import QLayout, QWidget

    from astra_trade.desktop.views.config.exchange.exchange_account_dialog import ExchangeDialog

    def _layout_widgets(layout: QLayout | None) -> set[QWidget]:
        widgets: set[QWidget] = set()
        if layout is None:
            return widgets
        for index in range(layout.count()):
            item = layout.itemAt(index)
            if item is None:
                continue
            widget = item.widget()
            if widget is not None:
                widgets.add(widget)
            elif item.layout() is not None:
                widgets.update(_layout_widgets(item.layout()))
        return widgets

    app = _app()
    dialog = ExchangeDialog(None)
    dialog.show()
    app.processEvents()
    assert dialog.exchange_no.isHidden()
    assert not [
        child
        for child in dialog.children()
        if isinstance(child, QWidget)
        and child.isVisibleTo(dialog)
        and child not in _layout_widgets(dialog.layout())
    ]
    assert dialog.demo.currentData() is False
    assert not dialog.exchange_code.isEnabled()
    assert not dialog.api_key.isHidden()
    assert not dialog.api_secret.isHidden()

    # 切换模拟盘不改表单结构，只把星号置灰（不隐藏）并禁用凭证输入。
    dialog.demo.setCurrentIndex(1)
    assert not dialog.api_key.isHidden()
    assert not dialog.api_key.isEnabled()
    assert not dialog.api_secret.isEnabled()
    assert not dialog.demo_mode_hint.isHidden()
    assert dialog.api_key_label.required is False
    assert dialog.api_secret_label.required is False
    assert dialog.api_key_label.mark.isHidden() is False
    assert dialog.api_key_label.mark.property("required") == "false"
    assert not hasattr(dialog, "credentials_hint")
    payload = dialog.payload()
    assert payload["demo"] is True
    assert "api_key" not in payload

    # 切回实盘恢复红色星号与输入能力。
    dialog.demo.setCurrentIndex(0)
    assert dialog.api_key_label.required is True
    assert dialog.api_key_label.mark.property("required") == "true"
    assert dialog.api_key_label.mark.isHidden() is False
    assert dialog.api_key.isEnabled()
    assert dialog.demo_mode_hint.isHidden()
    dialog.deleteLater()

    editing = ExchangeDialog(None, {**_EXCHANGES[1]})
    editing.show()
    app.processEvents()
    assert editing.exchange_no.isHidden()
    assert editing.demo.currentData() is True
    assert editing.payload()["demo"] is True
    assert not editing.api_key.isHidden()
    assert editing.api_key_label.required is False
    editing.deleteLater()
    app.processEvents()


def test_exchange_account_dialog_sets_initial_demo_balance() -> None:
    """验证只有新建模拟账户才携带初始模拟资金。"""
    from astra_trade.desktop.views.config.exchange.exchange_account_dialog import (
        ExchangeAccountDialog,
    )

    app = _app()
    demo_dialog = ExchangeAccountDialog(None, exchange_id=2, demo=True)
    demo_dialog.demo_balance.setValue(2500.0)
    assert demo_dialog.payload()["demo_balance"] == 2500.0
    demo_dialog.deleteLater()

    real_dialog = ExchangeAccountDialog(None, exchange_id=1, demo=False)
    assert "demo_balance" not in real_dialog.payload()
    real_dialog.deleteLater()

    # 编辑已有模拟账户时不携带余额，避免覆盖已充入的虚拟资金。
    edit_dialog = ExchangeAccountDialog(None, _ACCOUNTS[1])
    payload = edit_dialog.payload()
    assert "demo_balance" not in payload
    assert "demo" not in payload
    # 编辑态只读展示当前余额，未入布局的初始资金输入框必须隐藏（否则会浮在弹框左上角）。
    assert edit_dialog.demo_balance.isHidden()
    assert edit_dialog.demo_balance_label is not None
    assert edit_dialog.demo_balance_label.text() == "10,000.00 USDT"
    # 开关统一为 Toggle + 是否下拉，不再用方形复选框。
    assert edit_dialog.enabled.isChecked()
    assert bool(edit_dialog.allow_trading.currentData()) is False
    assert bool(edit_dialog.default_account.currentData()) is True
    edit_dialog.deleteLater()
    app.processEvents()


def test_deposit_dialog_validates_amount() -> None:
    """充入金额对话框展示当前余额，并拒绝 0 金额。"""
    from astra_trade.desktop.views.config.exchange.exchange_account_dialog import DepositDialog

    app = _app()
    dialog = DepositDialog("htx-1-futures", "10000")
    assert dialog.current_balance.text() == "10,000.00 USDT"
    assert dialog.value() == 1000.0
    assert dialog.hint.isHidden()

    # 金额为 0 不允许提交，并给出提示。
    dialog.amount.setValue(0.0)
    dialog._submit()
    assert not dialog.hint.isHidden()
    assert dialog.result() != dialog.DialogCode.Accepted

    # 正金额提交后返回验收结果与精确数值。
    dialog.amount.setValue(250.5)
    dialog._submit()
    assert dialog.result() == dialog.DialogCode.Accepted
    assert dialog.value() == 250.5
    dialog.deleteLater()
    app.processEvents()


def test_ai_provider_dialog_fixes_openai_protocol() -> None:
    """验证 Provider 表单不再暴露协议类型与模型字段。"""
    from astra_trade.desktop.views.config.llm.ai_provider_dialog import AIProviderDialog

    app = _app()
    dialog = AIProviderDialog(None)
    payload = dialog.payload()
    assert not hasattr(dialog, "provider_type")
    assert payload["provider_type"] == "openai_compatible"
    assert payload["base_url"] == ""
    # 模型改为在「模型列表」中维护，供应商表单不再携带默认模型。
    assert "model" not in payload
    dialog.deleteLater()
    app.processEvents()


def test_ai_page_provider_master_detail() -> None:
    """验证 Provider 主列表、缺 Key 提示与 Agent 页签。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.llm.ai import AiPage

    app = _app()
    context = DesktopContext()
    page = AiPage(context)
    page.apply_data(
        {
            "status": {},
            "agent": {
                "enabled": True,
                "interval_seconds": 120,
                "symbols": ["BTC-USDT"],
                "max_tool_calls": 5,
            },
            "providers": [
                {
                    "provider_id": "deepseek",
                    "name": "DeepSeek",
                    "provider_type": "deepseek",
                    "base_url": "https://api.deepseek.com",
                    "model": "deepseek-chat",
                    "enabled": True,
                    "is_default": True,
                    "has_api_key": True,
                    "api_key_hint": "sk****",
                    "extra": {"capabilities": ["market_analysis", "tool_call"]},
                },
                {
                    "provider_id": "ollama",
                    "name": "本地 Ollama",
                    "provider_type": "openai_compatible",
                    "base_url": "http://127.0.0.1:11434",
                    "model": "llama3.1:8b",
                    "enabled": True,
                    "is_default": False,
                    "has_api_key": False,
                    "api_key_hint": "",
                    "extra": {},
                },
            ],
            "decisions": [],
            "tools": [],
            "models": [
                {
                    "model_id": "deepseek-chat",
                    "provider_id": "deepseek",
                    "model_name": "deepseek-chat",
                    "display_name": "DeepSeek Chat",
                    "max_tokens": 8192,
                    "temperature": "0.7",
                    "enabled": True,
                    "is_default": True,
                },
                {
                    "model_id": "llama3.1-8b",
                    "provider_id": "ollama",
                    "model_name": "llama3.1:8b",
                    "display_name": "",
                    "max_tokens": 4096,
                    "temperature": "0.8",
                    "enabled": True,
                    "is_default": True,
                },
            ],
        }
    )
    assert page._selected == "deepseek"
    assert not page.config_card.is_expanded()
    assert page.config_summary.text() == "1 个模型"
    assert len(page._model_cards) == 1
    assert page.alert.isHidden()
    assert page.agent_enabled.isChecked()
    assert page.agent_interval.value() == 120
    assert page.agent_max_tools.value() == 5

    page._select("ollama")
    assert not page.config_card.is_expanded()
    assert page.config_summary.text() == "1 个模型"
    assert len(page._model_cards) == 1
    assert not page.alert.isHidden()
    # 配置卡默认收起，按钮的显隐状态不依赖父容器是否展开。
    assert not page.delete_button.isHidden()

    page.agent_tabs.set_current("决策记录", emit=True)
    app.processEvents()
    assert page.agent_stack.currentIndex() == 1
    page.agent_tabs.set_current("工具调用", emit=True)
    app.processEvents()
    assert page.agent_stack.currentIndex() == 2
    page.deleteLater()
    context.close()
    app.processEvents()


def test_ai_page_model_list_shows_three_rows() -> None:
    """模型列表至少露出 3 张 80px 卡片，避免只显示半张。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.llm.ai import AiPage

    app = _app()
    context = DesktopContext()
    page = AiPage(context)
    assert page.models_scroll.minimumHeight() >= 3 * 80
    page.deleteLater()
    context.close()
    app.processEvents()


def test_ai_page_decision_shows_account_scope() -> None:
    """决策记录展示决策发生时所在的交易所账户。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.llm.ai import AiPage

    app = _app()
    context = DesktopContext()
    page = AiPage(context)
    page.apply_data(
        {
            "status": {},
            "agent": {},
            "providers": [],
            "models": [],
            "tasks": [],
            "tools": [],
            "decisions": [
                {
                    "created_at_ms": 1765336800000,
                    "symbol": "BTC-USDT",
                    "account_label": "HTXG001 · guojun-futures",
                    "action": "open_direct",
                    "direction": "long",
                    "confidence": "0.62",
                    "reason": "趋势向上",
                },
                {
                    "created_at_ms": 1765333200000,
                    "symbol": "ETH-USDT",
                    "action": "hold",
                    "reason": "观望",
                },
            ],
        }
    )
    assert page.decisions.item(0, 1).text() == "BTC-USDT"
    assert page.decisions.item(0, 2).text() == "HTXG001 · guojun-futures"
    # 旧记录没有账户字段时用占位符，不会报错。
    assert page.decisions.item(1, 2).text() == "--"
    page.deleteLater()
    context.close()
    app.processEvents()


def test_ai_page_decision_shows_model() -> None:
    """决策记录展示产出该决策的模型。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.llm.ai import AiPage

    app = _app()
    context = DesktopContext()
    page = AiPage(context)
    page.apply_data(
        {
            "status": {},
            "agent": {},
            "providers": [],
            "models": [
                {
                    "model_id": "model_1",
                    "provider_id": "prov_1",
                    "model_name": "deepseek-chat",
                    "display_name": "DeepSeek Chat",
                    "label": "DeepSeek Chat",
                    "enabled": True,
                }
            ],
            "tasks": [],
            "tools": [],
            "decisions": [
                {
                    "created_at_ms": 1765336800000,
                    "symbol": "BTC-USDT",
                    "account_label": "HTXG001 · guojun-futures",
                    "model_id": "model_1",
                    "model": "deepseek-chat",
                    "action": "hold",
                    "reason": "观望",
                },
                {
                    "created_at_ms": 1765333200000,
                    "symbol": "ETH-USDT",
                    "action": "hold",
                    "reason": "观望",
                },
            ],
        }
    )
    # 有模型 ID 时用当前配置的展示名；旧记录没有模型字段时用占位符。
    assert page.decisions.item(0, 3).text() == "DeepSeek Chat"
    assert page.decisions.item(1, 3).text() == "--"
    page.deleteLater()
    context.close()
    app.processEvents()


def test_model_logs_dialog_shows_account_column() -> None:
    """模型调用日志弹窗展示调用发生时所在的交易所账户。"""
    from astra_trade.desktop.views.config.llm.ai_model_logs_dialog import AIModelLogsDialog

    app = _app()
    dialog = AIModelLogsDialog(
        None,  # type: ignore[arg-type]
        {"label": "deepseek-chat"},
        [
            {
                "created_at_ms": 1765336800000,
                "account_label": "HTXG001 · guojun-futures",
                "task": "market_analysis",
                "model": "deepseek-chat",
                "status": "ok",
                "prompt_tokens": 12,
                "completion_tokens": 34,
                "latency_ms": 800,
            }
        ],
    )
    assert dialog.table.item(0, 1).text() == "HTXG001 · guojun-futures"
    dialog.deleteLater()
    app.processEvents()


def test_cash_flow_dialog_lists_transfers() -> None:
    """资金流水弹窗逐笔展示方向、金额与划转后余额。"""
    from astra_trade.desktop.views.config.exchange.cash_flow_dialog import CashFlowDialog

    app = _app()
    dialog = CashFlowDialog(
        None,  # type: ignore[arg-type]
        "模拟账户",
        [
            {
                "created_at_ms": 1765336800000,
                "flow_type": "deposit",
                "amount": "500",
                "balance_after": "1500",
                "currency": "USDT",
                "remark": "充入模拟资金",
            },
            {
                "created_at_ms": 1765333200000,
                "flow_type": "withdraw",
                "amount": "100",
                "balance_after": "1000",
                "currency": "USDT",
                "remark": "",
            },
            {
                "created_at_ms": 1765329600000,
                "flow_type": "transfer",
                "amount": "20",
                "balance_after": "1100",
                "currency": "USDT",
                "remark": "内部划转",
            },
        ],
        balance="1000",
    )
    assert dialog.windowTitle() == "模拟账户 · 资金流水"
    assert dialog.table.rowCount() == 3
    # 方向用中文文案，备注为空时用占位符。
    assert dialog.table.item(0, 1).text() == "充入"
    assert dialog.table.item(0, 2).text() == "500.00"
    assert dialog.table.item(0, 3).text() == "1,500.00"
    assert dialog.table.item(1, 1).text() == "划出"
    assert dialog.table.item(1, 4).text() == "--"
    # 未登记的新方向原样展示，便于后续类型暴露出来而不是被吞成占位符。
    assert dialog.table.item(2, 1).text() == "transfer"
    dialog.deleteLater()
    app.processEvents()


def test_cash_flow_dialog_empty_state() -> None:
    """没有流水时弹窗给出空状态说明，而不是一张空表。"""
    from astra_trade.desktop.views.config.exchange.cash_flow_dialog import CashFlowDialog

    app = _app()
    dialog = CashFlowDialog(None, "模拟账户", [], balance="0")  # type: ignore[arg-type]
    assert dialog.table.rowCount() == 0
    assert dialog.table._empty.title_label.text() == "暂无资金流水"
    dialog.deleteLater()
    app.processEvents()


def test_ai_page_task_bindings_use_standalone_card() -> None:
    """任务模型绑定是独立卡片，且周期刷新不冲掉未保存的选择。"""
    from astra_trade.desktop.components.common.collapsible_card import CollapsibleCard
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.llm.ai import AiPage

    app = _app()
    context = DesktopContext()
    page = AiPage(context)
    payload = {
        "status": {},
        "agent": {},
        "providers": [
            {
                "provider_id": "deepseek",
                "name": "DeepSeek",
                "enabled": True,
                "is_default": True,
                "has_api_key": True,
                "api_key_hint": "sk****",
                "extra": {},
            }
        ],
        "models": [
            {
                "model_id": "deepseek-chat",
                "provider_id": "deepseek",
                "model_name": "deepseek-chat",
                "display_name": "DeepSeek Chat",
                "enabled": True,
                "is_default": True,
            }
        ],
        "tasks": [{"task": "market_analysis", "model_id": "deepseek-chat"}],
        "decisions": [],
        "tools": [],
    }
    page.apply_data(payload)

    # 绑定恢复为独立卡片，不再内嵌在 Agent 配置页签里。
    assert isinstance(page.tasks_card, CollapsibleCard)
    config_tab = page.agent_stack.widget(0)
    assert not config_tab.isAncestorOf(page.tasks_card)
    combo = page.task_combos["strategy_decision"]
    assert page.tasks_card.isAncestorOf(combo)
    assert combo.count() == 2  # 「跟随默认模型」+ 1 个模型
    assert page.tasks_badge.text() == "1/3 已绑定"

    # 供应商 Base URL 带必填星号，但留空不阻止保存。
    assert page.base_url_label.required is True
    assert not hasattr(page, "missing_required")
    # 「测试连通」从供应商配置卡移到模型列表卡。
    from PySide6.QtWidgets import QPushButton

    assert page.test_button.text() == "测试连通"
    assert page.models_card.isAncestorOf(page.test_button)
    assert not page.config_card.isAncestorOf(page.test_button)
    assert not [
        button
        for button in page.config_card.findChildren(QPushButton)
        if button.text() == "测试连通"
    ]
    page.base_url.setText("https://api.deepseek.com")

    # 用户改了尚未保存的绑定，周期刷新（数据未变）应保留当前选择。
    combo.setCurrentIndex(1)
    page.apply_data(payload)
    assert page.task_combos["strategy_decision"] is combo
    assert combo.currentIndex() == 1

    page.deleteLater()
    context.close()
    app.processEvents()


def test_ai_page_agent_panel_full_row_and_card_defaults() -> None:
    """Agent 配置与审计占顶部通栏；右侧卡片默认展开/收起状态符合约定。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.llm.ai import AiPage

    app = _app()
    context = DesktopContext()
    page = AiPage(context)

    # Agent 面板在左右分栏之外独占一行：与右侧四张卡片互不嵌套。
    for card in (page.config_card, page.models_card, page.token_card, page.tasks_card):
        assert not card.isAncestorOf(page.agent_panel)
        assert not page.agent_panel.isAncestorOf(card)
    # 默认展开：模型列表、Token 消耗统计、任务模型绑定；默认收起：供应商配置。
    assert page.models_card.is_expanded()
    assert page.token_card.is_expanded()
    assert not page.config_card.is_expanded()
    assert page.tasks_card.is_expanded()

    page.deleteLater()
    context.close()
    app.processEvents()


def test_risk_page_suffixes_filter_and_stop_badge() -> None:
    """验证单位后缀、危险操作徽章与事件筛选。"""
    from astra_trade.desktop.components.common.status_badge import StatusBadge
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.risk.risk import RiskPage

    app = _app()
    context = DesktopContext()
    page = RiskPage(context)
    page.apply_data(
        {
            "config": {
                "max_leverage": 10,
                "max_position_amount": "1000",
                "max_total_position_amount": "5000",
                "atr_timeframe": "1h",
                "atr_period": 14,
                "atr_multiplier": "2",
                "take_profit_mode": "NONE",
                "take_profit": "0",
                "enable_trading": True,
                "global_stop": False,
                "stop_loss_enabled": True,
            },
            "records": [
                {
                    "created_at_ms": 1765200000000,
                    "record_type": "check",
                    "status": "rejected",
                    "strategy_id": "s",
                    "symbol": "BTC-USDT",
                    "reason": "超限",
                },
                {
                    "created_at_ms": 1765200100000,
                    "record_type": "stop_trigger",
                    "status": "triggered",
                    "strategy_id": "s",
                    "symbol": "ETH-USDT",
                    "reason": "ATR 止损",
                },
            ],
        }
    )
    from astra_trade.desktop.views.audit.trade_logs.trade_logs import TradeLogsPage

    assert page.max_leverage.suffix() == " x"
    assert page.max_position_amount.suffix() == " USDT"
    assert page.max_total_position_amount.suffix() == " USDT"
    assert page.atr_multiplier.suffix() == " ×"
    assert isinstance(page.global_stop_state, StatusBadge)
    assert page.tabs.current == "全局风控"
    logs_page = TradeLogsPage(context)
    logs_page.apply_data(
        {
            "trade_events": [],
            "risk_records": [
                {
                    "created_at_ms": 1765200000000,
                    "record_type": "check",
                    "status": "rejected",
                    "strategy_id": "s",
                    "symbol": "BTC-USDT",
                    "reason": "超限",
                },
                {
                    "created_at_ms": 1765200100000,
                    "record_type": "stop_trigger",
                    "status": "triggered",
                    "strategy_id": "s",
                    "symbol": "ETH-USDT",
                    "reason": "ATR 止损",
                },
            ],
        }
    )
    assert logs_page.risk_records.rowCount() == 2
    logs_page.record_filter.set_current("拒单", emit=True)
    app.processEvents()
    assert logs_page.risk_records.rowCount() == 1
    logs_page.record_filter.set_current("止损", emit=True)
    app.processEvents()
    assert logs_page.risk_records.rowCount() == 1
    logs_page.record_filter.set_current("全部", emit=True)
    app.processEvents()
    assert logs_page.risk_records.rowCount() == 2
    logs_page.deleteLater()
    page.deleteLater()
    context.close()
    app.processEvents()


def test_parse_ui_settings_normalizes_payload() -> None:
    """验证 UI 设置解析对非法值与字符串布尔值的容错。"""
    from astra_trade.desktop.stores.context import parse_ui_settings

    parsed = parse_ui_settings({"theme": "dark", "close_action": "exit", "close_prompt": "false"})
    assert parsed == {
        "theme": "dark",
        "close_action": "exit",
        "close_prompt": False,
        "depth_color": "cn",
        "kline_session_mode": "utc_8",
        "sidebar_collapsed": False,
        "market_side_collapsed": False,
        "tray_notify": True,
    }

    parsed = parse_ui_settings({"theme": "solar", "close_action": "minimize"})
    assert parsed == {
        "theme": "light",
        "close_action": "background",
        "close_prompt": True,
        "depth_color": "cn",
        "kline_session_mode": "utc_8",
        "sidebar_collapsed": False,
        "market_side_collapsed": False,
        "tray_notify": True,
    }

    parsed = parse_ui_settings(None)
    assert parsed == {
        "theme": "light",
        "close_action": "background",
        "close_prompt": True,
        "depth_color": "cn",
        "kline_session_mode": "utc_8",
        "sidebar_collapsed": False,
        "market_side_collapsed": False,
        "tray_notify": True,
    }

    # 盘口配色只认 cn / intl，其余一律回落 A股习惯。
    assert parse_ui_settings({"depth_color": "intl"})["depth_color"] == "intl"
    assert parse_ui_settings({"depth_color": "rainbow"})["depth_color"] == "cn"
    # 导航栏收起状态兼容字符串布尔值。
    assert parse_ui_settings({"sidebar_collapsed": "true"})["sidebar_collapsed"] is True
    assert parse_ui_settings({"sidebar_collapsed": "no"})["sidebar_collapsed"] is False
    # 行情页盘口面板收起状态同样兼容字符串布尔值。
    assert parse_ui_settings({"market_side_collapsed": "true"})["market_side_collapsed"] is True
    assert parse_ui_settings({"market_side_collapsed": "no"})["market_side_collapsed"] is False


def test_settings_page_syncs_close_choice_to_context() -> None:
    """验证系统设置刷新后把持久化关闭选择同步回运行上下文。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.settings.settings import SettingsPage

    app = _app()
    context = DesktopContext()
    context.close_action = "background"
    context.close_prompt = True
    page = SettingsPage(context)
    page.apply_data(
        {
            "system": {},
            "ui": {
                "theme": "light",
                "close_action": "exit",
                "close_prompt": False,
                "depth_color": "intl",
            },
        }
    )
    assert context.close_action == "exit"
    assert context.close_prompt is False
    assert page.close_action.currentText() == "退出"
    assert not page.close_prompt.isChecked()
    # 盘口配色同样是持久化设置：刷新后下拉与上下文都要对齐。
    assert context.depth_color == "intl"
    assert page.depth_color.currentData() == "intl"
    page.deleteLater()
    context.close()
    app.processEvents()


def test_depth_color_switch_broadcasts_to_pages() -> None:
    """验证盘口配色切换广播给已打开的行情页，并容忍非法值。"""
    from astra_trade.desktop.stores.context import DesktopContext

    app = _app()
    context = DesktopContext()
    received: list[str] = []
    context.add_depth_color_listener(received.append)
    assert context.depth_color == "cn"

    context.set_depth_color("intl")
    assert received == ["intl"]
    # 重复设置同一个值不重复广播。
    context.set_depth_color("intl")
    assert received == ["intl"]
    # 非法值回落 A股习惯（买红卖绿）。
    context.set_depth_color("rainbow")
    assert context.depth_color == "cn"
    assert received == ["intl", "cn"]

    context.close()
    app.processEvents()


def test_settings_page_switches_depth_color() -> None:
    """验证系统设置切换盘口配色后立即广播并写回后台。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.settings.settings import SettingsPage

    app = _app()
    context = DesktopContext()

    class _Client:
        """记录写入的 UI 设置。"""

        def __init__(self) -> None:
            self.saved: dict[str, str] = {}

        def update_ui_settings(self, payload: dict[str, object]) -> dict[str, object]:
            self.saved.update({key: str(value) for key, value in payload.items()})
            return dict(self.saved)

    client = _Client()
    context.client = client
    received: list[str] = []
    context.add_depth_color_listener(received.append)
    page = SettingsPage(context)

    page.depth_color.setCurrentIndex(page.depth_color.findData("intl"))

    assert context.depth_color == "intl"
    assert received == ["intl"]
    assert client.saved == {"depth_color": "intl"}

    page.deleteLater()
    context.close()
    app.processEvents()


def test_settings_page_process_badges_and_dirs() -> None:
    """验证进程状态徽章与目录打开按钮。"""
    from astra_trade.desktop.components.common.status_badge import StatusBadge
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.settings.settings import SettingsPage

    app = _app()
    context = DesktopContext()
    page = SettingsPage(context)
    page.apply_data(
        {
            "system": {
                "version": "1.0.0",
                "database_path": "C:/astra/astra.db",
                "database_size": 2048,
                "data_dir": "C:/astra/data",
                "logs_dir": "C:/astra/logs",
                "processes": [
                    {
                        "name": "worker",
                        "state": "healthy",
                        "pid": 100,
                        "restarts": 0,
                        "last_error": "",
                    },
                    {
                        "name": "agent",
                        "state": "error",
                        "pid": "",
                        "restarts": 2,
                        "last_error": "boom",
                    },
                ],
            },
            "ui": {"theme": "light", "close_action": "background", "close_prompt": True},
        }
    )
    healthy = page.processes.cellWidget(0, 1)
    broken = page.processes.cellWidget(1, 1)
    assert isinstance(healthy, StatusBadge)
    assert isinstance(broken, StatusBadge)
    assert healthy.property("tone") == "success"
    assert broken.property("tone") == "danger"
    # 服务名展示为中文规范名，与顶栏状态灯、启动页、退出提示保持一致。
    assert page.processes.item(0, 0).text() == "交易执行"
    assert page.processes.item(1, 0).text() == "AI 研判"
    running_actions = page.processes.cellWidget(0, 5)
    stopped_actions = page.processes.cellWidget(1, 5)
    assert running_actions is not None and stopped_actions is not None
    start_running = running_actions.button("start|worker")
    stop_running = running_actions.button("stop|worker")
    start_stopped = stopped_actions.button("start|agent")
    stop_stopped = stopped_actions.button("stop|agent")
    assert start_running is not None and not start_running.isEnabled()
    assert stop_running is not None and stop_running.isEnabled()
    assert start_stopped is not None and start_stopped.isEnabled()
    assert stop_stopped is not None and not stop_stopped.isEnabled()
    assert stopped_actions.button("restart|agent") is not None
    assert page.version.text() == "1.0.0"
    assert page.data_dir.text() == "C:/astra/data"
    assert page.theme.minimumHeight() == 34
    assert page.autostart.minimumHeight() == page.theme.minimumHeight()
    assert page.close_prompt.minimumHeight() == page.theme.minimumHeight()
    assert page.version.minimumHeight() == page.theme.minimumHeight()
    page.deleteLater()
    context.close()
    app.processEvents()


def test_settings_page_renders_memory_card() -> None:
    """验证内存看板渲染各进程占用、合计、上次清理时间与 K 线保留天数。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.settings.settings import (
        SettingsPage,
        _size_text,
        _time_text,
    )

    app = _app()
    context = DesktopContext()
    page = SettingsPage(context)
    page.apply_data(
        {
            "system": {
                "version": "1.0.0",
                "database_path": "C:/astra/astra.db",
                "database_size": 4 * 1024 * 1024,
                "database_wal_size": 1024 * 1024,
                "last_cleanup_ms": 1_700_000_000_000,
                "memory": {
                    "supervisor": 64 * 1024 * 1024,
                    "worker": 128 * 1024 * 1024,
                    "agent": None,
                },
            },
            "ui": {},
        }
    )

    assert page.memory_values["supervisor"].text() == "64.0 MB"
    assert page.memory_values["worker"].text() == "128.0 MB"
    # 进程未运行时内存为空，展示占位符而不是 0 B。
    assert page.memory_values["agent"].text() == "--"
    assert "合计" in page.memory_summary.text()
    # 上次清理时间来自 sys_config，格式化成本地时间后展示。
    assert _time_text(1_700_000_000_000) in page.memory_summary.text()
    # WAL 单独标注，避免低估磁盘占用。
    assert "WAL 1.00 MB" in page.database.text()
    assert page.keep_days.currentData() == 90
    assert page.cleanup_button.isEnabled()
    assert page.prune_button.isEnabled()

    assert _size_text(None) == "--"
    assert _size_text(0) == "--"
    assert _size_text(512) == "512 B"
    assert _size_text(1536) == "1.5 KB"
    assert _size_text(3 * 1024 * 1024) == "3.0 MB"
    # 未持久化或非法时间戳回落成初始文案，不展示 1970 年。
    assert _time_text(None) == "尚未执行"
    assert _time_text(0) == "尚未执行"
    assert _time_text("1700000000000") == "尚未执行"

    page.deleteLater()
    context.close()
    app.processEvents()


def test_settings_page_shows_cleanup_time_from_response(monkeypatch: object) -> None:
    """验证清理完成后立即用后台返回的时间更新「上次清理」。"""
    import astra_trade.desktop.views.config.settings.settings as settings_module
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.settings.settings import _time_text

    app = _app()
    context = DesktopContext()
    # 清理后的刷新会真的发 HTTP 请求，这里只验证时间回写。
    monkeypatch.setattr(  # type: ignore[attr-defined]
        settings_module.SettingsPage, "refresh", lambda self, force=False: None
    )
    page = settings_module.SettingsPage(context)
    assert page._last_cleanup == "尚未执行"

    page._on_cleanup_done({"released_bytes": 2 * 1024 * 1024, "last_cleanup_ms": 1_700_000_000_000})

    assert page._last_cleanup == _time_text(1_700_000_000_000)
    assert page.cleanup_button.isEnabled()

    page.deleteLater()
    context.close()
    app.processEvents()


def test_settings_prune_requires_confirmation(monkeypatch: object) -> None:
    """验证清理 K 线历史必须经过二次确认，取消时不发请求。"""
    import astra_trade.desktop.views.config.settings.settings as settings_module
    from astra_trade.desktop.stores.context import DesktopContext

    app = _app()
    context = DesktopContext()
    requested: list[int] = []

    class _Client:
        """记录 K 线裁剪请求。"""

        def prune_market_klines(self, keep_days: int = 90) -> dict[str, object]:
            requested.append(keep_days)
            return {}

    context.client = _Client()
    monkeypatch.setattr(settings_module, "confirm", lambda *a, **k: False)  # type: ignore[attr-defined]
    page = settings_module.SettingsPage(context)
    page.keep_days.setCurrentIndex(page.keep_days.findData(30))

    page.prune_market_history()

    assert requested == []

    page.deleteLater()
    context.close()
    app.processEvents()


def test_settings_theme_switch_persists_async_with_overlay() -> None:
    """验证主题切换本地即时生效，持久化异步且请求在途展示 Loading 遮罩。"""
    import astra_trade.desktop.views.config.settings.settings as settings_module
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.styles.theme_manager import ThemeName

    app = _app()
    context = DesktopContext()
    pending: list[tuple[object, object, object]] = []
    context.fetch_async = lambda fetcher, ok, err: pending.append((fetcher, ok, err))  # type: ignore[method-assign]

    page = settings_module.SettingsPage(context)
    page.show()
    app.processEvents()
    assert not page._ui_overlay.isVisibleTo(page)
    updates_during_theme: list[bool] = []
    context.theme.add_listener(lambda _tokens: updates_during_theme.append(page.updatesEnabled()))

    page.theme.setCurrentIndex(max(page.theme.findData("dark"), 0))
    # 主题重刷阻塞期间只显示静态文字提示，不显示会停在某一帧的指示器。
    assert page._ui_overlay.isVisibleTo(page)
    assert page._ui_overlay._label.text() == "正在切换主题…"
    assert not page._ui_overlay._spinner.isVisible()
    app.processEvents()

    # 主题本地立即应用；回写后台异步排队，期间遮罩盖住页体防重复操作。
    assert context.theme.theme is ThemeName.DARK
    assert len(pending) == 1
    assert page._ui_overlay.isVisibleTo(page)
    # 遮罩指示器主色随新主题同步，不再停留在旧主题主色。
    assert page._ui_overlay._spinner._color.name().lower() == context.theme.tokens.accent.lower()
    # 主题切换期间不能冻结窗口重绘或停掉加载指示器，否则遮罩只会静止卡住。
    assert updates_during_theme and all(updates_during_theme)
    assert page.updatesEnabled()
    # 阻塞结束后切换为“正在切换中…”并展示可正常旋转的指示器。
    assert page._ui_overlay._label.text() == "正在切换中…"
    assert page._ui_overlay._spinner.is_running()
    from PySide6.QtTest import QTest

    angle_before = page._ui_overlay._spinner._angle
    # 轮询等待，避免前序测试遗留回收造成偶发主线程停顿影响单次 qWait。
    for _ in range(10):
        QTest.qWait(40)
        if page._ui_overlay._spinner._angle != angle_before:
            break
    assert page._ui_overlay._spinner._angle != angle_before

    _, save_ok, _ = pending[0]
    save_ok({"theme": "dark"})  # type: ignore[operator]
    QTest.qWait(500)
    app.processEvents()
    assert not page._ui_overlay.isVisibleTo(page)

    # 盘口配色同走异步模式；失败回调同样收起遮罩。
    page.depth_color.setCurrentIndex(max(page.depth_color.findData("intl"), 0))
    app.processEvents()
    assert len(pending) == 2
    assert page._ui_overlay.isVisibleTo(page)
    _, _, depth_err = pending[1]
    depth_err("连接被拒绝")  # type: ignore[operator]
    app.processEvents()
    assert not page._ui_overlay.isVisibleTo(page)

    page.deleteLater()
    context.close()
    app.processEvents()


def test_recommended_fields_do_not_block_saving() -> None:
    """验证星号只作填写提示，留空也能保存（不做保存前拦截）。"""
    from PySide6.QtWidgets import QDialog, QPushButton

    from astra_trade.desktop.views.config.exchange.exchange_account_dialog import ExchangeDialog
    from astra_trade.desktop.views.config.llm.ai_model_dialog import AIModelDialog
    from astra_trade.desktop.views.config.llm.ai_provider_dialog import AIProviderDialog

    app = _app()
    for dialog in (
        ExchangeDialog(None),
        AIProviderDialog(None),
        AIModelDialog(None, provider_id="deepseek"),
    ):
        save_buttons = [
            button for button in dialog.findChildren(QPushButton) if button.text() == "保存"
        ]
        assert len(save_buttons) == 1
        # 输入框全部留空时点保存：弹窗直接关闭，不再弹警告。
        save_buttons[0].click()
        app.processEvents()
        assert dialog.result() == QDialog.DialogCode.Accepted
        dialog.deleteLater()
    app.processEvents()


def test_pages_do_not_block_save_for_empty_fields() -> None:
    """验证交易所配置卡不再做保存前的必填校验。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.exchange.exchange import ExchangePage

    app = _app()
    context = DesktopContext()
    page = ExchangePage(context)
    # 真实交易所但尚未配置凭证：页面只提示星号，不拦住保存。
    exchange = {**_EXCHANGES[0], "has_credentials": False, "api_key_hint": ""}
    page.apply_data(
        {
            "exchanges": [exchange],
            "accounts": [item for item in _ACCOUNTS if item["exchange_id"] == 1],
            "account": {},
        }
    )
    assert not hasattr(page, "missing_required")
    assert page.api_key_label.required is True
    assert page.api_key.text() == ""
    page.deleteLater()
    context.close()
    app.processEvents()


def test_model_row_test_action_runs_in_background(monkeypatch: object) -> None:
    """验证模型行内「测试」走后台接口，并在页面上方提示结果。"""
    from typing import Any

    from PySide6.QtWidgets import QLabel

    from astra_trade.desktop.components.common.inline_actions import InlineActionsCell
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.llm.ai import AiPage

    app = _app()
    context = DesktopContext()
    page = AiPage(context)
    page.apply_data(
        {
            "status": {},
            "agent": {},
            "providers": [
                {
                    "provider_id": "deepseek",
                    "name": "DeepSeek",
                    "provider_type": "deepseek",
                    "base_url": "https://api.deepseek.com",
                    "enabled": True,
                    "is_default": True,
                    "has_api_key": True,
                    "api_key_hint": "sk****",
                    "extra": {},
                }
            ],
            "decisions": [],
            "tools": [],
            "models": [
                {
                    "model_id": "deepseek-chat",
                    "provider_id": "deepseek",
                    "model_name": "deepseek-chat",
                    "display_name": "DeepSeek Chat",
                    "max_tokens": 8192,
                    "temperature": "0.7",
                    "enabled": True,
                    "is_default": True,
                }
            ],
        }
    )

    cell = page._model_cards["deepseek-chat"].actions
    assert isinstance(cell, InlineActionsCell)
    button = cell.button("test|deepseek-chat")
    assert button is not None

    scheduled: list[tuple[Any, Any, Any]] = []

    def fake_fetch(fetcher: Any, on_success: Any, on_error: Any) -> None:
        """记录后台任务而不真正发请求。"""
        scheduled.append((fetcher, on_success, on_error))

    monkeypatch.setattr(page.context, "fetch_async", fake_fetch)  # type: ignore[attr-defined]
    button.click()
    assert len(scheduled) == 1

    fetcher, on_success, _on_error = scheduled[0]
    called: list[str] = []

    class FakeClient:
        """只记录被测试的模型。"""

        def test_ai_model(self, model_id: str) -> dict[str, Any]:
            called.append(model_id)
            return {"ok": True, "message": "连通正常（12 ms）"}

    fetcher(FakeClient())
    assert called == ["deepseek-chat"]

    on_success({"ok": True, "message": "连通正常（12 ms）"})
    texts = [label.text() for label in page.findChildren(QLabel)]
    assert any("DeepSeek Chat：连通正常" in text for text in texts)
    page.deleteLater()
    context.close()
    app.processEvents()


def test_close_dialog_ask_reads_decision_after_exec() -> None:
    """验证关闭选择框在 exec 返回后仍能读取选择，而不是抛已删除异常。"""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.components.layout.close_dialog import CloseDialog

    app = _app()

    def accept_with_exit() -> None:
        """自动选中「退出」并确认。"""
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, CloseDialog):
            dialog.exit_radio.setChecked(True)
            dialog.accept()

    QTimer.singleShot(0, accept_with_exit)
    decision = CloseDialog.ask(None, can_background=True, default_action="background")
    assert decision is not None
    assert decision.action == "exit"
    app.processEvents()


def test_provider_test_button_runs_in_background(monkeypatch: object) -> None:
    """验证卡头「测试连通」逐个模型后台请求，并回写汇总提示。"""
    from typing import Any

    from PySide6.QtWidgets import QLabel

    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.llm.ai import AiPage

    app = _app()
    context = DesktopContext()
    page = AiPage(context)
    page.apply_data(
        {
            "status": {},
            "agent": {},
            "providers": [
                {
                    "provider_id": "deepseek",
                    "name": "DeepSeek",
                    "provider_type": "openai_compatible",
                    "base_url": "https://api.deepseek.com",
                    "enabled": True,
                    "is_default": True,
                    "has_api_key": True,
                    "api_key_hint": "sk****",
                    "extra": {},
                }
            ],
            "decisions": [],
            "tools": [],
            "models": [
                {
                    "model_id": "deepseek-chat",
                    "provider_id": "deepseek",
                    "model_name": "deepseek-chat",
                    "display_name": "DeepSeek Chat",
                    "max_tokens": 8192,
                    "temperature": 0.2,
                    "enabled": True,
                    "is_default": True,
                }
            ],
        }
    )

    scheduled: list[tuple[Any, Any, Any]] = []

    def fake_fetch(fetcher: Any, on_success: Any, on_error: Any) -> None:
        """记录后台任务而不真正发请求。"""
        scheduled.append((fetcher, on_success, on_error))

    monkeypatch.setattr(page.context, "fetch_async", fake_fetch)  # type: ignore[attr-defined]
    page.test_button.click()
    assert len(scheduled) == 1
    # 测试期间按钮置灰，避免重复点击。
    assert page.test_button.isEnabled() is False

    fetcher, on_success, _on_error = scheduled[0]
    called: list[str] = []

    class FakeClient:
        """只记录被测试的供应商。"""

        def test_ai_provider(self, provider_id: str) -> dict[str, Any]:
            called.append(provider_id)
            return {"ok": True, "message": "1/1 个模型连通正常"}

    fetcher(FakeClient())
    assert called == ["deepseek"]

    on_success({"ok": True, "message": "1/1 个模型连通正常"})
    assert page.test_button.isEnabled() is True
    assert page.config_hint.text() == "1/1 个模型连通正常"
    texts = [label.text() for label in page.findChildren(QLabel)]
    assert any("DeepSeek：1/1 个模型连通正常" in text for text in texts)
    page.deleteLater()
    context.close()
    app.processEvents()


def test_exchange_form_keeps_unsaved_edits_on_auto_refresh() -> None:
    """自动刷新不得覆盖配置卡里未保存的编辑，含刚粘贴的 API 密钥。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.exchange.exchange import ExchangePage

    app = _app()
    context = DesktopContext()
    page = ExchangePage(context)
    page.apply_data(
        {"exchanges": _EXCHANGES, "accounts": _ACCOUNTS, "account": {}, "fetched_at_ms": 1_000}
    )
    assert page.exchange_name.text() == "HTX 主账户"
    assert page.read_rate_limit.value() == 72

    # 用户改了名称与限频，并粘贴了新密钥，但还没保存。
    page.exchange_name.setText("HTX 新名称")
    page.read_rate_limit.setValue(120)
    page.api_key.setText("new-key")
    assert page._dirty is True

    # 10 秒定时刷新带着后台配置回来：配置卡必须保持用户的编辑。
    refreshed = [{**_EXCHANGES[0], "exchange_no": "htx-9"}, _EXCHANGES[1]]
    page.apply_data(
        {"exchanges": refreshed, "accounts": _ACCOUNTS, "account": {}, "fetched_at_ms": 2_000}
    )
    assert page.exchange_name.text() == "HTX 新名称"
    assert page.read_rate_limit.value() == 120
    assert page.api_key.text() == "new-key"
    assert "未保存" in page.config_hint.text()
    # 只读区域仍要跟随后台刷新：编号来自后台，列表与账户卡照常重建。
    assert page.exchange_no.text() == "htx-9"
    assert set(page._rows) == {1, 2}
    assert set(page._account_cards) == {11}

    # 主动切换交易所等于放弃修改：新选中项按后台数据回填。
    page._select("2")
    assert page._dirty is False
    assert page.exchange_name.text() == ""
    assert page.api_key.text() == ""

    page.deleteLater()
    context.close()
    app.processEvents()


def test_exchange_form_drops_response_started_before_save() -> None:
    """保存前发起的迟到响应不得把刚保存的内容改回旧值。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.exchange.exchange import ExchangePage

    app = _app()
    context = DesktopContext()
    page = ExchangePage(context)
    page.apply_data(
        {"exchanges": _EXCHANGES, "accounts": _ACCOUNTS, "account": {}, "fetched_at_ms": 1_000}
    )
    # 模拟保存成功：清掉未保存标记并记录保存时刻。
    page._dirty = False
    page._saved_at_ms = 2_000

    saved = [{**_EXCHANGES[0], "exchange_name": "HTX 新名称"}, _EXCHANGES[1]]
    page.apply_data(
        {"exchanges": saved, "accounts": _ACCOUNTS, "account": {}, "fetched_at_ms": 3_000}
    )
    assert page.exchange_name.text() == "HTX 新名称"

    # 保存之前发起的响应迟到：必须丢弃表单回填。
    page.apply_data(
        {"exchanges": _EXCHANGES, "accounts": _ACCOUNTS, "account": {}, "fetched_at_ms": 1_500}
    )
    assert page.exchange_name.text() == "HTX 新名称"

    page.deleteLater()
    context.close()
    app.processEvents()


def test_ai_page_keeps_unsaved_edits_on_auto_refresh() -> None:
    """供应商配置、任务绑定与 Agent 配置三张表单各自保存，自动刷新不得覆盖。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.llm.ai import AiPage

    app = _app()
    context = DesktopContext()
    page = AiPage(context)
    payload = {
        "status": {},
        "agent": {
            "enabled": True,
            "interval_seconds": 120,
            "symbols": ["BTC-USDT"],
            "max_tool_calls": 5,
        },
        "providers": [
            {
                "provider_id": "deepseek",
                "name": "DeepSeek",
                "base_url": "https://api.deepseek.com",
                "timeout_seconds": 30,
                "enabled": True,
                "is_default": True,
                "has_api_key": True,
                "api_key_hint": "sk****",
                "extra": {},
            }
        ],
        "models": [
            {
                "model_id": "deepseek-chat",
                "provider_id": "deepseek",
                "model_name": "deepseek-chat",
                "display_name": "DeepSeek Chat",
                "enabled": True,
                "is_default": True,
            }
        ],
        "tasks": [{"task": "market_analysis", "model_id": "deepseek-chat"}],
        "decisions": [],
        "tools": [],
        "exchanges": [],
        "fetched_at_ms": 1_000,
    }
    page.apply_data(payload)
    assert page.base_url.text() == "https://api.deepseek.com"
    assert page.agent_interval.value() == 120
    combo = page.task_combos["strategy_decision"]
    assert combo.currentIndex() == 0

    # 三张表单都改了但都没保存。
    page.base_url.setText("https://proxy.example.com")
    page.api_key.setText("sk-new-key")
    page.agent_interval.setValue(600)
    combo.setCurrentIndex(1)
    assert page._config_dirty is True
    assert page._agent_dirty is True
    assert page._tasks_dirty is True

    # 定时刷新带着后台数据回来：三张表单都必须保持用户的编辑。
    page.apply_data({**payload, "fetched_at_ms": 2_000})
    assert page.base_url.text() == "https://proxy.example.com"
    assert page.api_key.text() == "sk-new-key"
    assert page.agent_interval.value() == 600
    assert combo.currentIndex() == 1
    assert "未保存" in page.config_hint.text()
    assert "未保存" in page.agent_hint.text()
    assert "未保存" in page.tasks_hint.text()

    # 保存前发起的迟到响应不得回滚刚保存的内容。
    page._config_dirty = False
    page._agent_dirty = False
    page._tasks_dirty = False
    page._saved_at_ms = 3_000
    page.apply_data({**payload, "fetched_at_ms": 2_500})
    assert page.base_url.text() == "https://proxy.example.com"
    assert page.agent_interval.value() == 600

    page.deleteLater()
    context.close()
    app.processEvents()


def test_base_page_force_refresh_discards_stale_in_flight_response() -> None:
    """强制刷新会忽略正在进行的请求，并丢弃先发起但后返回的过期响应。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.base import BasePage

    app = _app()
    context = DesktopContext()
    pending: list[tuple[object, object, object]] = []
    context.fetch_async = lambda fetcher, ok, err: pending.append((fetcher, ok, err))  # type: ignore[method-assign]

    applied: list[object] = []

    class _DummyPage(BasePage):
        def fetch_data(self, client: object) -> object:
            return {"version": len(pending)}

        def apply_data(self, data: object) -> None:
            applied.append(data)

    page = _DummyPage("测试", "说明", context)
    page.refresh()
    assert len(pending) == 1
    assert page._loading is True

    # 普通 refresh 在途时被跳过；force=True 必须立即发起第二次请求。
    page.refresh()
    assert len(pending) == 1
    page.refresh(force=True)
    assert len(pending) == 2

    # 第一次请求较晚回来：必须被序号校验丢弃。
    _, old_ok, _ = pending[0]
    old_ok({"version": 1})  # type: ignore[operator]
    assert applied == []

    # 第二次请求回来：正常应用，且 _loading 复位。
    _, new_ok, _ = pending[1]
    new_ok({"version": 2})  # type: ignore[operator]
    assert applied == [{"version": 2}]
    assert page._loading is False

    page.deleteLater()
    context.close()
    app.processEvents()


def test_exchange_add_account_updates_list_immediately_and_forces_refresh(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """在途轮询未完成时新增账户，应异步保存并展示 loading，完成后立即渲染且不被旧轮询覆写。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.exchange.exchange import ExchangePage
    from astra_trade.desktop.views.config.exchange.exchange_account_dialog import (
        ExchangeAccountDialog,
    )

    app = _app()
    context = DesktopContext()
    pending: list[tuple[object, object, object]] = []
    context.fetch_async = lambda fetcher, ok, err: pending.append((fetcher, ok, err))  # type: ignore[method-assign]

    created_account = {
        "account_id": 99,
        "exchange_id": 1,
        "account_code": "htx-1-futures",
        "account_name": "测试新账户",
        "account_type": "futures",
        "margin_mode": "cross",
        "position_mode": "single_side",
        "demo": False,
        "demo_balance": "0",
        "enabled": True,
        "trading_enabled": True,
        "is_default": True,
    }

    page = ExchangePage(context)
    page.show()
    page.apply_data(
        {"exchanges": _EXCHANGES, "accounts": [], "account": {}, "fetched_at_ms": 1_000}
    )
    app.processEvents()
    assert page.account_empty.isVisibleTo(page)
    assert len(page._account_cards) == 0

    # 模拟 10 秒定时器发起的在途刷新尚未返回。
    page.refresh()
    assert len(pending) == 1
    assert page._loading is True

    changed_events: list[bool] = []
    page.accounts_changed.connect(lambda: changed_events.append(True))

    monkeypatch.setattr(
        ExchangeAccountDialog,
        "exec",
        lambda self: ExchangeAccountDialog.DialogCode.Accepted,
    )
    monkeypatch.setattr(
        ExchangeAccountDialog,
        "payload",
        lambda self: {"exchange_id": 1, "account_name": "测试新账户"},
    )

    page.add_account()
    app.processEvents()

    # 异步保存请求在途期间必须展示 LoadingOverlay。
    assert len(pending) == 2
    assert page.overlay.isVisibleTo(page)

    # 保存返回后关闭遮罩、立刻显示新账户、发射 accounts_changed，并发起新的强制刷新。
    _, save_ok, _ = pending[1]
    save_ok(created_account)  # type: ignore[operator]
    app.processEvents()
    assert not page.overlay.isVisibleTo(page)
    assert 99 in page._account_cards
    assert not page.account_empty.isVisibleTo(page)
    assert changed_events == [True]
    assert len(pending) == 3

    # 旧轮询此时带着空列表返回：必须被丢弃，不能抹掉新账户卡片。
    _, stale_ok, _ = pending[0]
    stale_ok({"exchanges": _EXCHANGES, "accounts": [], "account": {}, "fetched_at_ms": 1_500})  # type: ignore[operator]
    app.processEvents()
    assert 99 in page._account_cards
    assert not page.account_empty.isVisibleTo(page)

    # 强制刷新带着最新列表返回：正常应用。
    _, fresh_ok, _ = pending[2]
    fresh_ok(  # type: ignore[operator]
        {
            "exchanges": _EXCHANGES,
            "accounts": [created_account],
            "account": {},
            "fetched_at_ms": 2_000,
        }
    )
    app.processEvents()
    assert 99 in page._account_cards

    page.deleteLater()
    context.close()
    app.processEvents()


def test_llm_add_model_updates_table_immediately_and_forces_refresh(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """在途轮询未完成且停留在供应商配置页签时新增模型，应异步展示 loading 并立即切回显示。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.llm.ai_model_dialog import AIModelDialog
    from astra_trade.desktop.views.config.llm.llm import LlmPage

    app = _app()
    context = DesktopContext()
    pending: list[tuple[object, object, object]] = []
    context.fetch_async = lambda fetcher, ok, err: pending.append((fetcher, ok, err))  # type: ignore[method-assign]

    providers = [
        {
            "provider_id": "prov-1",
            "name": "Local",
            "base_url": "http://127.0.0.1:8000/v1",
            "has_api_key": True,
            "api_key_hint": "sk-****",
            "enabled": True,
        }
    ]
    created_model = {
        "model_id": "mod-99",
        "provider_id": "prov-1",
        "model_name": "deepseek-chat",
        "display_name": "DeepSeek Chat",
        "label": "DeepSeek Chat",
        "enabled": True,
        "is_default": True,
    }

    page = LlmPage(context)
    page.show()
    page.apply_data({"providers": providers, "models": []})
    page.tabs.set_current("供应商配置", emit=True)
    app.processEvents()
    assert page.stack.currentIndex() == 1
    assert page.models_table.rowCount() == 0
    assert page.models_table._empty.isVisibleTo(page.models_table)

    # 模拟 10 秒定时器发起的在途刷新尚未返回。
    page.refresh()
    assert len(pending) == 1
    assert page._loading is True

    monkeypatch.setattr(AIModelDialog, "exec", lambda self: AIModelDialog.DialogCode.Accepted)
    monkeypatch.setattr(
        AIModelDialog,
        "payload",
        lambda self: {"provider_id": "prov-1", "model_name": "deepseek-chat"},
    )

    page.add_model()
    app.processEvents()

    # 异步保存请求在途期间必须展示 LoadingOverlay。
    assert len(pending) == 2
    assert page.overlay.isVisibleTo(page)

    # 保存返回后关闭遮罩、立刻切回模型列表、渲染新模型行，并发起强制刷新。
    _, save_ok, _ = pending[1]
    save_ok(created_model)  # type: ignore[operator]
    app.processEvents()
    assert not page.overlay.isVisibleTo(page)
    assert page.stack.currentIndex() == 0
    assert page.models_table.rowCount() == 1
    assert not page.models_table._empty.isVisibleTo(page.models_table)
    assert len(pending) == 3

    # 旧轮询带着空模型列表回来：必须被序号校验丢弃。
    _, stale_ok, _ = pending[0]
    stale_ok({"providers": providers, "models": []})  # type: ignore[operator]
    app.processEvents()
    assert page.models_table.rowCount() == 1
    assert not page.models_table._empty.isVisibleTo(page.models_table)

    # 强制刷新带着最新列表回来：正常维持 1 行。
    _, fresh_ok, _ = pending[2]
    fresh_ok({"providers": providers, "models": [created_model]})  # type: ignore[operator]
    app.processEvents()
    assert page.models_table.rowCount() == 1

    page.deleteLater()
    context.close()
    app.processEvents()


def test_llm_model_and_provider_test_show_loading_overlay() -> None:
    """LlmPage 单模型测试与供应商连通测试均异步执行并展示 Loading 遮罩与按钮加载态。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.llm.llm import LlmPage

    app = _app()
    context = DesktopContext()
    pending: list[tuple[object, object, object]] = []
    context.fetch_async = lambda fetcher, ok, err: pending.append((fetcher, ok, err))  # type: ignore[method-assign]

    providers = [
        {
            "provider_id": "prov-1",
            "name": "DeepSeek",
            "base_url": "https://api.deepseek.com",
            "has_api_key": True,
            "api_key_hint": "sk-****",
            "enabled": True,
        }
    ]
    models = [
        {
            "model_id": "mod-1",
            "provider_id": "prov-1",
            "model_name": "deepseek-chat",
            "label": "DeepSeek Chat",
            "enabled": True,
            "is_default": True,
        }
    ]

    page = LlmPage(context)
    page.show()
    page.apply_data({"providers": providers, "models": models})
    app.processEvents()
    assert not page.overlay.isVisibleTo(page)

    # 单模型测试：异步触发并展示遮罩。
    page._on_model_action("test", "mod-1")
    app.processEvents()
    assert len(pending) == 1
    assert page.overlay.isVisibleTo(page)

    _, model_test_ok, _ = pending[0]
    model_test_ok({"ok": True, "message": "测试通过"})  # type: ignore[operator]
    app.processEvents()
    assert not page.overlay.isVisibleTo(page)

    # 供应商连通测试：按钮与遮罩同时进入 loading，失败回调同样恢复状态。
    page.test_provider()
    app.processEvents()
    assert len(pending) == 2
    assert page.test_conn_btn.is_loading()
    assert page.overlay.isVisibleTo(page)

    _, _, provider_test_fail = pending[1]
    provider_test_fail("请求超时")  # type: ignore[operator]
    app.processEvents()
    assert not page.test_conn_btn.is_loading()
    assert not page.overlay.isVisibleTo(page)

    page.deleteLater()
    context.close()
    app.processEvents()


def test_exchange_test_connection_overlay_survives_background_refresh() -> None:
    """交易所测试连接期间收到自动刷新返回，不得提前隐藏遮罩，测试完成后才恢复。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.exchange.exchange import ExchangePage

    app = _app()
    context = DesktopContext()
    pending: list[tuple[object, object, object]] = []
    context.fetch_async = lambda fetcher, ok, err: pending.append((fetcher, ok, err))  # type: ignore[method-assign]

    page = ExchangePage(context)
    page.show()
    page.apply_data(
        {"exchanges": _EXCHANGES, "accounts": _ACCOUNTS, "account": {}, "fetched_at_ms": 1_000}
    )
    app.processEvents()

    page.refresh()
    page.test_connection()
    app.processEvents()
    assert len(pending) == 2
    assert page.test_button.is_loading()
    assert page.overlay.isVisibleTo(page)

    # 在途自动刷新先结束：测试连接仍在运行，遮罩必须保持可见。
    _, refresh_ok, _ = pending[0]
    refresh_ok(
        {"exchanges": _EXCHANGES, "accounts": _ACCOUNTS, "account": {}, "fetched_at_ms": 1_500}
    )  # type: ignore[operator]
    app.processEvents()
    assert page.test_button.is_loading()
    assert page.overlay.isVisibleTo(page)

    # 测试连接完成后，按钮与遮罩一起恢复。
    _, test_ok, _ = pending[1]
    test_ok({"ok": True, "equity": "1000", "available": "1000"})  # type: ignore[operator]
    app.processEvents()
    assert not page.test_button.is_loading()
    assert not page.overlay.isVisibleTo(page)

    page.deleteLater()
    context.close()
    app.processEvents()


def test_trading_cancel_and_close_run_async_with_loading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """交易管理撤单与平仓均走异步请求并展示/收起 LoadingOverlay。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.trading.trading.trading import TradingPage

    app = _app()
    context = DesktopContext()
    context.account_id = 1
    pending: list[tuple[object, object, object]] = []
    context.fetch_async = lambda fetcher, ok, err: pending.append((fetcher, ok, err))  # type: ignore[method-assign]
    monkeypatch.setattr(
        "astra_trade.desktop.views.trading.trading.trading.confirm", lambda *args, **kwargs: True
    )
    errors: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "astra_trade.desktop.views.trading.trading.trading.error",
        lambda _parent, title, message, **_kwargs: errors.append((title, message)),
    )

    page = TradingPage(context)
    page.show()
    app.processEvents()
    assert not page.overlay.isVisibleTo(page)

    page._cancel_order("ord-1")
    app.processEvents()
    assert len(pending) == 1
    assert page.overlay.isVisibleTo(page)

    _, cancel_ok, _ = pending[0]
    cancel_ok({"status": "canceled"})  # type: ignore[operator]
    app.processEvents()
    assert not page.overlay.isVisibleTo(page)
    assert len(pending) == 2  # 成功后触发 force refresh

    page._close_position("BTC-USDT", "long", "1")
    app.processEvents()
    assert len(pending) == 3
    assert page.overlay.isVisibleTo(page)

    _, _, close_fail = pending[2]
    close_fail("交易所超时")  # type: ignore[operator]
    app.processEvents()
    assert not page.overlay.isVisibleTo(page)

    page.deleteLater()
    context.close()
    app.processEvents()


def test_exchange_page_cash_flow_fetches_async_and_opens_dialog(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """点击资金流水应异步拉取流水、期间显示遮罩，返回后弹窗展示流水。"""
    import astra_trade.desktop.views.config.exchange.exchange as exchange_module
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.exchange.exchange import ExchangePage

    app = _app()
    context = DesktopContext()
    pending: list[tuple[object, object, object]] = []
    context.fetch_async = lambda fetcher, ok, err: pending.append((fetcher, ok, err))  # type: ignore[method-assign]

    opened: list[tuple[object, ...]] = []

    class _StubDialog:
        def __init__(self, *args: object, **kwargs: object) -> None:
            opened.append((*args, kwargs))

        def exec(self) -> int:
            return 0

    monkeypatch.setattr(exchange_module, "CashFlowDialog", _StubDialog)

    page = ExchangePage(context)
    page.show()
    page.apply_data(
        {"exchanges": _EXCHANGES, "accounts": _ACCOUNTS, "account": {}, "fetched_at_ms": 1_000}
    )
    app.processEvents()

    # 资金流水按钮只在模拟交易所的账户上出现。
    page._select("2")
    button = page._account_cards[21].actions.button("cashflow|21")
    assert button is not None
    button.click()
    app.processEvents()

    # 请求在途：遮罩可见，弹窗还没打开。
    assert len(pending) == 1
    assert page.overlay.isVisibleTo(page)
    assert opened == []

    _, ok, _ = pending[0]
    ok(
        [
            {
                "flow_id": 1,
                "flow_type": "deposit",
                "amount": "500",
                "balance_after": "1500",
                "currency": "USDT",
                "remark": "充入模拟资金",
                "created_at_ms": 1_000,
            }
        ]
    )  # type: ignore[operator]
    app.processEvents()

    # 返回后收起遮罩，并用账户名 + 流水 + 当前余额打开弹窗。
    assert not page.overlay.isVisibleTo(page)
    assert len(opened) == 1
    assert opened[0][1] == "HTX 备用"
    flows = opened[0][2]
    assert isinstance(flows, list) and len(flows) == 1
    assert opened[0][3]["balance"] == "10000.00"

    page.deleteLater()
    context.close()
    app.processEvents()


def test_exchange_page_cash_flow_failure_shows_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """读取流水失败时收起遮罩并报错，不弹空弹窗。"""
    import astra_trade.desktop.views.config.exchange.exchange as exchange_module
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.exchange.exchange import ExchangePage

    app = _app()
    context = DesktopContext()
    pending: list[tuple[object, object, object]] = []
    context.fetch_async = lambda fetcher, ok, err: pending.append((fetcher, ok, err))  # type: ignore[method-assign]

    errors: list[tuple[str, str]] = []
    monkeypatch.setattr(
        exchange_module,
        "error",
        lambda _parent, title, message, **_kwargs: errors.append((title, message)),
    )
    opened: list[object] = []
    monkeypatch.setattr(
        exchange_module, "CashFlowDialog", lambda *args, **kwargs: opened.append(args) or None
    )

    page = ExchangePage(context)
    page.show()
    page.apply_data(
        {"exchanges": _EXCHANGES, "accounts": _ACCOUNTS, "account": {}, "fetched_at_ms": 1_000}
    )
    app.processEvents()

    page.show_cash_flows(_ACCOUNTS[1])
    app.processEvents()
    assert len(pending) == 1
    assert page.overlay.isVisibleTo(page)

    _, _, failed = pending[0]
    failed("连接被拒绝")  # type: ignore[operator]
    app.processEvents()

    assert not page.overlay.isVisibleTo(page)
    assert opened == []
    assert errors == [("读取失败", "连接被拒绝")]

    page.deleteLater()
    context.close()
    app.processEvents()
