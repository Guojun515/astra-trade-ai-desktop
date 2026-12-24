"""第二阶段核心页面无头冒烟测试。"""

from __future__ import annotations

import importlib.util
from collections.abc import Sequence
from typing import Any

import pytest

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None,
    reason="未安装 PySide6（uv sync --extra ui）",
)


def _app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_dashboard_renders_kpi_and_badge_tables() -> None:
    """验证仪表盘 KPI、方向/状态徽章与事件分类。"""
    from astra_trade.desktop.components.common.status_badge import StatusBadge
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.overview.dashboard.dashboard import DashboardPage

    app = _app()
    context = DesktopContext()
    page = DashboardPage(context)
    page.apply_data(
        {
            "account": {
                "equity": "12345.67",
                "available": "9000",
                "unrealized_pnl": "-123.45",
            },
            "positions": [
                {
                    "symbol": "BTC-USDT",
                    "position_side": "long",
                    "volume": "0.01",
                    "entry_price": "64000",
                    "mark_price": "65000",
                    "unrealized_pnl": "10",
                }
            ],
            "strategies": [
                {
                    "name": "趋势",
                    "symbol": "BTC-USDT",
                    "mode": "DIRECT",
                    "status": "running",
                    "budget": "1000",
                    "stop_loss_enabled": True,
                }
            ],
            "events": [
                {
                    "created_at_ms": 1765200000000,
                    "event_type": "strategy_paused",
                    "payload": {"id": "x"},
                }
            ],
            "worker": {},
        }
    )
    assert page.cards["equity"].value_label.text() == "12,345.67"
    assert page.cards["equity"].unit_label.text() == "USDT"
    assert isinstance(page.positions.cellWidget(0, 1), StatusBadge)
    assert isinstance(page.strategies.cellWidget(0, 3), StatusBadge)
    assert isinstance(page.events.cellWidget(0, 1), StatusBadge)
    assert page.event_filter.current == "全部"
    page.deleteLater()
    context.close()
    app.processEvents()


def test_dashboard_total_pnl_shows_realized_not_equity_delta() -> None:
    """累计与区间盈亏都展示成交口径的已实现盈亏，副标题不再声称来自权益快照。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.overview.dashboard.dashboard import DashboardPage

    app = _app()
    context = DesktopContext()
    page = DashboardPage(context)
    page.apply_data(
        {
            "account": {"equity": "1500", "available": "1500", "unrealized_pnl": "0"},
            "positions": [],
            "strategies": [],
            "events": [],
            "pnl": {
                # 权益从 1000 变成 1500 是因为充入本金，两个盈亏都只能是成交口径。
                "range_pnl": "3.2",
                "total_pnl": "-6.8",
                "latest_equity": "1500",
            },
            "worker": {},
        }
    )
    total = page.cards["total"]
    assert total.value_label.text() == "-6.80"
    assert total.hint_label.text() == "已实现盈亏（扣手续费）"
    assert "权益快照" not in total.hint_label.text()
    # 区间盈亏同样按成交汇总，不再展示权益区间变动。
    today = page.cards["today"]
    assert today.value_label.text() == "+3.20"
    assert today.hint_label.text() == "已实现盈亏（扣手续费）"
    page.deleteLater()
    context.close()
    app.processEvents()


def test_dashboard_total_pnl_empty_hint_without_fills() -> None:
    """没有成交时累计盈亏显示占位符，而不是把缺失当成 0。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.overview.dashboard.dashboard import DashboardPage

    app = _app()
    context = DesktopContext()
    page = DashboardPage(context)
    page.apply_data(
        {
            "account": {"equity": "1000", "available": "1000", "unrealized_pnl": "0"},
            "positions": [],
            "strategies": [],
            "events": [],
            "pnl": {"range_pnl": None, "total_pnl": None, "latest_equity": "1000"},
            "worker": {},
        }
    )
    total = page.cards["total"]
    assert total.value_label.text() == "--"
    assert total.hint_label.text() == "暂无成交记录"
    today = page.cards["today"]
    assert today.value_label.text() == "--"
    assert today.hint_label.text() == "暂无成交记录"
    page.deleteLater()
    context.close()
    app.processEvents()


def test_dashboard_event_summary_and_params_dialog(monkeypatch: object) -> None:
    """事件详情列为人话摘要；「参数」弹窗含键值与原始 JSON。"""
    from PySide6.QtWidgets import QPushButton

    import astra_trade.desktop.components.common.event_params as event_params_module
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.overview.dashboard.dashboard import DashboardPage

    app = _app()
    context = DesktopContext()
    page = DashboardPage(context)
    shown: list[dict[str, object]] = []

    def _fake_info(parent: object, title: str, message: str, **kwargs: object) -> None:
        shown.append({"title": title, "message": message, "detail": kwargs.get("detail", "")})

    monkeypatch.setattr(  # type: ignore[attr-defined]
        event_params_module.MessageDialog, "info", staticmethod(_fake_info)
    )
    page.apply_data(
        {
            "account": {"equity": "1000"},
            "positions": [],
            "strategies": [],
            "events": [
                {
                    "created_at_ms": 1765200000000,
                    "local_order_id": "ord_1",
                    "event_type": "order_filled",
                    "payload": {
                        "status": "filled",
                        "filled_volume": "0.01",
                        "avg_price": "48100",
                        "detail": {"trade_id": "T1", "volume": "0.01"},
                    },
                },
                {
                    "created_at_ms": 1765200003000,
                    "event_type": "trading_resumed",
                    "payload": {},
                },
            ],
            "worker": {},
        }
    )
    # 详情列是人话摘要：含类型中文与关键字段，不出现 JSON 大括号。
    summary = page.events.item(0, 2).text()
    assert "订单成交" in summary
    assert "已成交 0.01" in summary
    assert "成交均价 48,100.00" in summary
    assert "{" not in summary and "}" not in summary
    button = page.events.cellWidget(0, 3)
    assert isinstance(button, QPushButton)
    assert button.isEnabled()
    # 无附加参数的事件禁用参数入口。
    assert page.events.cellWidget(1, 3).isEnabled() is False

    event_params_module.show_event_params(page, page._events_all[0])
    assert shown, "点击参数应弹出参数弹窗"
    assert shown[0]["title"] == "事件参数 · 订单成交"
    message = str(shown[0]["message"])
    assert "订单：ord_1" in message
    assert "订单状态：已成交" in message
    assert "成交均价：48,100.00" in message
    # 技术详情区保留原始 JSON，供复制排查。
    detail = str(shown[0]["detail"])
    assert '"avg_price": "48100"' in detail

    page.deleteLater()
    context.close()
    app.processEvents()


