"""M5（T14 + T15）后台服务 扩展接口与桌面 UI 单元测试。"""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_backend_api import FakeManager

from astra_trade.backend.app import create_app
from astra_trade.backend.infra.db.engine import dispose_engine, get_engine
from astra_trade.backend.infra.db.model_registry import Base
from astra_trade.common.config.settings import get_settings

TOKEN = "test-token"
HEADERS = {"X-Astra-Token": TOKEN}


class _MockWorkerRuntime:
    """提供行情查询所需最小成员的交易运行时替身。"""

    kline_session_mode = "rolling_24h"


class _MockAgentRuntime:
    """提供工具目录与重载方法的 Agent 运行时替身。"""

    async def reload(self) -> None:
        return None

    def tool_descriptors(self) -> list[dict[str, Any]]:
        """返回固定工具目录。"""
        return [
            {
                "name": "get_market_snapshot",
                "description": "获取行情快照",
                "requires_auth": False,
            }
        ]


@pytest.fixture()
def backend_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """构建带独立临时 SQLite 的 后台服务 TestClient。"""
    monkeypatch.setenv("ASTRA_MASTER_KEY", "test-master-key-m5-32bytes-padding!!")
    monkeypatch.setenv("ASTRA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ASTRA_DATABASE_FILENAME", "m5_sup.db")
    get_settings.cache_clear()
    asyncio.run(dispose_engine())

    async def _init_tables() -> None:
        engine = get_engine()
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(_init_tables())
    app = create_app(
        FakeManager(),
        TOKEN,
        worker_runtime=_MockWorkerRuntime(),
        agent_runtime=_MockAgentRuntime(),
    )
    with TestClient(app) as client:
        yield client
    asyncio.run(dispose_engine())
    get_settings.cache_clear()


def test_backend_prompts_crud_and_preview(backend_client: TestClient) -> None:
    """提示词接口支持列表、锁定段拦截、覆盖保存、预览与重置。"""
    resp = backend_client.get("/api/agent/prompts", headers=HEADERS)
    assert resp.status_code == 200
    items = resp.json()
    keys = {item["key"]: item for item in items}
    assert "chat.safety" in keys
    assert keys["chat.safety"]["locked"] is True
    assert "report.daily_review" in keys

    # 锁定段不可覆盖
    locked_resp = backend_client.put(
        "/api/agent/prompts/chat.safety",
        headers=HEADERS,
        json={"content": "hacked", "mode": "replace"},
    )
    assert locked_resp.status_code == 400

    # 可编辑段保存 + 预览 + 重置
    save_resp = backend_client.put(
        "/api/agent/prompts/report.daily_review",
        headers=HEADERS,
        json={"content": "你是谨慎的量化复盘分析师。${fact_snapshot}", "mode": "replace"},
    )
    assert save_resp.status_code == 200
    assert "你是谨慎的量化复盘分析师。" in save_resp.json()["rendered_content"]

    preview_resp = backend_client.post(
        "/api/agent/prompts/preview",
        headers=HEADERS,
        json={"target": "report.generator", "reason": "scheduled", "trade_mode": "AUTO"},
    )
    assert preview_resp.status_code == 200
    assert "你是谨慎的量化复盘分析师。" in preview_resp.json()["content"]

    reset_resp = backend_client.delete("/api/agent/prompts/report.daily_review", headers=HEADERS)
    assert reset_resp.status_code == 200
    assert reset_resp.json()["reset"] is True


