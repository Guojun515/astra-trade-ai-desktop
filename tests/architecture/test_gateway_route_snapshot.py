"""后台网关路由清单与关键响应 schema 快照测试。"""

from __future__ import annotations

from typing import Any

from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from astra_trade.backend.app import create_app
from astra_trade.common.contracts.system import BackendStatusDTO, RuntimeStatusDTO

TOKEN = "snapshot-token"
HEADERS = {"X-Astra-Token": TOKEN}


class FakeManager:
    """用于路由快照的最小后台启动器替身。"""

    def set_listener(self, listener: Any) -> None:
        """记录监听器。"""
        self.listener = listener

    async def start_all(self) -> None:
        """跳过启动。"""

    async def stop_all(self) -> None:
        """跳过停止。"""

    def status(self) -> BackendStatusDTO:
        """返回固定后台状态快照。"""
        return BackendStatusDTO(
            pid=123,
            version="snapshot",
            state="healthy",
            started_at_ms=1000,
            runtimes=(
                RuntimeStatusDTO(name="worker", state="running", started_at_ms=1000),
                RuntimeStatusDTO(name="agent", state="running", started_at_ms=1000),
                RuntimeStatusDTO(name="intel", state="disabled"),
            ),
        )

    def job_statuses(self) -> list[dict[str, Any]]:
        """返回空 job 状态列表。"""
        return []


_BUILTIN_DOC_PATHS = frozenset({"/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"})


def _routes() -> list[tuple[str, str]]:
    """提取应用全部业务 HTTP 路由与 WebSocket 路径（忽略随环境开关变化的文档路由）。"""
    app = create_app(FakeManager(), TOKEN, start_runtime=False)
    items: list[tuple[str, str]] = []

    def walk(route_list: list[Any]) -> None:
        for r in route_list:
            if hasattr(r, "original_router"):
                walk(r.original_router.routes)
            elif isinstance(r, APIRoute):
                if r.path not in _BUILTIN_DOC_PATHS:
                    items.append((r.path, ",".join(sorted(r.methods))))
            elif hasattr(r, "path") and r.path not in _BUILTIN_DOC_PATHS:
                items.append((r.path, "WS"))

    walk(app.routes)
    return sorted(items)


