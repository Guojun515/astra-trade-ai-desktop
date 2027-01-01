"""AI Agent 对话工作台页面单元测试。"""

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


def test_ai_agent_renders_real_decisions_and_expandable_tool_calls() -> None:
    """支持展示真实决策流与可展开工具调用详情，并随新决策实时更新。"""
    from PySide6.QtWidgets import QFrame, QPushButton

    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.trading.ai_agent.ai_agent import AiAgentPage

    app = _app()
    context = DesktopContext()
    page = AiAgentPage(context)
    page.automation_view.show()
    page.show()

    page.apply_data(
        {
            "agent_config": {"enabled": True},
            "agent_status": {"enabled": True, "model": "deepseek-chat", "configuration_error": ""},
            "models": [{"model_id": "m1", "label": "DeepSeek Chat", "is_default": True}],
            "decisions": [
                {
                    "decision_id": "dec-1",
                    "execution_id": "agx-1",
                    "symbol": "BTC-USDT",
                    "action": "open_direct",
                    "direction": "long",
                    "strategy_id": "str-1",
                    "confidence": "0.88",
                    "model": "deepseek-chat",
                    "reason": "15m 放量突破前高，建议顺势做多。",
                    "created_at_ms": 1700000000000,
                }
            ],
            "tool_calls": [
                {
                    "call_id": "call-1",
                    "execution_id": "agx-1",
                    "tool_name": "get_klines",
                    "status": "ok",
                    "arguments": {"symbol": "BTC-USDT", "timeframe": "15m"},
                    "error": "",
                    "created_at_ms": 1700000000000,
                }
            ],
        }
    )
    app.processEvents()

    bubbles = [
        w for w in page.message_container.findChildren(QFrame) if w.objectName() == "ChatBubbleAi"
    ]
    assert len(bubbles) == 1

    pills = [b for b in bubbles[0].findChildren(QPushButton) if b.objectName() == "ToolPill"]
    assert len(pills) == 1
    assert "get_klines" in pills[0].text()

    details = [w for w in bubbles[0].findChildren(QFrame) if w.objectName() == "ChatToolDetail"]
    assert len(details) == 1
    assert not details[0].isVisibleTo(page)

    pills[0].click()
    app.processEvents()
    assert details[0].isVisibleTo(page)
    assert "收起" in pills[0].text()

    pills[0].click()
    app.processEvents()
    assert not details[0].isVisibleTo(page)
    assert "展开" in pills[0].text()

    # 追加新决策后，消息流应增量更新为 2 条。
    page.apply_data(
        {
            "agent_config": {"enabled": True},
            "agent_status": {"enabled": True, "model": "deepseek-chat", "configuration_error": ""},
            "models": [{"model_id": "m1", "label": "DeepSeek Chat", "is_default": True}],
            "decisions": [
                {
                    "decision_id": "dec-2",
                    "execution_id": "agx-2",
                    "symbol": "ETH-USDT",
                    "action": "hold",
                    "direction": "",
                    "confidence": "0.62",
                    "model": "deepseek-chat",
                    "reason": "ETH 当前震荡，维持观望。",
                    "created_at_ms": 1700000060000,
                },
                {
                    "decision_id": "dec-1",
                    "execution_id": "agx-1",
                    "symbol": "BTC-USDT",
                    "action": "open_direct",
                    "direction": "long",
                    "strategy_id": "str-1",
                    "confidence": "0.88",
                    "model": "deepseek-chat",
                    "reason": "15m 放量突破前高，建议顺势做多。",
                    "created_at_ms": 1700000000000,
                },
            ],
            "tool_calls": [],
        }
    )
    app.processEvents()

    bubbles_after = [
        w for w in page.message_container.findChildren(QFrame) if w.objectName() == "ChatBubbleAi"
    ]
    assert len(bubbles_after) == 2

    page.deleteLater()
    context.close()
    app.processEvents()