def test_backend_tools_and_intel_degradation(backend_client: TestClient) -> None:
    """工具目录由 agent 模块统一提供；Intel 离线时快照优雅降级且数据源密钥脱敏。"""
    tools_resp = backend_client.get("/api/agent/tools", headers=HEADERS)
    assert tools_resp.status_code == 200
    tools_data = tools_resp.json()
    assert tools_data["services"]["agent"] == "online"
    assert any(t["name"] == "get_market_snapshot" for t in tools_data["tools"])

    snap_resp = backend_client.get("/api/intel/snapshot?symbols=BTC-USDT", headers=HEADERS)
    assert snap_resp.status_code == 200
    assert snap_resp.json()["available"] is False

    sources_resp = backend_client.get("/api/intel/sources", headers=HEADERS)
    assert sources_resp.status_code == 200
    assert len(sources_resp.json()) >= 4

    save_src = backend_client.put(
        "/api/intel/sources/tavily",
        headers=HEADERS,
        json={
            "provider": "tavily",
            "kind": "search",
            "enabled": True,
            "interval_seconds": 1800,
            "api_key": "tvly-secret-12345678",
            "monthly_budget": 1000,
            "retention_raw_days": 3,
            "retention_summary_days": 30,
        },
    )
    assert save_src.status_code == 200
    saved = save_src.json()
    assert "tvly-secret-12345678" not in str(saved)
    assert saved["api_key_hint"] != ""


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None,
    reason="未安装 PySide6（uv sync --extra ui）",
)
def test_agent_config_four_tabs_and_sentiment_tab() -> None:
    """AgentConfigPage 仅保留 4 个纯 AI 页签；舆情数据源独立为 SentimentConfigPage。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.components.layout.sidebar import Sidebar
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.agent_config.agent_config import AgentConfigPage
    from astra_trade.desktop.views.config.sentiment_config import SentimentConfigPage

    app = QApplication.instance() or QApplication([])
    context = DesktopContext()
    agent_page = AgentConfigPage(context)
    agent_page.show()
    app.processEvents()
    assert agent_page.stack.count() == 4
    agent_page.select_tab("工具与 MCP")
    app.processEvents()
    assert agent_page.stack.currentIndex() == 3
    agent_page.close()

    config_group = dict(Sidebar.GROUPS)["配置"]
    assert "sentiment_config" in config_group
    assert (
        config_group.index("agent_config")
        < config_group.index("sentiment_config")
        < config_group.index("signal_config")
    )

    page = SentimentConfigPage(context)
    assert page.account_scoped is False
    page.show()
    app.processEvents()
    page.apply_data(
        [
            {
                "source_id": "rss",
                "provider": "rss",
                "kind": "news",
                "enabled": True,
                "interval_seconds": 120,
                "monthly_budget": 0,
                "retention_raw_days": 3,
                "retention_summary_days": 30,
                "options": {"feeds": ["https://example.com/rss"]},
            }
        ]
    )
    assert len(page.sentiment_tab._source_items) == 1
    assert page.sentiment_tab.interval_spin.value() == 120
    page.close()


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None,
    reason="未安装 PySide6（uv sync --extra ui）",
)
def test_market_page_sentiment_badges_and_panel_linkage() -> None:
    """MarketPage 页头情绪胶囊随快照更新，且切换交易对联动底部舆情板块。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.overview.market.market import MarketPage

    app = QApplication.instance() or QApplication([])
    context = DesktopContext()
    page = MarketPage(context)
    page.show()
    app.processEvents()

    page._update_sentiment_badges(
        {
            "symbol": "ETH-USDT",
            "label": "bullish",
            "composite_score": 0.42,
            "fng": 68,
            "funding_rate": 0.00015,
            "elite_account_ls": 1.45,
        }
    )
    assert "0.0150%" in page.funding_badge.text()
    assert "1.45" in page.ls_badge.text()
    assert "bullish" in page.sentiment_badge.text()
    assert "FnG 68" in page.sentiment_badge.text()

    page._select_symbol("ETH-USDT")
    assert page.sentiment_panel._symbol == "ETH-USDT"
    page.sentiment_panel._switch_tab("衍生品情绪")
    assert page.sentiment_panel.stack.currentIndex() == 1
    page.sentiment_panel._switch_tab("实时动态流")
    assert page.sentiment_panel.stack.currentIndex() == 2
    page.close()


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None,
    reason="未安装 PySide6（uv sync --extra ui）",
)
def test_agent_config_fetch_apply_and_prompt_titles() -> None:
    """AgentConfigPage.fetch_data/apply_data 正确回填监控交易对与任务绑定，且提示词标题支持换行不截断。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.agent_config.agent_config import AgentConfigPage

    class _FakeClient:
        def agent_config(self) -> dict[str, Any]:
            return {
                "enabled": True,
                "interval_seconds": 180,
                "trade_mode": "auto",
                "max_tool_calls": 6,
                "symbols": ["BTC-USDT", "ETH-USDT"],
            }

        def ai_tasks(self) -> list[dict[str, Any]]:
            return [{"task": "decision", "label": "核心交易决策", "model_id": ""}]

        def ai_models(self) -> list[dict[str, Any]]:
            return [{"model_id": "m1", "label": "GPT-4o"}]

        def exchanges(self) -> list[dict[str, Any]]:
            return [
                {
                    "exchange_id": 1,
                    "is_default": True,
                    "symbols": ["BTC-USDT", "ETH-USDT", "SOL-USDT"],
                }
            ]

        def intel_sources(self) -> list[dict[str, Any]]:
            raise RuntimeError("intel offline")

        def agent_prompts(self) -> list[dict[str, Any]]:
            return []

    QApplication.instance() or QApplication([])
    page = AgentConfigPage(DesktopContext())
    data = page.fetch_data(_FakeClient())  # type: ignore[arg-type]
    page.apply_data(data)

    assert page.symbols_input.values() == ["BTC-USDT", "ETH-USDT"]
    assert page.symbol_combo.count() == 3
    assert "decision" in page._task_combos
    for item in page._prompt_items.values():
        assert item.title_label.wordWrap() is True
    page.close()


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None,
    reason="未安装 PySide6（uv sync --extra ui）",
)
def test_agent_config_task_binding_only_lists_enabled_models() -> None:
    """任务模型绑定下拉框只列出已启用且供应商已启用的模型。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.agent_config.agent_config import AgentConfigPage

    QApplication.instance() or QApplication([])
    page = AgentConfigPage(DesktopContext())
    page._tasks = [
        {"task": "sentiment_analysis", "label": "舆情打标与总结", "model_id": "m_disabled"}
    ]
    page._models = [
        {"model_id": "m_enabled", "label": "启用模型", "enabled": True, "provider_enabled": True},
        {"model_id": "m_disabled", "label": "停用模型", "enabled": False, "provider_enabled": True},
        {
            "model_id": "m_prov_off",
            "label": "供应商停用模型",
            "enabled": True,
            "provider_enabled": False,
        },
    ]

    page._render_tasks()

    combo = page._task_combos["sentiment_analysis"]
    options = [combo.itemData(i) for i in range(combo.count())]
    assert options == ["", "m_enabled"]
    assert combo.currentIndex() == 0
    page.close()


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None,
    reason="未安装 PySide6（uv sync --extra ui）",
)
def test_agent_config_trade_mode_applies_uppercase_and_lowercase() -> None:
    """AgentConfigPage 正确回填后端大写 trade_mode（DIRECT/GRID/AUTO）并保持选中项一致。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.agent_config.agent_config import AgentConfigPage

    QApplication.instance() or QApplication([])
    page = AgentConfigPage(DesktopContext())
    for raw_mode, expected in (
        ("DIRECT", "DIRECT"),
        ("GRID", "GRID"),
        ("direct", "DIRECT"),
        ("AUTO", "AUTO"),
    ):
        page.apply_data(
            {
                "agent_config": {
                    "enabled": True,
                    "interval_seconds": 180,
                    "trade_mode": raw_mode,
                    "max_tool_calls": 20,
                    "symbols": ["BTC-USDT"],
                },
                "tasks": [],
                "models": [],
                "exchanges": [{"exchange_id": 1, "is_default": True, "symbols": ["BTC-USDT"]}],
                "intel_sources": [],
                "prompts": [],
            }
        )
        assert page.trade_mode.currentData() == expected
    page.close()


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None,
    reason="未安装 PySide6（uv sync --extra ui）",
)
def test_risk_page_constructs_and_applies_trailing_and_atr_tp() -> None:
    """RiskPage 可正常实例化并回填保本移动止损与 AGENT 上限止盈字段。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.risk.risk import RiskPage

    QApplication.instance() or QApplication([])
    page = RiskPage(DesktopContext())
    page._apply_config(
        {
            "max_leverage": 10,
            "max_position_amount": "1000",
            "max_total_position_amount": "5000",
            "trailing_stop_enabled": True,
            "breakeven_trigger_atr": "1.2",
            "breakeven_fee_buffer": "0.0015",
            "trailing_stop_atr": "0.8",
            "take_profit_atr_multiplier": "4.5",
        }
    )
    assert page.trailing_stop_enabled.isChecked() is True
    assert page.breakeven_trigger_atr.value() == pytest.approx(1.2)
    assert page.breakeven_fee_buffer_pct.value() == pytest.approx(0.15)
    assert page.trailing_stop_atr.value() == pytest.approx(0.8)
    assert page.take_profit_atr_multiplier.value() == pytest.approx(4.5)
    page.close()