def test_strategy_page_summary_and_inline_actions() -> None:
    """验证策略汇总、状态徽章与行内操作。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.utils.formatting import time_text
    from astra_trade.desktop.views.trading.strategy.strategy import StrategyPage

    app = _app()
    context = DesktopContext()
    page = StrategyPage(context)
    page.apply_data(
        [
            {
                "strategy_id": "btc",
                "name": "BTC 趋势",
                "symbol": "BTC-USDT",
                "mode": "DIRECT",
                "status": "running",
                "source": "AGENT",
                "agent_monitored": True,
                "health": "healthy",
                "budget": "1000",
                "stop_loss_enabled": True,
                "occupied_notional": "300",
                "occupied_source": "position",
                "risk_position_limit": "5000",
                "created_at_ms": 1_765_336_800_000,
                "updated_at_ms": 1_765_340_000_000,
                "ai_decision": {
                    "action": "open_direct",
                    "direction": "long",
                    "confidence": "0.8",
                },
            },
            {
                "strategy_id": "eth",
                "name": "ETH 网格",
                "symbol": "ETH-USDT",
                "mode": "GRID",
                "status": "paused",
                "agent_monitored": False,
                "budget": "800",
                "stop_loss_enabled": True,
                "occupied_notional": "800",
                "occupied_source": "plan",
                "risk_position_limit": "5000",
            },
            {
                "strategy_id": "draft",
                "name": "待启动策略",
                "symbol": "BTC-USDT",
                "mode": "DIRECT",
                "status": "draft",
                "budget": "200",
                "stop_loss_enabled": True,
                "occupied_notional": "200",
                "occupied_source": "config",
                "risk_position_limit": "5000",
            },
            {
                "strategy_id": "stopped",
                "name": "已停止策略",
                "symbol": "ETH-USDT",
                "mode": "DIRECT",
                "status": "stopped",
                "budget": "300",
                "stop_loss_enabled": True,
                "occupied_notional": "150",
                "occupied_source": "config",
                "risk_position_limit": "5000",
            },
        ]
    )
    assert page.summary["running"].value_label.text() == "1"
    assert page.summary["paused"].value_label.text() == "1"
    # 已停止策略的 150 不计入总占用与单币种峰值。
    assert page.summary["occupied"].value_label.text() == "1,300.00"
    assert "16.0%" in page.summary["occupied"].hint_label.text()
    card = page._row_cards["btc"]
    assert card.code_label.text() == "btc"
    assert card.code_label.toolTip() == "btc"
    assert card.source_chip.text() == "来源: Agent 创建"
    # 摘要条展示创建时间（精确到分钟），悬停可看创建/更新时间。
    created_text = time_text(1_765_336_800_000).rsplit(":", 1)[0]
    assert card.time_label.text() == f"创建 {created_text}"
    assert "更新" in card.time_label.toolTip()
    # 缺省时间戳时占位，不会报错。
    assert page._row_cards["draft"].time_label.text() == "创建 --"
    assert card.status_badge.text() == "●  运行中"
    assert card.health_badge.text() == "引擎健康"
    assert card.name_label.text() == "BTC 趋势"
    assert card.meta_label.text() == "BTC-USDT · 直接交易"
    assert card.decision_label.text() == "开仓 · 做多"
    assert card.decision_label.property("trend") == "up"
    assert card.confidence_label.text() == "置信度 80%"
    assert card.occupied_label.text() == "实际占用 300.00 USDT"
    assert "预算 1,000.00 USDT" in card.occupied_label.toolTip()
    assert "单币种上限 5,000.00 USDT" in card.occupied_label.toolTip()
    assert card.stop_chip.text() == "止损: 已启用"
    assert card.take_profit_chip.text() == "止盈: 监控中"
    assert page._row_cards["eth"].take_profit_chip.text() == "止盈: 未监控"
    assert card.button("pause|btc") is not None
    assert card.button("detail|btc") is not None
    assert card.button("close|btc") is not None
    assert card.button("close|btc").property("tone") == "danger"
    assert card.button("edit|btc") is None
    assert page._row_cards["draft"].button("edit|draft") is not None
    stopped = page._row_cards["stopped"]
    assert stopped.button("detail|stopped") is not None
    assert stopped.button("start|stopped") is None
    assert stopped.button("close|stopped") is None
    assert stopped.take_profit_chip.text() == "止盈: Agent 已停止"
    page._select_row("btc")
    assert page.selected_id() == "btc"
    assert card.property("selected") == "true"

    # 状态筛选与搜索框只重建匹配行。
    page.filter_control.set_current("运行中", emit=True)
    app.processEvents()
    assert set(page._row_cards) == {"btc"}
    page.filter_control.set_current("全部", emit=True)
    page.search.setText("网格")
    app.processEvents()
    assert set(page._row_cards) == {"eth"}
    page.search.clear()
    app.processEvents()
    assert set(page._row_cards) == {"btc", "eth", "draft", "stopped"}

    page.apply_data([])
    assert not page.empty_state.isHidden()
    page.deleteLater()
    context.close()
    app.processEvents()


def test_strategy_row_card_shows_full_code() -> None:
    """摘要条展示完整策略编码，复制与提示使用同一值。"""
    from astra_trade.desktop.components.trading.strategy_row_card import StrategyRowCard
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS

    app = _app()
    code = "str_757bbab87417498a9ddeb8f9edba809f"
    card = StrategyRowCard(
        {
            "strategy_id": code,
            "name": "AI DIRECT BTC-USDT",
            "symbol": "BTC-USDT",
            "mode": "DIRECT",
            "status": "running",
        },
        LIGHT_TOKENS,
    )
    assert card.code_label.text() == code
    assert card.code_label.toolTip() == code
    assert card.source_chip.height() == 20
    card.deleteLater()
    app.processEvents()


def test_strategy_row_card_marks_halted_take_profit() -> None:
    """已停止与停止中的策略止盈 chip 显示 Agent 已停止，不带监控强调色。"""
    from astra_trade.desktop.components.trading.strategy_row_card import StrategyRowCard
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS

    app = _app()
    for status in ("stopped", "stopping"):
        card = StrategyRowCard(
            {
                "strategy_id": f"str_{status}",
                "name": "AI DIRECT BTC-USDT",
                "symbol": "BTC-USDT",
                "mode": "DIRECT",
                "status": status,
                "agent_monitored": True,
                "direct": {"direction": "long"},
            },
            LIGHT_TOKENS,
        )
        assert card.dir_badge.text() == "做多"
        assert card.take_profit_chip.text() == "止盈: Agent 已停止"
        assert card.take_profit_chip.property("tone") != "accent"
        card.deleteLater()
    app.processEvents()


def test_strategy_row_card_actions_for_abnormal_statuses() -> None:
    """非正常状态不提供平仓操作，已过期策略不提供启动操作。"""
    from astra_trade.desktop.components.trading.strategy_row_card import StrategyRowCard
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS

    app = _app()
    for status in ("draft", "error", "stopping", "expired"):
        card = StrategyRowCard(
            {
                "strategy_id": f"str_{status}",
                "name": "AI DIRECT BTC-USDT",
                "symbol": "BTC-USDT",
                "mode": "DIRECT",
                "status": status,
            },
            LIGHT_TOKENS,
        )
        assert card.button(f"close|str_{status}") is None
        card.deleteLater()
    expired = StrategyRowCard(
        {
            "strategy_id": "str_expired",
            "name": "AI DIRECT BTC-USDT",
            "symbol": "BTC-USDT",
            "mode": "DIRECT",
            "status": "expired",
        },
        LIGHT_TOKENS,
    )
    assert expired.button("start|str_expired") is None
    assert expired.button("edit|str_expired") is None
    assert expired.button("detail|str_expired") is not None
    expired.deleteLater()
    app.processEvents()


def test_strategy_detail_shows_agent_provenance_and_health() -> None:
    """验证策略详情展示策略编码、止盈监控、创建来源与引擎健康。"""
    from PySide6.QtWidgets import QLabel

    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS
    from astra_trade.desktop.views.trading.strategy.strategy_detail import StrategyDetailDialog

    app = _app()
    dialog = StrategyDetailDialog(
        {
            "strategy_id": "str_757bbab87417498a9ddeb8f9edba809f",
            "name": "Agent 网格",
            "symbol": "BTC-USDT",
            "mode": "GRID",
            "status": "running",
            "source": "AGENT",
            "source_execution_id": "run_1",
            "source_decision_id": "decision_1",
            "agent_monitored": True,
            "grid": {"take_profit_mode": "MANUAL", "take_profit_distance": "20"},
            "health": "unavailable",
            "open_order_count": 2,
            "generation": 3,
            "created_at_ms": 1_765_336_800_000,
            "updated_at_ms": 1_765_340_000_000,
        },
        LIGHT_TOKENS,
    )

    text = "\n".join(label.text() for label in dialog.findChildren(QLabel))
    assert "策略编码：str_757bbab87417498a9ddeb8f9edba809f" in text
    assert "止盈模式：固定距离 · Agent 监控：监控中" in text
    assert "创建来源：Agent 创建" in text
    assert "运行 ID：run_1" in text
    assert "决策 ID：decision_1" in text
    assert "引擎健康：不可用" in text
    assert "创建时间：" in text
    assert "更新时间：" in text
    assert "挂单数：2" in text
    assert "网格代次：3" in text
    dialog.deleteLater()
    app.processEvents()


def test_strategy_detail_marks_halted_agent_monitor() -> None:
    """已停止与停止中的策略详情显示 Agent 监控已停止。"""
    from PySide6.QtWidgets import QLabel

    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS
    from astra_trade.desktop.views.trading.strategy.strategy_detail import StrategyDetailDialog

    app = _app()
    for status in ("stopped", "stopping"):
        dialog = StrategyDetailDialog(
            {
                "strategy_id": f"str_{status}",
                "name": "Agent 网格",
                "symbol": "BTC-USDT",
                "mode": "GRID",
                "status": status,
                "source": "AGENT",
                "agent_monitored": True,
                "grid": {"take_profit_mode": "AGENT"},
            },
            LIGHT_TOKENS,
        )

        text = "\n".join(label.text() for label in dialog.findChildren(QLabel))
        assert "Agent 监控：已停止" in text
        dialog.deleteLater()
    app.processEvents()


def test_strategy_detail_lists_multiple_ai_decisions() -> None:
    """AI 决策页签展示归属本策略的多轮决策。"""
    from astra_trade.desktop.components.common.data_table import DataTable
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS
    from astra_trade.desktop.views.trading.strategy.strategy_detail import StrategyDetailDialog

    app = _app()
    dialog = StrategyDetailDialog(
        {
            "strategy_id": "str_1",
            "name": "BTC 策略",
            "symbol": "BTC-USDT",
            "mode": "DIRECT",
            "status": "running",
            "ai_decisions": [
                {
                    "created_at_ms": 1_765_340_000_000,
                    "action": "hold",
                    "direction": "",
                    "confidence": "0.4",
                    "reason": "震荡观望",
                    "strategy_id": "str_1",
                },
                {
                    "created_at_ms": 1_765_336_800_000,
                    "action": "open_direct",
                    "direction": "long",
                    "confidence": "0.8",
                    "reason": "突破",
                    "strategy_id": None,
                },
            ],
        },
        LIGHT_TOKENS,
    )

    table = next(table for table in dialog.findChildren(DataTable) if table.columnCount() == 5)
    assert table.rowCount() == 2
    assert table.item(0, 4).text() == "震荡观望"
    assert table.item(1, 3).text() == "80%"
    dialog.deleteLater()
    app.processEvents()


def test_strategy_detail_falls_back_to_latest_decision() -> None:
    """旧版 Worker 只返回 ai_decision 时仍能展示一条决策。"""
    from astra_trade.desktop.components.common.data_table import DataTable
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS
    from astra_trade.desktop.views.trading.strategy.strategy_detail import StrategyDetailDialog

    app = _app()
    dialog = StrategyDetailDialog(
        {
            "strategy_id": "str_2",
            "name": "ETH 策略",
            "symbol": "ETH-USDT",
            "ai_decision": {
                "created_at_ms": 1_765_340_000_000,
                "action": "hold",
                "direction": "",
                "confidence": "0.5",
                "reason": "等待信号",
                "strategy_id": "str_2",
            },
        },
        LIGHT_TOKENS,
    )

    table = next(table for table in dialog.findChildren(DataTable) if table.columnCount() == 5)
    assert table.rowCount() == 1
    assert table.item(0, 4).text() == "等待信号"
    dialog.deleteLater()
    app.processEvents()


def test_strategy_detail_params_tab_renders_structured_form() -> None:
    """参数页签改为表单化只读展示，状态栏不再输出元组字符串。"""
    from PySide6.QtWidgets import QLabel, QLineEdit, QTabWidget, QTextEdit

    from astra_trade.desktop.components.common.data_table import DataTable
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS
    from astra_trade.desktop.views.trading.strategy.strategy_detail import StrategyDetailDialog

    app = _app()
    grid_dialog = StrategyDetailDialog(
        {
            "strategy_id": "str_grid_1",
            "name": "AI GRID DOGE-USDT",
            "symbol": "DOGE-USDT",
            "mode": "GRID",
            "status": "running",
            "source": "AGENT",
            "source_execution_id": "agx_1",
            "source_decision_id": "dec_1",
            "budget": "300",
            "occupied_notional": "23.5175",
            "agent_monitored": True,
            "stop_loss_enabled": True,
            "created_at_ms": 1_765_336_800_000,
            "updated_at_ms": 1_765_340_000_000,
            "grid": {
                "grid_mode": "NEUTRAL",
                "lower_price": "0.045",
                "upper_price": "0.055",
                "grid_count": 10,
                "quantity_per_grid": "1",
                "contract_size": "10",
                "price_tick": "0.000001",
                "take_profit_mode": "AGENT",
                "take_profit_distance": None,
                "stop_atr_multiplier": "2.0",
                "max_position_amount": "300",
            },
            "executions": [
                {
                    "created_at_ms": 1_765_340_000_000,
                    "event_type": "started",
                    "status": "running",
                    "message": "策略已启动",
                }
            ],
        },
        LIGHT_TOKENS,
    )

    label_text = "\n".join(label.text() for label in grid_dialog.findChildren(QLabel))
    assert "状态 运行中" in label_text
    assert "('运行中'" not in label_text

    tabs = grid_dialog.findChild(QTabWidget)
    assert tabs is not None
    params_tab = tabs.widget(0)
    assert params_tab.findChildren(QTextEdit) == []
    values = [editor.text() for editor in params_tab.findChildren(QLineEdit)]
    assert all(editor.isReadOnly() for editor in params_tab.findChildren(QLineEdit))
    assert {"中性", "10 格", "0.045", "0.055", "1", "10", "0.000001", "AI 决策", "已开启"}.issubset(
        set(values)
    )

    exec_table = next(
        table for table in grid_dialog.findChildren(DataTable) if table.columnCount() == 4
    )
    assert exec_table.item(0, 2).text() == "运行中"
    grid_dialog.deleteLater()

    direct_dialog = StrategyDetailDialog(
        {
            "strategy_id": "str_direct_1",
            "name": "BTC 直接策略",
            "symbol": "BTC-USDT",
            "mode": "DIRECT",
            "status": "paused",
            "source": "MANUAL",
            "budget": "1000",
            "direct": {
                "direction": "long",
                "amount": "200",
                "leverage": 5,
                "contract_size": "0.001",
                "price_tick": "0.1",
                "min_volume": "1",
                "take_profit_mode": "MANUAL",
                "take_profit_distance": "25",
            },
        },
        LIGHT_TOKENS,
    )
    direct_tabs = direct_dialog.findChild(QTabWidget)
    assert direct_tabs is not None
    direct_values = {editor.text() for editor in direct_tabs.widget(0).findChildren(QLineEdit)}
    assert {"做多", "200.00", "5×", "0.001", "0.1", "固定距离", "25.00"}.issubset(direct_values)
    direct_dialog.deleteLater()
    app.processEvents()


def test_strategy_wizard_edit_prefills_and_locks_identity() -> None:
    """编辑向导回填 DIRECT 参数并锁定交易对与模式。"""
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS
    from astra_trade.desktop.views.trading.strategy.strategy_wizard import StrategyWizard

    app = _app()
    dialog = StrategyWizard(
        LIGHT_TOKENS,
        strategy={
            "strategy_id": "str_1",
            "name": "BTC 策略",
            "symbol": "BTC-USDT",
            "mode": "DIRECT",
            "status": "draft",
            "budget": "1500",
            "direct": {
                "direction": "short",
                "amount": "200",
                "leverage": 5,
                "contract_size": "0.001",
                "take_profit_mode": "MANUAL",
                "take_profit_distance": "20",
            },
        },
    )

    assert dialog.windowTitle() == "编辑策略"
    assert dialog.name.text() == "BTC 策略"
    assert dialog.symbol.currentText() == "BTC-USDT"
    assert not dialog.symbol.isEnabled()
    assert not dialog.mode.isEnabled()
    assert dialog.budget.value() == 1500
    assert dialog.direction.currentData() == "short"
    assert dialog.amount.value() == 200
    assert dialog.leverage.value() == 5
    assert dialog.contract_size.value() == 0.001
    payload = dialog.payload()
    assert payload["strategy_id"] == "str_1"
    assert payload["direction"] == "short"
    assert payload["take_profit_distance"] == 20
    dialog.deleteLater()
    app.processEvents()


def test_strategy_wizard_agent_strategy_readonly_take_profit() -> None:
    """Agent 策略编辑时止盈模式与距离只读，且不提交止盈字段。"""
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS
    from astra_trade.desktop.views.trading.strategy.strategy_wizard import StrategyWizard

    app = _app()
    dialog = StrategyWizard(
        LIGHT_TOKENS,
        strategy={
            "strategy_id": "str_2",
            "name": "Agent 策略",
            "symbol": "BTC-USDT",
            "mode": "DIRECT",
            "status": "stopped",
            "source": "AGENT",
            "budget": "1000",
            "direct": {
                "direction": "long",
                "amount": "100",
                "leverage": 3,
                "contract_size": "0.001",
                "take_profit_mode": "NONE",
            },
        },
    )

    # 历史 NONE 归一为风控可用的 AGENT，且止盈控件禁用。
    assert dialog.take_profit_mode.currentData() == "AGENT"
    assert not dialog.take_profit_mode.isEnabled()
    assert not dialog.take_profit_distance.isEnabled()
    payload = dialog.payload()
    assert "take_profit_mode" not in payload
    assert "take_profit_distance" not in payload
    dialog.deleteLater()
    app.processEvents()


def test_strategy_wizard_budget_follows_risk_position_limit() -> None:
    """策略预算只读，并由风控单策略最大名义仓位同步填充。"""
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS
    from astra_trade.desktop.views.trading.strategy.strategy_wizard import StrategyWizard

    app = _app()
    wizard = StrategyWizard(LIGHT_TOKENS)
    assert wizard.budget.isReadOnly()

    wizard._max_position_amount = 5000
    wizard._apply_risk_defaults()

    assert wizard.budget.value() == 5000
    wizard.deleteLater()
    app.processEvents()


def test_strategy_wizard_blocks_amount_over_risk_limit() -> None:
    """名义金额超过风控单笔上限时禁用提交，并按上限收敛默认值。"""
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS
    from astra_trade.desktop.views.trading.strategy.strategy_wizard import StrategyWizard

    app = _app()
    wizard = StrategyWizard(LIGHT_TOKENS)
    wizard._risk_ready = True
    wizard._max_position_amount = 100.0
    wizard._max_leverage = 10
    wizard._contract_ready = True
    wizard.amount.setValue(100)
    wizard.leverage.setValue(3)
    wizard._sync_amount_limit()

    assert wizard.amount_hint.text().startswith("名义金额 300.00")
    assert wizard._submit_button.isEnabled() is False

    wizard._apply_risk_defaults()
    assert wizard.amount.value() == pytest.approx(33.33333333)
    assert wizard._submit_button.isEnabled() is True

    wizard.deleteLater()
    app.processEvents()


def test_trading_page_tab_counts_and_context_actions() -> None:
    """验证交易 Tab 计数与撤单/平仓上下文操作。"""
    from PySide6.QtWidgets import QHeaderView

    from astra_trade.desktop.components.common.inline_actions import InlineActionsCell
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.utils.formatting import time_text
    from astra_trade.desktop.views.trading.trading.trading import TradingPage

    app = _app()
    context = DesktopContext()
    page = TradingPage(context)
    page.apply_data(
        {
            "orders": [
                {
                    "local_order_id": "ord-1",
                    "created_at_ms": 1765200000000,
                    "updated_at_ms": 1765203600000,
                    "symbol": "BTC-USDT",
                    "side": "buy",
                    "order_type": "limit",
                    "price": "47000",
                    "volume": "0.01",
                    "status": "new",
                    "strategy_id": "BTC 趋势",
                }
            ],
            "positions": [
                {
                    "symbol": "BTC-USDT",
                    "position_side": "long",
                    "margin_mode": "cross",
                    "volume": "0.01",
                    "available": "0.01",
                    "notional": "650",
                    "initial_margin": "65",
                    "entry_price": "64000",
                    "mark_price": "65000",
                    "unrealized_pnl": "10",
                    "profit_rate": "0.1538",
                    "margin_rate": "0.0093",
                    "leverage": "10",
                    "liquidation_price": "58000",
                }
            ],
            "events": [],
        }
    )
    assert page.tabs.tabText(0) == "当前委托 (1)"
    assert page.tabs.tabText(1) == "当前持仓 (1)"
    assert page.tabs.tabText(2) == "历史订单"
    assert page.tabs.tabText(3) == "盈亏分析"
    assert page.tabs.count() == 4
    # 限价单直接展示委托价，不再出现「市价」字样。
    assert page.orders.item(0, 5).text() == "47,000.00"
    # 当前委托方向列与历史订单口径一致：buy 非只平 → 开多。
    assert page.orders.item(0, 3).text() == "开多"
    # 更新时间与历史订单口径一致：位于策略列之后、操作列之前。
    assert page.orders.item(0, 9).text() == time_text(1765203600000)
    # 两表末列（当前委托为操作、历史订单为更新时间）不设固定宽度，拉伸填满剩余空间。
    assert page.orders.horizontalHeader().sectionResizeMode(10) == QHeaderView.ResizeMode.Stretch
    assert page.history.horizontalHeader().sectionResizeMode(9) == QHeaderView.ResizeMode.Stretch
    # 持仓改为与策略管理一致的复合行卡片：摘要条 + 多列主体 + 行内平仓。
    assert len(page.position_cards) == 1
    card = page.position_cards[0]
    assert card.symbol_label.text() == "BTC-USDT"
    assert card.side_badge.text() == "做多"
    assert card.mode_chip.text() == "全仓 10x"
    assert card.pnl_label.text() == "+10.00 USDT · +15.38%"
    assert card.pnl_label.property("trend") == "up"
    values = [column.content.text() for column in card.columns]
    # 张数、持仓量、保证金、保证金率、开仓均价、标记价、强平价。
    assert values == [
        "0.01",
        "650.00",
        "65.00",
        "0.9300%",
        "64,000.00",
        "65,000.00",
        "58,000.00",
    ]
    assert card.columns[0].content.toolTip() == "可用 0.01 张"
    order_cell = page.orders.cellWidget(0, 10)
    assert isinstance(order_cell, InlineActionsCell)
    assert order_cell.button("cancel|ord-1") is not None
    assert card.action_cell.button("close|BTC-USDT|long|0.01") is not None
    page.deleteLater()
    context.close()
    app.processEvents()


def test_trading_page_pnl_analysis_and_market_price() -> None:
    """市价单价格回退到成交均价；盈亏分析页签汇总 KPI 与两张表。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.utils.formatting import time_text
    from astra_trade.desktop.views.trading.trading.trading import TradingPage

    app = _app()
    context = DesktopContext()
    page = TradingPage(context)
    page.apply_data(
        {
            "orders": [
                {
                    "local_order_id": "ord-mkt",
                    "created_at_ms": 1765200000000,
                    "updated_at_ms": 1765203600000,
                    "symbol": "BTC-USDT",
                    "side": "sell",
                    "order_type": "market",
                    "price": None,
                    "avg_price": "96500",
                    "volume": "17",
                    "filled_volume": "17",
                    "status": "filled",
                },
                {
                    "local_order_id": "ord-old",
                    "created_at_ms": 1765100000000,
                    "symbol": "BTC-USDT",
                    "side": "buy",
                    "order_type": "limit",
                    "price": "90000",
                    "avg_price": "90000",
                    "volume": "1",
                    "filled_volume": "1",
                    "status": "filled",
                },
            ],
            "positions": [],
            "events": [],
            "pnl": {
                "days": 30,
                "summary": {
                    "realized_pnl": "175.5",
                    "fees": "1.2",
                    "fill_count": 2,
                    "win_count": 1,
                    "loss_count": 1,
                    "win_rate": 0.5,
                },
                "symbols": [
                    {
                        "symbol": "BTC-USDT",
                        "realized_pnl": "175.5",
                        "fees": "1.2",
                        "fill_count": 2,
                        "win_count": 1,
                        "loss_count": 1,
                        "win_rate": 0.5,
                    }
                ],
                "daily": [
                    {
                        "date": "12-10",
                        "realized_pnl": "175.5",
                        "fees": "1.2",
                        "fill_count": 2,
                    }
                ],
            },
        }
    )
    # 市价单没有委托价，价格列回退成成交均价的具体数额；历史订单按时间降序。
    assert page.history.item(0, 4).text() == "96,500.00"
    assert page.history.item(1, 4).text() == "90,000.00"
    # 时间列拆为下单时间与末列更新时间；缺失更新时间时显示占位符。
    assert page.history.item(0, 1).text() == time_text(1765200000000)
    assert page.history.item(0, 9).text() == time_text(1765203600000)
    assert page.history.item(1, 9).text() == "--"
    assert page.pnl_cards["realized"].value_label.text() == "+175.50"
    assert page.pnl_cards["realized"].value_label.property("trend") == "up"
    assert page.pnl_cards["fills"].value_label.text() == "2"
    assert page.pnl_cards["fills"].hint_label.text() == "30 日成交"
    assert page.pnl_cards["fees"].value_label.text() == "1.20"
    assert page.pnl_cards["win_rate"].value_label.text() == "50%"
    assert page.pnl_cards["win_rate"].hint_label.text() == "胜 1 负 1"
    # 没有持仓：浮盈卡片隐藏，未实现列留空；明细用与策略管理一致的行卡片。
    assert page.pnl_cards["unrealized"].isHidden() is True
    assert len(page.symbol_cards) == 1
    card = page.symbol_cards[0]
    assert card.symbol_label.text() == "BTC-USDT"
    assert card.realized_label.text() == "+175.50 USDT"
    assert card.realized_label.property("trend") == "up"
    assert card.unrealized_label.text() == "--"
    assert card.win_rate_label.text() == "50%"
    assert card.share_value_label.text() == "100.0%"
    assert page.pnl_daily.item(0, 0).text() == "12-10"
    assert page.pnl_daily.item(0, 2).text() == "2"
    assert page.pnl_daily.item(0, 3).text() == "+175.50"
    assert page.pnl_daily.item(0, 6).text() == "0% (胜0 负0)"
    # 已实现盈亏卡内嵌迷你走势线，位于数值行右侧；
    # 按交易对搜索可过滤明细。
    assert page.realized_sparkline.parent() is page.pnl_cards["realized"]
    assert page.pnl_cards["realized"].value_row.indexOf(page.realized_sparkline) >= 0
    page.symbol_search.setText("ETH")
    assert len(page.symbol_cards) == 0
    # 过滤到空集时显示空态，避免只剩一块空白面板。
    assert page.symbol_empty.isHidden() is False
    page.symbol_search.setText("BTC")
    assert len(page.symbol_cards) == 1
    assert page.symbol_empty.isHidden() is True
    page.deleteLater()
    context.close()
    app.processEvents()