def test_ai_agent_status_banner_and_navigation() -> None:
    """配置异常时应展示提示横幅，页头与横幅跳转按钮应发射正确路由信号。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.trading.ai_agent.ai_agent import AiAgentPage

    app = _app()
    context = DesktopContext()
    page = AiAgentPage(context)
    page.automation_view.show()
    page.show()

    routes: list[str] = []
    page.navigation_requested.connect(routes.append)

    page.apply_data(
        {
            "agent_config": {"enabled": False},
            "agent_status": {
                "enabled": False,
                "model": "",
                "configuration_error": "未配置可用模型，请先在 AI 管理中添加供应商与模型",
            },
            "models": [],
            "decisions": [],
            "tool_calls": [],
        }
    )
    app.processEvents()

    assert page.status_banner.isVisibleTo(page)
    assert "未配置可用模型" in page.status_banner.label.text()

    page.banner_action_btn.click()
    page.config_button.click()
    page.logs_button.click()
    app.processEvents()
    assert routes == ["llm", "agent_config", "ai_logs"]

    page.deleteLater()
    context.close()
    app.processEvents()


def test_ai_agent_empty_state_has_full_height_and_no_overlap() -> None:
    """无研判记录时空态应占满滚动区且说明文字与按钮不重叠。"""
    from astra_trade.desktop.components.common.empty_state import EmptyStateWidget
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.trading.ai_agent.ai_agent import AiAgentPage

    app = _app()
    context = DesktopContext()
    page = AiAgentPage(context)
    page.resize(1200, 800)
    page.automation_view.resize(1100, 720)
    page.automation_view.show()
    page.show()
    app.processEvents()

    empties = page.message_container.findChildren(EmptyStateWidget)
    assert len(empties) == 1
    empty = empties[0]
    assert empty.height() >= 200
    desc_rect = empty.description_label.geometry()
    btn_rect = empty.action_button.geometry()
    assert desc_rect.bottom() <= btn_rect.top()

    page.deleteLater()
    context.close()
    app.processEvents()


def test_agent_config_symbol_selector_and_schedule_toggle() -> None:
    """Agent 配置页已下线调度参数卡；监控交易对在信号配置页按账户管理。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.agent_config.agent_config import AgentConfigPage
    from astra_trade.desktop.views.config.signal_config import SignalConfigPage

    app = _app()
    context = DesktopContext()
    agent_page = AgentConfigPage(context)
    agent_page.resize(1200, 800)
    agent_page.show()

    assert not hasattr(agent_page, "schedule_panel")
    assert not hasattr(agent_page, "enabled_toggle")
    assert not hasattr(agent_page, "trade_mode")
    assert not hasattr(agent_page, "max_tool_calls")
    assert not hasattr(agent_page, "run_button")
    assert not hasattr(agent_page, "interval_seconds")
    assert not hasattr(agent_page, "symbols_input")

    agent_page.deleteLater()

    page = SignalConfigPage(context)
    page.resize(1200, 800)
    page.show()
    page.apply_data(
        {
            "config": {"mode": "live", "scan_profile": "swing", "symbols": ["BTC-USDT"]},
            "exchanges": [
                {
                    "exchange_id": 1,
                    "is_default": True,
                    "symbols": ["BTC-USDT", "ETH-USDT", "SOL-USDT"],
                }
            ],
        }
    )
    app.processEvents()

    combo_items = [page.symbol_combo.itemText(i) for i in range(page.symbol_combo.count())]
    assert combo_items == ["BTC-USDT", "ETH-USDT", "SOL-USDT"]
    assert page.symbols_input.values() == ["BTC-USDT"]
    assert not page._dirty

    page.symbol_combo.setCurrentText("ETH-USDT")
    page.add_symbol_btn.click()
    app.processEvents()
    assert page.symbols_input.values() == ["BTC-USDT", "ETH-USDT"]
    assert page._dirty

    page.add_all_symbols_btn.click()
    app.processEvents()
    assert page.symbols_input.values() == ["BTC-USDT", "ETH-USDT", "SOL-USDT"]

    page.symbols_input._chips["BTC-USDT"].click()
    app.processEvents()
    assert page.symbols_input.values() == ["ETH-USDT", "SOL-USDT"]

    page.deleteLater()
    context.close()
    app.processEvents()


def test_agent_config_prompt_tab_displays_real_prompts(monkeypatch: pytest.MonkeyPatch) -> None:
    """提示词页签仅展示真实生效的内置提示词片段，支持切换与复制。"""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from astra_trade.backend.modules.agent.prompts.registry import PromptRegistry
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.agent_config.agent_config import AgentConfigPage

    sections = {item.key: item for item in PromptRegistry().all_sections()}

    app = _app()
    context = DesktopContext()
    page = AgentConfigPage(context)
    page.resize(1200, 800)
    page.show()
    page.apply_data(
        {
            "prompts": [
                {
                    "key": item.key,
                    "title": item.title or item.key,
                    "description": item.description,
                    "content": item.template,
                    "default_content": item.template,
                    "locked": item.locked,
                    "when": item.when,
                    "customized": False,
                    "version": 1,
                }
                for item in sections.values()
            ]
        }
    )
    page.select_tab("提示词与 Skill")
    app.processEvents()
    assert page.prompt_panel.y() <= 20
    assert page._scroll.verticalScrollBar().value() == 0

    assert list(page._prompt_items) == list(sections.keys())
    assert page.prompt_editor.isReadOnly()
    first_key = next(iter(sections))
    text = page.prompt_editor.toPlainText()
    assert text == sections[first_key].template
    assert "趋势突破策略" not in text
    assert "第三阶段" not in text
    assert "{{" not in text

    QTest.mouseClick(page._prompt_items["report.daily_review"], Qt.MouseButton.LeftButton)
    app.processEvents()
    report_text = sections["report.daily_review"].template
    assert page.prompt_editor.toPlainText() == report_text

    copied: list[str] = []

    class _FakeClipboard:
        def setText(self, value: str) -> None:
            copied.append(value)

    monkeypatch.setattr(QApplication, "clipboard", staticmethod(lambda: _FakeClipboard()))
    page.copy_prompt_btn.click()
    app.processEvents()
    assert copied == [report_text]

    page.deleteLater()
    context.close()
    app.processEvents()