def test_gateway_route_snapshot() -> None:
    """路由清单发生增删时必须同步更新本快照。"""
    assert _routes() == [
        ("/api/account", "GET"),
        ("/api/accounts", "GET"),
        ("/api/accounts/selectable", "GET"),
        ("/api/accounts/switch", "POST"),
        ("/api/agent/decisions", "GET"),
        ("/api/agent/executions", "GET"),
        ("/api/agent/gates", "GET"),
        ("/api/agent/gates/{gate_code}", "PUT"),
        ("/api/agent/gates/{gate_code}/reset", "POST"),
        ("/api/agent/prompts", "GET"),
        ("/api/agent/prompts/preview", "POST"),
        ("/api/agent/prompts/{key}", "DELETE"),
        ("/api/agent/prompts/{key}", "PUT"),
        ("/api/agent/run", "POST"),
        ("/api/agent/setup-config", "GET"),
        ("/api/agent/setup-config", "PUT"),
        ("/api/agent/signals", "GET"),
        ("/api/agent/signals/performance", "GET"),
        ("/api/agent/signals/scan", "POST"),
        ("/api/agent/signals/{signal_id}", "GET"),
        ("/api/agent/status", "GET"),
        ("/api/agent/tool-calls", "GET"),
        ("/api/ai/config", "GET"),
        ("/api/ai/config", "PUT"),
        ("/api/ai/logs", "GET"),
        ("/api/ai/models", "GET"),
        ("/api/ai/models", "POST"),
        ("/api/ai/models/{model_id}", "DELETE"),
        ("/api/ai/models/{model_id}", "PUT"),
        ("/api/ai/models/{model_id}/default", "POST"),
        ("/api/ai/models/{model_id}/logs", "GET"),
        ("/api/ai/models/{model_id}/test", "POST"),
        ("/api/ai/providers", "GET"),
        ("/api/ai/providers", "POST"),
        ("/api/ai/providers/{provider_id}", "DELETE"),
        ("/api/ai/providers/{provider_id}", "PUT"),
        ("/api/ai/providers/{provider_id}/test", "POST"),
        ("/api/ai/tasks", "GET"),
        ("/api/ai/tasks/{task}", "PUT"),
        ("/api/ai/token-stats", "GET"),
        ("/api/analysis/pnl", "GET"),
        ("/api/backend/restart", "POST"),
        ("/api/backend/start", "POST"),
        ("/api/backend/stop", "POST"),
        ("/api/chat/actions/{action_id}/confirm", "POST"),
        ("/api/chat/actions/{action_id}/reject", "POST"),
        ("/api/chat/attachments", "POST"),
        ("/api/chat/commands", "GET"),
        ("/api/chat/exports/{export_id}", "GET"),
        ("/api/chat/memories", "GET"),
        ("/api/chat/memories", "POST"),
        ("/api/chat/memories/{memory_id}", "DELETE"),
        ("/api/chat/memories/{memory_id}", "PUT"),
        ("/api/chat/runs/{run_id}/cancel", "POST"),
        ("/api/chat/sessions", "GET"),
        ("/api/chat/sessions", "POST"),
        ("/api/chat/sessions/{session_id}", "DELETE"),
        ("/api/chat/sessions/{session_id}", "GET"),
        ("/api/chat/sessions/{session_id}", "PUT"),
        ("/api/chat/sessions/{session_id}/messages", "POST"),
        ("/api/chat/settings", "GET"),
        ("/api/chat/settings", "PUT"),
        ("/api/config-changes", "GET"),
        ("/api/config-changes/{change_id}/rollback", "POST"),
        ("/api/dashboard", "GET"),
        ("/api/events", "GET"),
        ("/api/exchange-accounts", "GET"),
        ("/api/exchange-accounts", "POST"),
        ("/api/exchange-accounts/{account_id}", "DELETE"),
        ("/api/exchange-accounts/{account_id}", "PUT"),
        ("/api/exchange-accounts/{account_id}/cash-flows", "GET"),
        ("/api/exchange-accounts/{account_id}/default", "POST"),
        ("/api/exchange-accounts/{account_id}/deposit", "POST"),
        ("/api/exchange-accounts/{account_id}/leverages", "GET"),
        ("/api/exchange-accounts/{account_id}/leverages", "PUT"),
        ("/api/exchange-accounts/{account_id}/leverages/sync", "POST"),
        ("/api/exchange/status", "GET"),
        ("/api/exchange/test", "POST"),
        ("/api/exchanges", "GET"),
        ("/api/exchanges", "POST"),
        ("/api/exchanges/{exchange_id}", "DELETE"),
        ("/api/exchanges/{exchange_id}", "PUT"),
        ("/api/exchanges/{exchange_id}/default", "POST"),
        ("/api/health", "GET"),
        ("/api/intel/history", "GET"),
        ("/api/intel/news", "GET"),
        ("/api/intel/news/{item_id}", "GET"),
        ("/api/intel/snapshot", "GET"),
        ("/api/intel/sources", "GET"),
        ("/api/intel/sources/{source_id}", "PUT"),
        ("/api/market/derivatives", "GET"),
        ("/api/market/tickers", "GET"),
        ("/api/market/{symbol}", "GET"),
        ("/api/market/{symbol}/contract", "GET"),
        ("/api/orders", "GET"),
        ("/api/orders/{local_order_id}/cancel", "POST"),
        ("/api/positions", "GET"),
        ("/api/positions/close", "POST"),
        ("/api/reports/runs", "GET"),
        ("/api/reports/runs/{run_id}", "GET"),
        ("/api/reports/runs/{run_id}/export", "GET"),
        ("/api/reports/runs/{run_id}/proposals/{proposal_id}/decision", "POST"),
        ("/api/reports/runs/{run_id}/proposals/{proposal_id}/rollback", "POST"),
        ("/api/reports/tasks", "GET"),
        ("/api/reports/tasks", "POST"),
        ("/api/reports/tasks/{task_id}", "DELETE"),
        ("/api/reports/tasks/{task_id}", "PUT"),
        ("/api/reports/tasks/{task_id}/run", "POST"),
        ("/api/reports/variables", "GET"),
        ("/api/risk/config", "GET"),
        ("/api/risk/config", "PUT"),
        ("/api/risk/kill-switch", "POST"),
        ("/api/risk/overrides/{symbol}", "DELETE"),
        ("/api/risk/overrides/{symbol}", "PUT"),
        ("/api/risk/records", "GET"),
        ("/api/settings/registry", "GET"),
        ("/api/shutdown", "POST"),
        ("/api/skills", "GET"),
        ("/api/skills/github", "GET"),
        ("/api/skills/github/install", "POST"),
        ("/api/skills/import", "POST"),
        ("/api/skills/index", "GET"),
        ("/api/skills/index/install", "POST"),
        ("/api/skills/market", "GET"),
        ("/api/skills/market/install", "POST"),
        ("/api/skills/{skill_id}", "DELETE"),
        ("/api/skills/{skill_id}", "PUT"),
        ("/api/status", "GET"),
        ("/api/strategies", "GET"),
        ("/api/strategies", "POST"),
        ("/api/strategies/{strategy_id}", "GET"),
        ("/api/strategies/{strategy_id}", "PUT"),
        ("/api/strategies/{strategy_id}/{action}", "POST"),
        ("/api/system/cleanup", "POST"),
        ("/api/system/info", "GET"),
        ("/api/tool-sources", "GET"),
        ("/api/tool-sources", "POST"),
        ("/api/tool-sources/registry", "GET"),
        ("/api/tool-sources/{source_id}", "DELETE"),
        ("/api/tool-sources/{source_id}/grants", "GET"),
        ("/api/tool-sources/{source_id}/grants", "PUT"),
        ("/api/tool-sources/{source_id}/test", "POST"),
        ("/api/tools", "GET"),
        ("/api/trading-profiles", "GET"),
        ("/api/trading-profiles", "POST"),
        ("/api/trading-profiles/{profile_id}", "DELETE"),
        ("/api/trading-profiles/{profile_id}", "PUT"),
        ("/api/trading-profiles/{profile_id}/apply", "POST"),
        ("/api/trading-profiles/{profile_id}/reset", "POST"),
        ("/api/ui/settings", "GET"),
        ("/api/ui/settings", "PUT"),
        ("/ws/chat", "WS"),
        ("/ws/market", "WS"),
        ("/ws/status", "WS"),
    ]


def test_key_response_schema_snapshot() -> None:
    """关键接口的响应字段保持兼容。"""
    app = create_app(FakeManager(), TOKEN, start_runtime=False)
    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert set(health.json()) == {"status", "role", "version"}

        assert client.get("/api/status").status_code == 401
        status = client.get("/api/status", headers=HEADERS)
        payload = status.json()
        assert status.status_code == 200
        assert set(payload) == {
            "pid",
            "version",
            "state",
            "started_at_ms",
            "last_error",
            "runtimes",
        }
        runtime = payload["runtimes"][0]
        assert {"name", "state", "started_at_ms", "last_error"} <= set(runtime)