def test_trading_history_direction_shows_open_close() -> None:
    """历史订单方向列按 side+reduce_only 推导为开空/平空/开多/平多。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.trading.trading.trading import TradingPage

    app = _app()
    context = DesktopContext()
    page = TradingPage(context)
    page.apply_data(
        {
            "orders": [
                # 卖出开空（reduce_only=0），时间较早 → 降序后排第二行。
                {
                    "local_order_id": "ord-open",
                    "created_at_ms": 1765100000000,
                    "symbol": "BTC-USDT",
                    "side": "sell",
                    "order_type": "market",
                    "avg_price": "46891.9",
                    "volume": "3",
                    "filled_volume": "3",
                    "reduce_only": False,
                    "status": "filled",
                },
                # 买入平空（reduce_only=1），时间较晚 → 第一行。
                {
                    "local_order_id": "ord-close",
                    "created_at_ms": 1765200000000,
                    "symbol": "BTC-USDT",
                    "side": "buy",
                    "order_type": "market",
                    "avg_price": "47365",
                    "volume": "3",
                    "filled_volume": "3",
                    "reduce_only": True,
                    "status": "filled",
                },
            ],
            "positions": [],
            "events": [],
            "pnl": {"days": 30, "summary": {}, "symbols": [], "daily": []},
        }
    )

    assert page.history.item(0, 3).text() == "平空"
    assert page.history.item(1, 3).text() == "开空"
    page.deleteLater()
    context.close()
    app.processEvents()


def test_order_action_label_matrix() -> None:
    """开/平文案覆盖四种组合，未知方向回退到买入/卖出。"""
    from astra_trade.desktop.utils.labels import order_action_label

    assert order_action_label("buy", False) == "开多"
    assert order_action_label("buy", True) == "平空"
    assert order_action_label("sell", False) == "开空"
    assert order_action_label("sell", True) == "平多"
    # reduce_only 兼容 0/1 整型编码。
    assert order_action_label("buy", 1) == "平空"
    assert order_action_label("buy", 0) == "开多"
    # 未知方向回退到原买入/卖出文案。
    assert order_action_label("buy", None) == "开多"
    assert order_action_label("", True) == ""


def test_trading_page_pnl_without_positions() -> None:
    """没有持仓时盈亏分析仍按成交汇总，未实现维度已移除。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.trading.trading.trading import TradingPage

    app = _app()
    context = DesktopContext()
    page = TradingPage(context)
    page.apply_data(
        {
            "orders": [],
            "positions": [],
            "events": [],
            "pnl": {
                "days": 30,
                "summary": {
                    "realized_pnl": "12.5",
                    "fees": "0.4",
                    "fill_count": 1,
                    "win_count": 1,
                    "loss_count": 0,
                    "win_rate": 1.0,
                },
                "symbols": [
                    {
                        "symbol": "BTC-USDT",
                        "realized_pnl": "12.5",
                        "fees": "0.4",
                        "fill_count": 1,
                        "win_count": 1,
                        "loss_count": 0,
                        "win_rate": 1.0,
                    }
                ],
                "daily": [
                    {"date": "12-10", "realized_pnl": "12.5", "fees": "0.4", "fill_count": 1}
                ],
            },
        }
    )

    # 盈亏分析只依赖成交：无持仓也照常展示。
    assert page.pnl_cards["realized"].value_label.text() == "+12.50"
    assert page.pnl_cards["fills"].value_label.text() == "1"
    assert page.pnl_cards["fees"].value_label.text() == "0.40"
    assert page.pnl_cards["win_rate"].value_label.text() == "100%"
    # 未实现盈亏来自实时持仓：无持仓时卡片隐藏。
    assert page.pnl_cards["unrealized"].isHidden() is True
    assert len(page.symbol_cards) == 1
    assert page.symbol_cards[0].realized_label.text() == "+12.50 USDT"
    assert page.symbol_cards[0].unrealized_label.text() == "--"
    # 持仓页签保留空态，不残留上一次的卡片。
    assert page.position_cards == []
    assert page.positions_empty.isHidden() is False
    page.deleteLater()
    context.close()
    app.processEvents()