def test_ai_agent_auto_schedule_status_is_read_only_and_navigates_to_config() -> None:
    """AI Agent 页不再保留重复开关，仅展示只读调度状态并支持跳转 Agent 配置。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.trading.ai_agent.ai_agent import AiAgentPage

    app = _app()
    context = DesktopContext()
    page = AiAgentPage(context)
    page.automation_view.show()
    page.show()

    assert not hasattr(page, "auto_toggle")
    assert hasattr(page, "auto_status_button")

    routes: list[str] = []
    page.navigation_requested.connect(routes.append)

    page.apply_data(
        {
            "agent_config": {"enabled": False},
            "agent_status": {"enabled": False, "model": "deepseek-chat", "configuration_error": ""},
            "models": [{"model_id": "m1", "label": "DeepSeek Chat", "is_default": True}],
            "decisions": [],
            "tool_calls": [],
        }
    )
    app.processEvents()

    assert "已关闭" in page.auto_status_button.text()
    assert page.status_banner.isVisibleTo(page)
    assert "立即分析" in page.status_banner.label.text()

    page.auto_status_button.click()
    page.banner_action_btn.click()
    app.processEvents()
    assert routes == ["agent_config", "agent_config"]

    page.apply_data(
        {
            "agent_config": {"enabled": True},
            "agent_status": {"enabled": True, "model": "deepseek-chat", "configuration_error": ""},
            "models": [{"model_id": "m1", "label": "DeepSeek Chat", "is_default": True}],
            "decisions": [],
            "tool_calls": [],
        }
    )
    app.processEvents()

    assert "运行中" in page.auto_status_button.text()
    assert not page.status_banner.isVisibleTo(page)

    page.deleteLater()
    context.close()
    app.processEvents()


def test_ai_agent_sticks_to_bottom_after_refresh() -> None:
    """像聊天框一样，刷新后滚动条应自动贴底展示最新一条研判。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.trading.ai_agent.ai_agent import AiAgentPage

    app = _app()
    context = DesktopContext()
    page = AiAgentPage(context)
    page.resize(1000, 480)
    page.automation_view.resize(900, 400)
    page.automation_view.show()
    page.show()

    page.apply_data(
        {
            "agent_config": {"enabled": True},
            "agent_status": {"enabled": True, "model": "deepseek-chat", "configuration_error": ""},
            "models": [],
            "decisions": [
                {
                    "decision_id": f"dec-{i}",
                    "execution_id": f"agx-{i}",
                    "symbol": "BTC-USDT",
                    "action": "hold",
                    "reason": f"第 {i} 条研判记录。",
                    "created_at_ms": 1_700_000_000_000 + i * 60_000,
                }
                for i in range(10)
            ],
            "tool_calls": [],
            "has_more": False,
        }
    )
    app.processEvents()
    app.processEvents()

    bar = page.message_scroll.verticalScrollBar()
    assert bar is not None
    assert bar.maximum() > 0
    assert bar.value() >= bar.maximum()

    page.deleteLater()
    context.close()
    app.processEvents()


