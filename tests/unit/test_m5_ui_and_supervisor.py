"""M5（T14 + T15）Supervisor 扩展接口与桌面 UI 单元测试。"""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from test_supervisor_api import FakeManager

from astra_trade.apps.supervisor.api import create_app
from astra_trade.libs.common.config import get_settings
from astra_trade.libs.storage.db import dispose_engine, get_engine
from astra_trade.libs.storage.models import Base

TOKEN = "test-token"
HEADERS = {"X-Astra-Token": TOKEN}


class _MockWorkerClient:
    async def request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> Any:
        if path == "/api/tools":
            return {
                "tools": [
                    {
                        "name": "get_market_snapshot",
                        "description": "获取行情快照",
                        "requires_auth": False,
                    }
                ]
            }
        if path == "/api/market/derivatives":
            return {"summary": {"funding_rate": 0.00012}, "series": [{"value": 0.00012}]}
        return {"ok": True}


class _OfflineIntelClient:
    async def request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> Any:
        raise httpx.ConnectError("intel offline")


@pytest.fixture()
def supervisor_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """构建带独立临时 SQLite 的 Supervisor TestClient。"""
    db_path = tmp_path / "m5_sup.db"
    monkeypatch.setenv("ASTRA_MASTER_KEY", "test-master-key-m5-32bytes-padding!!")
    monkeypatch.setenv("ASTRA_DATABASE_PATH", str(db_path))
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
        worker_client=_MockWorkerClient(),
        intel_client=_OfflineIntelClient(),
    )
    with TestClient(app) as client:
        yield client
    asyncio.run(dispose_engine())
    get_settings.cache_clear()


def test_supervisor_prompts_crud_and_preview(supervisor_client: TestClient) -> None:
    """提示词接口支持列表、锁定段拦截、覆盖保存、预览与重置。"""
    resp = supervisor_client.get("/api/agent/prompts", headers=HEADERS)
    assert resp.status_code == 200
    items = resp.json()
    keys = {item["key"]: item for item in items}
    assert "decision.safety" in keys
    assert keys["decision.safety"]["locked"] is True
    assert "decision.role" in keys

    # 锁定段不可覆盖
    locked_resp = supervisor_client.put(
        "/api/agent/prompts/decision.safety",
        headers=HEADERS,
        json={"content": "hacked", "mode": "replace"},
    )
    assert locked_resp.status_code == 400

    # 可编辑段保存 + 预览 + 重置
    save_resp = supervisor_client.put(
        "/api/agent/prompts/decision.role",
        headers=HEADERS,
        json={"content": "你是谨慎的量化交易员。", "mode": "replace"},
    )
    assert save_resp.status_code == 200
    assert "你是谨慎的量化交易员。" in save_resp.json()["rendered_content"]

    preview_resp = supervisor_client.post(
        "/api/agent/prompts/preview",
        headers=HEADERS,
        json={"target": "agent.decision", "reason": "scheduled", "trade_mode": "AUTO"},
    )
    assert preview_resp.status_code == 200
    assert "你是谨慎的量化交易员。" in preview_resp.json()["content"]

    reset_resp = supervisor_client.delete("/api/agent/prompts/decision.role", headers=HEADERS)
    assert reset_resp.status_code == 200
    assert reset_resp.json()["reset"] is True


def test_supervisor_tools_and_intel_degradation(supervisor_client: TestClient) -> None:
    """工具目录聚合 worker/intel 状态；Intel 离线时快照优雅降级且数据源密钥脱敏。"""
    tools_resp = supervisor_client.get("/api/agent/tools", headers=HEADERS)
    assert tools_resp.status_code == 200
    tools_data = tools_resp.json()
    assert tools_data["services"]["worker"] == "online"
    assert tools_data["services"]["intel"] == "offline"
    assert any(t["name"] == "get_market_snapshot" for t in tools_data["tools"])

    snap_resp = supervisor_client.get("/api/intel/snapshot?symbols=BTC-USDT", headers=HEADERS)
    assert snap_resp.status_code == 200
    assert snap_resp.json()["available"] is False

    sources_resp = supervisor_client.get("/api/intel/sources", headers=HEADERS)
    assert sources_resp.status_code == 200
    assert len(sources_resp.json()) >= 4

    save_src = supervisor_client.put(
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
    """AgentConfigPage 拥有 4 个页签，第 4 页签挂载免费舆情数据源配置。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.apps.desktop.viewmodels.context import DesktopContext
    from astra_trade.apps.desktop.views.agent_config import AgentConfigPage

    app = QApplication.instance() or QApplication([])
    context = DesktopContext()
    page = AgentConfigPage(context)
    page.show()
    app.processEvents()

    assert page.stack.count() == 4
    page.select_tab("舆情与数据源")
    app.processEvents()
    assert page.stack.currentIndex() == 3

    page.sentiment_tab._apply_sources(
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

    from astra_trade.apps.desktop.viewmodels.context import DesktopContext
    from astra_trade.apps.desktop.views.market import MarketPage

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

    from astra_trade.apps.desktop.viewmodels.context import DesktopContext
    from astra_trade.apps.desktop.views.agent_config import AgentConfigPage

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
            return [{"exchange_id": 1, "is_default": True, "symbols": ["BTC-USDT", "ETH-USDT", "SOL-USDT"]}]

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
def test_agent_config_trade_mode_applies_uppercase_and_lowercase() -> None:
    """AgentConfigPage 正确回填后端大写 trade_mode（DIRECT/GRID/AUTO）并保持选中项一致。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.apps.desktop.viewmodels.context import DesktopContext
    from astra_trade.apps.desktop.views.agent_config import AgentConfigPage

    QApplication.instance() or QApplication([])
    page = AgentConfigPage(DesktopContext())
    for raw_mode, expected in (("DIRECT", "DIRECT"), ("GRID", "GRID"), ("direct", "DIRECT"), ("AUTO", "AUTO")):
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

    from astra_trade.apps.desktop.viewmodels.context import DesktopContext
    from astra_trade.apps.desktop.views.risk import RiskPage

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