def test_trading_page_pnl_merges_live_positions() -> None:
    """有持仓时页面刷新会把实时浮盈合并进盈亏分析。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.trading.trading.trading import TradingPage

    app = _app()
    context = DesktopContext()
    page = TradingPage(context)
    page.apply_data(
        {
            "orders": [],
            "positions": [
                {
                    "symbol": "BTC-USDT",
                    "position_side": "long",
                    "volume": "0.5",
                    "available": "0.5",
                    "entry_price": "64000",
                    "mark_price": "65000",
                    "unrealized_pnl": "10",
                    "leverage": "3",
                },
                {
                    "symbol": "ETH-USDT",
                    "position_side": "long",
                    "volume": "1",
                    "available": "1",
                    "entry_price": "2000",
                    "mark_price": "2005",
                    "unrealized_pnl": "5",
                    "leverage": "3",
                },
            ],
            "events": [],
            "pnl": {
                "days": 30,
                "summary": {
                    "realized_pnl": "12.5",
                    "fees": "0.4",
                    "fill_count": 1,
                    "win_count": 1,
                    "loss_count": 0,
                    "win_rate": 1.0,
                },
                "symbols": [
                    {
                        "symbol": "BTC-USDT",
                        "realized_pnl": "12.5",
                        "fees": "0.4",
                        "fill_count": 1,
                        "win_count": 1,
                        "loss_count": 0,
                        "win_rate": 1.0,
                    }
                ],
                "daily": [
                    {"date": "12-10", "realized_pnl": "12.5", "fees": "0.4", "fill_count": 1}
                ],
            },
        }
    )

    # 浮盈卡片由实时持仓合计，随页面刷新更新。
    assert page.pnl_cards["unrealized"].isHidden() is False
    assert page.pnl_cards["unrealized"].value_label.text() == "+15.00"
    assert page.pnl_cards["unrealized"].hint_label.text() == "当前 2 个持仓"
    # 成交行补充本币种浮盈。
    assert len(page.symbol_cards) == 2
    assert page.symbol_cards[0].symbol_label.text() == "BTC-USDT"
    assert page.symbol_cards[0].unrealized_label.text() == "+10.00"
    # 只有持仓、区间无成交的币种也补一行。
    assert page.symbol_cards[1].symbol_label.text() == "ETH-USDT"
    assert page.symbol_cards[1].realized_label.text() == "--"
    assert page.symbol_cards[1].fills_label.text() == "0"
    assert page.symbol_cards[1].fees_label.text() == "--"
    assert page.symbol_cards[1].win_rate_label.text() == "--"
    assert page.symbol_cards[1].share_value_label.text() == "--"
    assert page.symbol_cards[1].unrealized_label.text() == "+5.00"
    page.deleteLater()
    context.close()
    app.processEvents()


def test_agent_result_text_shows_decision_only() -> None:
    """动态流的 AI 行只展示可读结果，不拼接入参也不输 JSON。"""
    from astra_trade.desktop.utils.event_format import agent_result_text

    decision = (
        '{"action": "open_direct", "symbol": "BTC-USDT", "direction": "long", '
        '"confidence": 0.62, "reason": "趋势向上且动能确认，风控预检通过"}'
    )
    text = agent_result_text({"response": decision, "request": {"symbol": "BTC-USDT"}})
    assert text == "动作=开仓 · 方向=做多 · 置信度 62% · 理由 趋势向上且动能确认，风控预检通过"
    assert "{" not in text and "request" not in text

    # 工具调用输出：不报 JSON，只说调用了什么工具。
    tool = agent_result_text(
        {"response": '{"tool": "get_market_data", "arguments": {"symbol": "BTC-USDT"}}'}
    )
    assert tool == "调用工具 get_market_data（参数：symbol）"

    # 分析类结构化返回：优先取可读文本字段。
    analysis = agent_result_text(
        {
            "response": (
                '{"analysis": "均线多头排列，量能温和放大", "trend": "up", "confidence": 0.7}'
            )
        }
    )
    assert analysis == "均线多头排列，量能温和放大"

    # 只有嵌套结构时给占位，不能把 JSON 丢进动态流。
    nested = agent_result_text({"response": '{"data": {"a": 1}, "items": [1, 2]}'})
    assert "{" not in nested and "}" not in nested

    # 非决策纯文本：截断到 120 字以内并加省略号。
    clipped = agent_result_text({"response": "分析结论" * 40})
    assert len(clipped) == 121
    assert clipped.endswith("…")

    # 调用失败直接展示错误信息；无返回时给占位。
    assert agent_result_text({"status": "error", "error": "请求超时"}) == "请求超时"
    assert agent_result_text({}) == "（无返回）"


def test_trading_page_event_summary_and_params(monkeypatch: object) -> None:
    """交易与风控日志页交易事件详情列为人话摘要；「参数」弹窗含键值与原始 JSON。"""
    from PySide6.QtWidgets import QPushButton

    import astra_trade.desktop.components.common.event_params as event_params_module
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.audit.trade_logs.trade_logs import TradeLogsPage

    app = _app()
    context = DesktopContext()
    page = TradeLogsPage(context)
    shown: list[dict[str, object]] = []

    def _fake_info(parent: object, title: str, message: str, **kwargs: object) -> None:
        shown.append({"title": title, "message": message, "detail": kwargs.get("detail", "")})

    monkeypatch.setattr(  # type: ignore[attr-defined]
        event_params_module.MessageDialog, "info", staticmethod(_fake_info)
    )
    page.apply_data(
        {
            "trade_events": [
                {
                    "created_at_ms": 1765200000000,
                    "event_type": "account_updated",
                    "payload": {
                        "currency": "USDT",
                        "equity": "12902.00",
                        "available": "12902.00",
                    },
                },
                {
                    "created_at_ms": 1765200003000,
                    "event_type": "reconciled",
                    "payload": {"orders": 0, "positions": 0, "unknown_orders": []},
                },
            ],
            "risk_records": [],
        }
    )
    # 新增「交易对」列：事件缺 symbol 时显示占位符。
    assert page.trade_events.item(0, 2).text() == "—"
    # 详情列是人话摘要：含类型中文与关键字段，不出现 JSON 大括号。
    summary = page.trade_events.item(0, 3).text()
    assert "账户更新" in summary
    assert "币种 USDT" in summary
    assert "账户权益 12,902.00" in summary
    assert "{" not in summary and "}" not in summary
    reconcile_summary = page.trade_events.item(1, 3).text()
    assert "对账完成" in reconcile_summary
    assert "订单笔数 0" in reconcile_summary
    assert "持仓笔数 0" in reconcile_summary
    assert "unknown_orders" not in reconcile_summary
    # 参数按钮存在，点击弹出键值与原始 JSON。
    button = page.trade_events.cellWidget(0, 4)
    assert isinstance(button, QPushButton)
    assert button.isEnabled()
    button.click()
    assert shown, "点击参数应弹出参数弹窗"
    assert shown[0]["title"] == "事件参数 · 账户更新"
    message = str(shown[0]["message"])
    assert "币种：USDT" in message
    assert "账户权益：12,902.00" in message
    # 技术详情区保留原始 JSON，供复制排查。
    detail = str(shown[0]["detail"])
    assert '"equity": "12902.00"' in detail

    page.deleteLater()
    context.close()
    app.processEvents()


@pytest.mark.skipif(
    importlib.util.find_spec("pyqtgraph") is None,
    reason="未安装 pyqtgraph（uv sync --extra ui）",
)
def test_market_page_header_and_search() -> None:
    """验证行情头部摘要、周期分段与搜索过滤。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.overview.market.market import MarketPage

    app = _app()
    context = DesktopContext()
    page = MarketPage(context)
    page.apply_data(
        {
            "tickers": {
                "BTC-USDT": {
                    "last_price": "47844.25",
                    "change_percent_24h": "0.43",
                    "volume_24h": "1000",
                }
            },
            "market": {
                "ticker": {
                    "last_price": "47844.25",
                    "change_percent_24h": "0.43",
                    "volume_24h": "1000",
                },
                "klines": [
                    {
                        "open_time_ms": 1765000000000 + index * 3_600_000,
                        "open": "47000",
                        "high": "47900",
                        "low": "46900",
                        "close": "47844.25",
                        "volume": "12",
                    }
                    for index in range(3)
                ],
            },
        }
    )
    assert page.price.text() == "47,844.25"
    assert page.change.property("trend") == "up"
    assert "开" in page.ohlc_label.text()
    assert page.timeframe_control.current == "15m"
    page.search.setText("ETH")
    app.processEvents()
    assert page._rows["BTC-USDT"].isHidden()
    page.search.setText("BTC")
    app.processEvents()
    assert not page._rows["BTC-USDT"].isHidden()
    page.deleteLater()
    context.close()
    app.processEvents()