def test_ai_agent_automation_filters_by_symbol_and_action() -> None:
    """自动化研判流支持按币种和动作筛选、空结果引导及一键重置。"""
    from PySide6.QtWidgets import QFrame

    from astra_trade.desktop.components.common.empty_state import EmptyStateWidget
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.trading.ai_agent.ai_agent import AiAgentPage

    app = _app()
    context = DesktopContext()
    page = AiAgentPage(context)
    page.resize(1200, 800)
    page.automation_view.show()
    page.show()

    page.apply_data(
        {
            "agent_config": {"enabled": True, "symbols": ["BTC-USDT", "ETH-USDT"]},
            "agent_status": {"enabled": True, "model": "deepseek-chat", "configuration_error": ""},
            "models": [{"model_id": "m1", "label": "DeepSeek Chat", "is_default": True}],
            "decisions": [
                {
                    "decision_id": "dec-1",
                    "execution_id": "agx-1",
                    "symbol": "BTC-USDT",
                    "action": "open_direct",
                    "direction": "long",
                    "strategy_id": "str-1",
                    "confidence": "0.86",
                    "model": "deepseek-chat",
                    "reason": "BTC 放量突破。",
                    "created_at_ms": 1700000000000,
                },
                {
                    "decision_id": "dec-2",
                    "execution_id": "agx-2",
                    "symbol": "ETH-USDT",
                    "action": "hold",
                    "direction": "",
                    "confidence": "0.55",
                    "model": "deepseek-chat",
                    "reason": "ETH 震荡观望。",
                    "created_at_ms": 1700000060000,
                },
                {
                    "decision_id": "dec-3",
                    "execution_id": "agx-3",
                    "symbol": "BTC-USDT",
                    "action": "hold",
                    "direction": "",
                    "confidence": "0.60",
                    "model": "deepseek-chat",
                    "reason": "BTC 短线回踩确认。",
                    "created_at_ms": 1700000120000,
                },
            ],
            "tool_calls": [],
        }
    )
    app.processEvents()

    def _bubble_count() -> int:
        return sum(
            1
            for w in page.message_container.findChildren(QFrame)
            if w.objectName() == "ChatBubbleAi"
        )

    assert _bubble_count() == 3
    assert page.filter_count_label.text() == "共 3 条"
    assert not page.filter_reset_button.isVisibleTo(page)

    btc_idx = page.symbol_filter.findData("BTC-USDT")
    assert btc_idx > 0
    page.symbol_filter.setCurrentIndex(btc_idx)
    app.processEvents()
    assert _bubble_count() == 2
    assert page.filter_count_label.text() == "已筛选 2 / 3 条"
    assert page.filter_reset_button.isVisibleTo(page)

    trade_idx = page.action_filter.findData("__trade__")
    assert trade_idx > 0
    page.action_filter.setCurrentIndex(trade_idx)
    app.processEvents()
    assert _bubble_count() == 1

    eth_idx = page.symbol_filter.findData("ETH-USDT")
    assert eth_idx > 0
    page.symbol_filter.setCurrentIndex(eth_idx)
    app.processEvents()
    assert _bubble_count() == 0
    empties = page.message_container.findChildren(EmptyStateWidget)
    assert len(empties) == 1
    assert "当前筛选条件下暂无记录" in empties[0].title_label.text()

    page.filter_reset_button.click()
    app.processEvents()
    assert _bubble_count() == 3
    assert page.filter_count_label.text() == "共 3 条"
    assert not page.filter_reset_button.isVisibleTo(page)

    page.deleteLater()
    context.close()
    app.processEvents()


