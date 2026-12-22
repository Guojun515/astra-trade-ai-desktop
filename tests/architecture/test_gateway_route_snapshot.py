"""后台网关路由清单与关键响应 schema 快照测试。"""

from __future__ import annotations

from typing import Any

from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from astra_trade.backend.app import create_app
from astra_trade.common.contracts.system import ProcessStatusDTO, SupervisorStatusDTO

TOKEN = "snapshot-token"
HEADERS = {"X-Astra-Token": TOKEN}


class FakeManager:
    """用于路由快照的最小进程管理器替身。"""

    def set_listener(self, listener: Any) -> None:
        """记录监听器。"""
        self.listener = listener

    async def start_all(self) -> None:
        """跳过启动。"""

    async def stop_all(self) -> None:
        """跳过停止。"""

    async def start(self, name: str) -> None:
        """跳过单进程启动。"""

    async def stop(self, name: str) -> None:
        """跳过单进程停止。"""

    async def restart(self, name: str) -> None:
        """跳过单进程重启。"""

    def snapshot(self) -> SupervisorStatusDTO:
        """返回固定单后台快照。"""
        return SupervisorStatusDTO(
            supervisor_pid=123,
            version="snapshot",
            processes=(
                ProcessStatusDTO(
                    name="supervisor",
                    role="backend",
                    pid=123,
                    state="healthy",
                    restarts=0,
                    health_port=8765,
                ),
            ),
        )

    def get_status(self, name: str) -> ProcessStatusDTO:
        """返回固定状态。"""
        return ProcessStatusDTO(
            name=name,
            role="backend",
            pid=123,
            state="healthy",
            restarts=0,
            health_port=8765,
        )

    def tail_log(self, name: str, lines: int = 200) -> str:
        """返回固定日志。"""
        return ""


def _routes() -> list[tuple[str, str]]:
    """提取应用全部 HTTP 路由与 WebSocket 路径。"""
    app = create_app(FakeManager(), TOKEN, start_processes=False)
    items: list[tuple[str, str]] = []

    def walk(route_list: list[Any]) -> None:
        for r in route_list:
            if hasattr(r, "original_router"):
                walk(r.original_router.routes)
            elif isinstance(r, APIRoute):
                items.append((r.path, ",".join(sorted(r.methods))))
            elif hasattr(r, "path"):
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
        ("/api/agent/tools", "GET"),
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
        ("/api/processes/{name}/logs", "GET"),
        ("/api/processes/{name}/restart", "POST"),
        ("/api/processes/{name}/start", "POST"),
        ("/api/processes/{name}/stop", "POST"),
        ("/api/risk/config", "GET"),
        ("/api/risk/config", "PUT"),
        ("/api/risk/kill-switch", "POST"),
        ("/api/risk/overrides/{symbol}", "DELETE"),
        ("/api/risk/overrides/{symbol}", "PUT"),
        ("/api/risk/records", "GET"),
        ("/api/settings/registry", "GET"),
        ("/api/shutdown", "POST"),
        ("/api/status", "GET"),
        ("/api/strategies", "GET"),
        ("/api/strategies", "POST"),
        ("/api/strategies/{strategy_id}", "GET"),
        ("/api/strategies/{strategy_id}", "PUT"),
        ("/api/strategies/{strategy_id}/{action}", "POST"),
        ("/api/system/cleanup", "POST"),
        ("/api/system/info", "GET"),
        ("/api/tool-sources", "GET"),
        ("/api/tools", "GET"),
        ("/api/ui/settings", "GET"),
        ("/api/ui/settings", "PUT"),
        ("/openapi.json", "WS"),
        ("/ws/market", "WS"),
        ("/ws/status", "WS"),
    ]


def test_key_response_schema_snapshot() -> None:
    """关键接口的响应字段保持兼容。"""
    app = create_app(FakeManager(), TOKEN, start_processes=False)
    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert set(health.json()) == {"status", "role", "version"}

        assert client.get("/api/status").status_code == 401
        status = client.get("/api/status", headers=HEADERS)
        payload = status.json()
        assert status.status_code == 200
        assert set(payload) == {"supervisor_pid", "version", "processes"}
        process = payload["processes"][0]
        assert {
            "name",
            "role",
            "pid",
            "state",
            "restarts",
            "health_port",
        } <= set(process)