class _StubMarketClient:
    """记录调用并返回预设数据的假 后台服务 客户端。"""

    def __init__(self, *, ticker_error: str | None = None, kline_error: str | None = None) -> None:
        """创建替身客户端。"""
        self.ticker_error = ticker_error
        self.kline_error = kline_error
        self.ticker_calls: list[tuple[tuple[str, ...], float | None]] = []
        self.kline_calls: list[tuple[str, str, int, float | None]] = []

    def market_tickers(
        self,
        symbols: Sequence[str],
        *,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """返回批量行情快照。"""
        self.ticker_calls.append((tuple(symbols), timeout))
        if self.ticker_error:
            raise RuntimeError(self.ticker_error)
        return {
            "tickers": {
                code: {
                    "last_price": "47844.25",
                    "change_percent_24h": "0.43",
                    "volume_24h": "1000",
                }
                for code in symbols
            }
        }

    def market(
        self,
        symbol: str,
        timeframe: str = "1h",
        limit: int = 200,
        *,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """返回单合约行情与 K 线。"""
        self.kline_calls.append((symbol, timeframe, limit, timeout))
        if self.kline_error:
            raise RuntimeError(self.kline_error)
        return {
            "ticker": {
                "last_price": "47844.25",
                "change_percent_24h": "0.43",
                "volume_24h": "1000",
            },
            "klines": [
                {
                    "open_time_ms": 1765000000000 + index * 3_600_000,
                    "open": "47000",
                    "high": "47900",
                    "low": "46900",
                    "close": "47844.25",
                    "volume": "12",
                }
                for index in range(3)
            ],
        }


@pytest.mark.skipif(
    importlib.util.find_spec("pyqtgraph") is None,
    reason="未安装 pyqtgraph（uv sync --extra ui）",
)
def test_market_page_batches_tickers_and_throttles_klines() -> None:
    """验证行情页一次性批量拉列表行情，并在 K 线未过期时跳过重拉。"""
    from astra_trade.common.utils.symbols import DEFAULT_EXCHANGE_SYMBOLS
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.overview.market.market import MarketPage

    app = _app()
    context = DesktopContext()
    page = MarketPage(context)
    client = _StubMarketClient()

    # 首次加载需要 K 线。
    page._request = page._build_request()
    assert page._request[3] is True
    data = page.fetch_data(client)
    assert data["errors"] == []
    assert len(client.ticker_calls) == 1
    assert client.ticker_calls[0][0] == DEFAULT_EXCHANGE_SYMBOLS
    assert len(client.kline_calls) == 1
    assert client.kline_calls[0][0] == "BTC-USDT"
    page.apply_data(data)
    assert page.price.text() == "47,844.25"

    # K 线刚加载过：定时刷新只拉批量行情。
    page._request = page._build_request()
    assert page._request[3] is False
    data = page.fetch_data(client)
    assert len(client.kline_calls) == 1
    assert len(client.ticker_calls) == 2
    assert data["market"] == {}
    page.apply_data(data)
    assert page.price.text() == "47,844.25"

    # 手动刷新强制重拉 K 线（处于加载中时不会真的发起请求）。
    page._loading = True
    page.force_refresh()
    page._loading = False
    assert page._build_request()[3] is True

    page.deleteLater()
    context.close()
    app.processEvents()


def test_market_page_switch_timeframe() -> None:
    """验证切换周期后请求与状态键跟随更新，图表应用新周期数据。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.overview.market.market import MarketPage

    app = _app()
    context = DesktopContext()
    page = MarketPage(context)
    client = _StubMarketClient()

    # 初始 15m 加载（手工构建请求，绕过 BasePage 异步任务）。
    page._request = page._build_request()
    assert page._request[1] == "15m"
    page.apply_data(page.fetch_data(client))
    assert page._applied_key == ("BTC-USDT", "15m")

    # 切到 1h：需要重拉 K 线，状态键随新周期更新。
    page._change_timeframe("1h")
    assert page._timeframe == "1h"
    assert page._request[1] == "1h"
    assert page._request[2] == 721  # 30 天 / 1h -> 721 根
    assert page._request[3] is True
    data = page.fetch_data(client)
    page.apply_data(data)
    assert page._applied_key == ("BTC-USDT", "1h")
    assert page._kline_key == ("BTC-USDT", "1h")

    # 切回 15m。
    page._change_timeframe("15m")
    app.processEvents()
    page._loading = False
    page._request = page._build_request()
    assert page._request[1] == "15m"
    assert page._request[3] is True

    page.deleteLater()
    context.close()
    app.processEvents()


@pytest.mark.skipif(
    importlib.util.find_spec("pyqtgraph") is None,
    reason="未安装 pyqtgraph（uv sync --extra ui）",
)
def test_market_page_reports_partial_failures() -> None:
    """验证部分请求失败时保留可用数据并展示错误原因。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.overview.market.market import MarketPage

    app = _app()
    context = DesktopContext()
    page = MarketPage(context)
    client = _StubMarketClient(ticker_error="tickers boom")

    page._request = page._build_request()
    data = page.fetch_data(client)
    assert data["tickers"] == {}
    assert any("行情列表获取失败" in item for item in data["errors"])
    page.apply_data(data)
    assert "行情列表获取失败" in page.error_label.text()
    assert page.price.text() == "47,844.25"

    page.deleteLater()
    context.close()
    app.processEvents()


def test_strategy_wizard_prefills_current_symbol() -> None:
    """验证从行情页创建策略时预填当前交易对。"""
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS
    from astra_trade.desktop.views.trading.strategy.strategy_wizard import StrategyWizard

    app = _app()
    wizard = StrategyWizard(LIGHT_TOKENS, initial_symbol="SOL-USDT")
    assert wizard.symbol.currentText() == "SOL-USDT"
    wizard.deleteLater()
    app.processEvents()