def test_ai_agent_newest_at_bottom_date_dividers_and_load_more(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """决策流按从旧到新排列（最新在最底部）、跨天显示日期分隔线，并支持向上游标加载更早。"""
    from PySide6.QtWidgets import QFrame, QLabel, QPushButton

    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.trading.ai_agent.ai_agent import AiAgentPage

    app = _app()
    context = DesktopContext()
    page = AiAgentPage(context)
    page.resize(1200, 800)
    page.automation_view.show()
    page.show()

    page.apply_data(
        {
            "agent_config": {"enabled": True, "symbols": ["BTC-USDT"]},
            "agent_status": {"enabled": True, "model": "deepseek-chat", "configuration_error": ""},
            "models": [{"model_id": "m1", "label": "DeepSeek Chat", "is_default": True}],
            "decisions": [
                {
                    "id": 20,
                    "decision_id": "dec-new",
                    "execution_id": "agx-new",
                    "symbol": "BTC-USDT",
                    "action": "open_direct",
                    "direction": "long",
                    "strategy_id": "str-1",
                    "confidence": "0.88",
                    "model": "deepseek-chat",
                    "reason": "最新策略执行结论。",
                    "created_at_ms": 1_700_100_000_000,
                },
                {
                    "id": 19,
                    "decision_id": "dec-old",
                    "execution_id": "agx-old",
                    "symbol": "BTC-USDT",
                    "action": "hold",
                    "direction": "",
                    "confidence": "0.60",
                    "model": "deepseek-chat",
                    "reason": "前一天研判结论。",
                    "created_at_ms": 1_700_000_000_000,
                },
            ],
            "tool_calls": [],
            "has_more": True,
        }
    )
    app.processEvents()

    bubbles = [
        w for w in page.message_container.findChildren(QFrame) if w.objectName() == "ChatBubbleAi"
    ]
    assert len(bubbles) == 2
    first_texts = " ".join(lbl.text() for lbl in bubbles[0].findChildren(QLabel))
    second_texts = " ".join(lbl.text() for lbl in bubbles[1].findChildren(QLabel))
    assert "前一天研判结论" in first_texts
    assert "最新策略执行结论" in second_texts

    dividers = [
        w
        for w in page.message_container.findChildren(page.message_container.__class__)
        if w.objectName() == "DateDivider"
    ]
    assert len(dividers) == 2
    assert page.load_more_button is not None
    assert "更早" in page.load_more_button.text()
    assert page.load_more_button.isVisibleTo(page)

    captured_calls: list[dict[str, object]] = []

    class _FakeClient:
        def agent_decisions(self, **kwargs: object) -> list[dict[str, object]]:
            captured_calls.append(dict(kwargs))
            return [
                {
                    "id": 18,
                    "decision_id": "dec-older",
                    "execution_id": "agx-older",
                    "symbol": "BTC-USDT",
                    "action": "hold",
                    "direction": "",
                    "confidence": "0.52",
                    "model": "deepseek-chat",
                    "reason": "更早历史记录。",
                    "created_at_ms": 1_699_900_000_000,
                }
            ]

        def agent_tool_calls(self, **kwargs: object) -> list[dict[str, object]]:
            captured_calls.append(dict(kwargs))
            return [
                {
                    "call_id": "call-older",
                    "execution_id": "agx-older",
                    "tool_name": "get_market_data",
                    "status": "ok",
                    "arguments": {"symbol": "BTC-USDT"},
                    "error": "",
                    "created_at_ms": 1_699_900_000_000,
                }
            ]

    fake_client = _FakeClient()
    monkeypatch.setattr(
        context,
        "fetch_async",
        lambda fetcher, ok, _err: ok(fetcher(fake_client)),  # type: ignore[arg-type]
    )

    page.load_more_button.click()
    app.processEvents()

    assert captured_calls[0]["before_ms"] == 1_700_000_000_000
    assert captured_calls[0]["before_id"] == 19
    assert captured_calls[1]["execution_ids"] == ["agx-older"]

    bubbles_after = [
        w for w in page.message_container.findChildren(QFrame) if w.objectName() == "ChatBubbleAi"
    ]
    assert len(bubbles_after) == 3
    oldest_texts = " ".join(lbl.text() for lbl in bubbles_after[0].findChildren(QLabel))
    newest_texts = " ".join(lbl.text() for lbl in bubbles_after[2].findChildren(QLabel))
    assert "更早历史记录" in oldest_texts
    assert "最新策略执行结论" in newest_texts
    pills = [b for b in bubbles_after[0].findChildren(QPushButton) if b.objectName() == "ToolPill"]
    assert len(pills) == 1
    assert "get_market_data" in pills[0].text()
    assert page.load_more_button is None

    page.deleteLater()
    context.close()
    app.processEvents()


def test_ai_agent_non_disruptive_new_results_banner_when_reading_history() -> None:
    """用户翻看历史页时，新结果到达应弹出顶部提示条而不打断当前列表。"""
    from PySide6.QtWidgets import QFrame

    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.trading.ai_agent.ai_agent import AiAgentPage

    app = _app()
    context = DesktopContext()
    page = AiAgentPage(context)
    page.resize(1200, 800)
    page.automation_view.show()
    page.show()

    page.apply_data(
        {
            "agent_config": {"enabled": True},
            "agent_status": {"enabled": True, "model": "deepseek-chat", "configuration_error": ""},
            "models": [{"model_id": "m1", "label": "DeepSeek Chat", "is_default": True}],
            "decisions": [
                {
                    "id": 10,
                    "decision_id": "dec-10",
                    "execution_id": "agx-10",
                    "symbol": "BTC-USDT",
                    "action": "hold",
                    "reason": "旧记录",
                    "created_at_ms": 1_700_000_000_000,
                }
            ],
            "tool_calls": [],
            "has_more": False,
        }
    )
    app.processEvents()

    # 模拟用户已加载多页历史。
    page._loaded_pages = 2
    page.apply_data(
        {
            "agent_config": {"enabled": True},
            "agent_status": {"enabled": True, "model": "deepseek-chat", "configuration_error": ""},
            "models": [{"model_id": "m1", "label": "DeepSeek Chat", "is_default": True}],
            "decisions": [
                {
                    "id": 11,
                    "decision_id": "dec-11",
                    "execution_id": "agx-11",
                    "symbol": "BTC-USDT",
                    "action": "open_direct",
                    "reason": "刚生成的新结果",
                    "created_at_ms": 1_700_000_300_000,
                },
                {
                    "id": 10,
                    "decision_id": "dec-10",
                    "execution_id": "agx-10",
                    "symbol": "BTC-USDT",
                    "action": "hold",
                    "reason": "旧记录",
                    "created_at_ms": 1_700_000_000_000,
                },
            ],
            "tool_calls": [],
            "has_more": False,
        }
    )
    app.processEvents()

    assert page.new_results_button.isVisibleTo(page)
    assert "新增 1 条" in page.new_results_button.text()
    bubbles_before = [
        w for w in page.message_container.findChildren(QFrame) if w.objectName() == "ChatBubbleAi"
    ]
    assert len(bubbles_before) == 1

    page.new_results_button.click()
    app.processEvents()

    assert not page.new_results_button.isVisibleTo(page)
    bubbles_after = [
        w for w in page.message_container.findChildren(QFrame) if w.objectName() == "ChatBubbleAi"
    ]
    assert len(bubbles_after) == 2

    page.deleteLater()
    context.close()
    app.processEvents()


def test_ai_agent_sidebar_search_and_collapsible_section_styles() -> None:
    """左侧栏支持搜索与分组折叠，且 MiniChip / StatusBadge 圆角符合柔和胶囊规范。"""
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.styles.styles import build_stylesheet
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS
    from astra_trade.desktop.views.trading.ai_agent.ai_agent import AiAgentPage

    stylesheet = build_stylesheet(LIGHT_TOKENS)
    assert "QLabel#MiniChip" in stylesheet
    assert "border-radius: 8px;" in stylesheet
    assert "min-height: 14px;" in stylesheet
    assert "min-height: 16px;" in stylesheet

    app = _app()
    context = DesktopContext()
    page = AiAgentPage(context)
    page.resize(1200, 800)
    page.show()
    app.processEvents()

    # 旧「自动研判分析流」占位项已下线隐藏；定时任务分组默认折叠，点击按钮切换展开/折叠。
    assert not page.stream_item.isVisibleTo(page)
    assert not page.auto_scroll.isVisibleTo(page)
    page.auto_section_toggle.click()
    app.processEvents()
    assert page.auto_scroll.isVisibleTo(page)
    page.auto_section_toggle.click()
    app.processEvents()
    assert not page.auto_scroll.isVisibleTo(page)

    page.deleteLater()
    context.close()
    app.processEvents()


def test_ai_logs_page_focuses_on_calls_tools_and_tokens() -> None:
    """模型日志与审计页去除重复决策记录后，仅保留模型调用、工具调用与 Token 用量。"""
    from datetime import UTC, datetime

    from PySide6.QtWidgets import QLabel

    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.audit.ai_logs.ai_logs import AiLogsPage

    now_utc = datetime.now(UTC)
    current_month = now_utc.strftime("%Y-%m")
    current_date = f"{current_month}-12"

    app = _app()
    context = DesktopContext()
    page = AiLogsPage(context)
    page.show()

    assert not hasattr(page, "decisions_table")
    assert page.stack.count() == 3
    assert page.stack.currentIndex() == 0

    page.apply_data(
        {
            "calls": [
                {
                    "call_id": "aml-1",
                    "model_id": "m1",
                    "model": "deepseek-chat",
                    "task": "market_analysis",
                    "status": "ok",
                    "prompt_tokens": 120,
                    "completion_tokens": 35,
                    "latency_ms": 420,
                    "account_label": "HTX-T001",
                    "request": {"messages": []},
                    "response": '{"action": "hold"}',
                    "created_at_ms": 1_700_000_000_000,
                }
            ],
            "tools": [
                {
                    "call_id": "call-1",
                    "tool_name": "get_klines",
                    "status": "ok",
                    "arguments": {"symbol": "BTC-USDT"},
                    "error": "",
                    "created_at_ms": 1_700_000_000_000,
                }
            ],
            "models": [{"model_id": "m1", "label": "DeepSeek Chat"}],
            "token_stats": {
                # 累计含历史周期（155 + 15 + 15），用于区分「全量累计」与「窗口内合计」。
                "total": {
                    "total_tokens": 185,
                    "prompt_tokens": 140,
                    "completion_tokens": 45,
                    "calls": 3,
                },
                "models": [
                    {
                        "model_id": "m1",
                        "model": "deepseek-chat",
                        "label": "DeepSeek Chat",
                        "prompt_tokens": 120,
                        "completion_tokens": 35,
                        "total_tokens": 155,
                        "calls": 1,
                    }
                ],
                "daily": [
                    {
                        "date": current_date,
                        "prompt_tokens": 120,
                        "completion_tokens": 35,
                        "total_tokens": 155,
                        "calls": 1,
                        "models": [
                            {
                                "model_id": "m1",
                                "model": "deepseek-chat",
                                "label": "DeepSeek Chat",
                                "prompt_tokens": 120,
                                "completion_tokens": 35,
                                "total_tokens": 155,
                                "calls": 1,
                            }
                        ],
                    },
                    {
                        "date": "2025-01-15",
                        "prompt_tokens": 10,
                        "completion_tokens": 5,
                        "total_tokens": 15,
                        "calls": 1,
                        "models": [
                            {
                                "model_id": "m1",
                                "model": "deepseek-chat",
                                "label": "DeepSeek Chat",
                                "prompt_tokens": 10,
                                "completion_tokens": 5,
                                "total_tokens": 15,
                                "calls": 1,
                            }
                        ],
                    },
                ],
                "monthly": [
                    {
                        "month": current_month,
                        "prompt_tokens": 120,
                        "completion_tokens": 35,
                        "total_tokens": 155,
                        "calls": 1,
                        "models": [
                            {
                                "model_id": "m1",
                                "model": "deepseek-chat",
                                "label": "DeepSeek Chat",
                                "prompt_tokens": 120,
                                "completion_tokens": 35,
                                "total_tokens": 155,
                                "calls": 1,
                            }
                        ],
                    },
                    {
                        "month": "2025-06",
                        "prompt_tokens": 10,
                        "completion_tokens": 5,
                        "total_tokens": 15,
                        "calls": 1,
                        "models": [
                            {
                                "model_id": "m1",
                                "model": "deepseek-chat",
                                "label": "DeepSeek Chat",
                                "prompt_tokens": 10,
                                "completion_tokens": 5,
                                "total_tokens": 15,
                                "calls": 1,
                            }
                        ],
                    },
                ],
            },
        }
    )
    app.processEvents()

    assert page.calls_table.rowCount() == 1
    assert page.tools_table.rowCount() == 1
    # Token 用量页签改为「大框套小框」：总计大卡片内嵌模型小卡片行。
    assert not hasattr(page, "token_table")
    assert page.token_mode.current == "总计 / 模型"
    assert "185 Tokens" in page.token_summary_label.text()
    assert "总计" in page._token_model_cards
    model_cards = [k for k in page._token_model_cards if k != "总计"]
    assert model_cards == ["m1"]
    # 「总计 / 模型」模式：顶部汇总为全量累计，标题为「总计」。
    assert "累计" in page.token_summary_label.text()
    summary_titles = [
        child.text()
        for child in page._token_model_cards["总计"].findChildren(QLabel)
        if child.objectName() == "StructuredTitle"
    ]
    assert "总计" in summary_titles
    assert "按天合计" not in summary_titles
    assert "按月合计" not in summary_titles

    # 切到「每天」：日期大卡片内嵌每模型小卡片行；总计行已移除，合计改到右上角汇总行。
    # 默认只展示当月（UTC），历史日期（2025-01-15）不渲染。
    page.token_mode.set_current("每天", emit=True)
    app.processEvents()
    assert "总计" not in page._token_model_cards
    assert "m1" in page._token_model_cards
    rendered = page._token_rows_layout
    texts = []
    for i in range(rendered.count()):
        widget = rendered.itemAt(i).widget()
        if widget is not None:
            texts.extend(
                child.text()
                for child in widget.findChildren(QLabel)
                if child.objectName() == "StructuredTitle"
            )
    assert current_date in texts
    assert "2025-01-15" not in texts
    # 汇总行与窗口同口径：本月累计 155，不含历史周期（全量 185）。
    summary = page.token_summary_label.text()
    assert "本月累计" in summary
    assert "155 Tokens" in summary
    assert "185" not in summary

    # 切到「每月」：默认只展示今年（UTC），历史月份（2025-06）不渲染。
    page.token_mode.set_current("每月", emit=True)
    app.processEvents()
    assert "总计" not in page._token_model_cards
    texts = []
    for i in range(rendered.count()):
        widget = rendered.itemAt(i).widget()
        if widget is not None:
            texts.extend(
                child.text()
                for child in widget.findChildren(QLabel)
                if child.objectName() == "StructuredTitle"
            )
    assert current_month in texts
    assert "2025-06" not in texts
    # 每月模式同样取今年累计：本年的 155，不含 2025-06 的 15。
    summary = page.token_summary_label.text()
    assert "本年累计" in summary
    assert "155 Tokens" in summary
    assert "185" not in summary

    page.deleteLater()
    context.close()
    app.processEvents()


def test_ai_agent_visual_hierarchy_and_card_redesign() -> None:
    """AI Agent 头部压缩、单圆点调度按钮与决策卡片视觉层级均正常生效。"""
    from PySide6.QtWidgets import QFrame, QLabel, QPushButton

    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.trading.ai_agent.ai_agent import AiAgentPage

    app = _app()
    context = DesktopContext()
    page = AiAgentPage(context)
    page.resize(1200, 800)
    page.show()

    routes: list[str] = []
    page.navigation_requested.connect(routes.append)

    page.apply_data(
        {
            "agent_config": {"enabled": True, "symbols": ["BTC-USDT", "ETH-USDT"]},
            "agent_status": {
                "enabled": True,
                "model": "wb-cn/deepseek-v4.1-flash",
                "configuration_error": "",
            },
            "models": [
                {"model_id": "m1", "label": "wb-cn/deepseek-v4.1-flash", "is_default": True}
            ],
            "decisions": [
                {
                    "id": 2,
                    "decision_id": "dec-2",
                    "execution_id": "agx-2",
                    "account_label": "htx-1 · htx-1-futures",
                    "symbol": "BTC-USDT",
                    "action": "open_direct",
                    "direction": "long",
                    "strategy_id": "str-1",
                    "confidence": "0.85",
                    "latency_ms": 640,
                    "total_tokens": 512,
                    "model": "wb-cn/deepseek-v4.1-flash",
                    "reason": "BTC 放量突破前高，短线趋势转强。\n建议轻仓顺势开多并控制回撤。",
                    "created_at_ms": 1_700_000_120_000,
                },
                {
                    "id": 1,
                    "decision_id": "dec-1",
                    "execution_id": "agx-1",
                    "account_label": "htx-1 · htx-1-futures",
                    "symbol": "",
                    "action": "hold",
                    "direction": "",
                    "confidence": "0.52",
                    "model": "wb-cn/deepseek-v4.1-flash",
                    "reason": "当前市场震荡，保持观望。",
                    "created_at_ms": 1_700_000_000_000,
                },
            ],
            "tool_calls": [],
            "has_more": False,
        }
    )
    app.processEvents()

    assert page.history_panel.width() <= 256
    assert page.stream_item.badge.geometry().right() <= page.stream_item.width()
    for chip in page.stream_item.findChildren(QLabel):
        if chip.objectName() == "MiniChip":
            assert chip.geometry().right() <= page.stream_item.width()
    assert page.symbol_filter.height() == 28
    assert page.action_filter.height() == 28
    assert page.time_filter.height() == 28
    assert page.auto_status_button.height() == page.run_button.height()
    assert "●" not in page.auto_status_button.text()
    assert not page.auto_status_button.icon().isNull()

    bubbles = [
        w for w in page.message_container.findChildren(QFrame) if w.objectName() == "ChatBubbleAi"
    ]
    assert len(bubbles) == 2

    older_labels = bubbles[0].findChildren(QLabel)
    assert any(lbl.objectName() == "StatusBadge" and lbl.text() == "观望" for lbl in older_labels)

    newest_labels = bubbles[1].findChildren(QLabel)
    newest_texts = " ".join(lbl.text() for lbl in newest_labels)
    assert "htx-1-futures" not in newest_texts
    assert any(lbl.objectName() == "StatusBadge" and lbl.text() == "开多" for lbl in newest_labels)
    assert any(
        lbl.objectName() == "SymbolPill" and lbl.text() == "BTC-USDT" for lbl in newest_labels
    )
    assert any(
        lbl.objectName() == "MetaPillMono" and lbl.text() == "wb-cn/deepseek-v4.1-flash"
        for lbl in newest_labels
    )
    assert "置信度 85.0%" in newest_texts
    assert "640 ms" in newest_texts
    assert "512 Tokens" in newest_texts

    strategy_buttons = [
        btn for btn in bubbles[1].findChildren(QPushButton) if "查看策略" in btn.text()
    ]
    assert len(strategy_buttons) == 1
    assert not any("去创建策略" in btn.text() for btn in bubbles[1].findChildren(QPushButton))

    footer_links = [
        btn for btn in bubbles[1].findChildren(QPushButton) if "查看完整调用日志" in btn.text()
    ]
    assert len(footer_links) == 1
    footer_links[0].click()
    app.processEvents()
    assert routes == ["ai_logs"]

    page.deleteLater()
    context.close()
    app.processEvents()


def test_top_status_bar_env_badge_compact_proportions() -> None:
    """顶栏 EnvBadge（模拟盘/实盘）高度、字号与圆角应与顶栏状态胶囊协调。"""
    from astra_trade.desktop.components.layout.top_status_bar import TopStatusBar
    from astra_trade.desktop.styles.styles import build_stylesheet
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS

    app = _app()
    stylesheet = build_stylesheet(LIGHT_TOKENS)
    assert "QLabel#EnvBadge" in stylesheet
    assert "border-radius: 6px;" in stylesheet
    assert "min-height: 24px;" in stylesheet
    assert "font-size: 12px;" in stylesheet

    bar = TopStatusBar(LIGHT_TOKENS)
    bar.show()
    bar.set_environment(True)
    app.processEvents()
    assert bar.env_badge.text() == "模拟盘"
    assert 24 <= bar.env_badge.height() <= 26

    bar.deleteLater()
    app.processEvents()
