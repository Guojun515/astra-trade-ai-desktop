"""Supervisor HTTP / WebSocket API 测试。"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from astra_trade.backend.app import create_app
from astra_trade.common.contracts.system import BackendStatusDTO, RuntimeStatusDTO

TOKEN = "test-token"
HEADERS = {"X-Astra-Token": TOKEN}


class FakeManager:
    """用于 API 测试的后台启动器替身。"""

    def __init__(self) -> None:
        """初始化调用记录与监听器占位。"""
        self.start_all_called = False
        self.stop_all_called = False
        self.listener: Any = None

    def set_listener(self, listener: Any) -> None:
        """记录 API 注册的事件监听器。

        Args:
            listener: 需要保存的监听器对象。
        """
        self.listener = listener

    async def start_all(self) -> None:
        """记录已调用全部启动。"""
        self.start_all_called = True

    async def stop_all(self) -> None:
        """记录已调用全部停止。"""
        self.stop_all_called = True

    def status(self) -> BackendStatusDTO:
        """返回固定后台服务状态快照。"""
        return BackendStatusDTO(
            pid=123,
            version="0.2.2",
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


def _build_client() -> tuple[TestClient, FakeManager]:
    """创建挂载替身进程管理器的测试客户端。

    Returns:
        测试客户端及其使用的 FakeManager。
    """
    manager = FakeManager()
    app = create_app(manager, TOKEN, start_runtime=False)  # type: ignore[arg-type]
    return TestClient(app), manager


def test_health_is_public() -> None:
    """验证健康检查接口无需令牌即可访问并返回 ok 状态。"""
    client, _ = _build_client()
    with client:
        response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_request_id_is_added_and_echoed() -> None:
    """验证请求 ID 缺失时自动生成，已提供时原样回显。"""
    client, _ = _build_client()
    with client:
        generated = client.get("/api/health")
        provided = client.get(
            "/api/health",
            headers={"X-Request-ID": "req_custom"},
        )

    assert generated.headers["X-Request-ID"].startswith("req_")
    assert provided.headers["X-Request-ID"] == "req_custom"


def test_status_requires_token() -> None:
    """验证状态接口拒绝匿名请求，并在令牌正确时返回后台 PID。"""
    client, _ = _build_client()
    with client:
        assert client.get("/api/status").status_code == 401

        response = client.get("/api/status", headers=HEADERS)

    assert response.status_code == 200
    assert response.json()["pid"] == 123
    assert response.json()["state"] == "healthy"


def test_backend_actions() -> None:
    """验证后台启停/重启接口调用启动器生命周期并返回最新状态。"""
    client, manager = _build_client()
    with client:
        started = client.post("/api/backend/start", headers=HEADERS)
        stopped = client.post("/api/backend/stop", headers=HEADERS)
        restarted = client.post("/api/backend/restart", headers=HEADERS)

    assert started.status_code == 200
    assert stopped.status_code == 200
    assert restarted.status_code == 200
    assert started.json()["status"]["pid"] == 123
    assert stopped.json()["message"] == "后台服务已停止"
    assert restarted.json()["message"] == "后台服务已重启"
    assert manager.start_all_called is True
    assert manager.stop_all_called is True


def test_websocket_sends_snapshot() -> None:
    """验证 WebSocket 建立连接后首先推送状态快照。"""
    client, _ = _build_client()
    with client, client.websocket_connect(f"/ws/status?token={TOKEN}") as websocket:
        event = websocket.receive_json()

    assert event["type"] == "snapshot"
    assert event["status"]["pid"] == 123


def test_lifespan_does_not_autostart_when_disabled() -> None:
    """验证禁用自动启动时生命周期只停止进程而不启动。"""
    client, manager = _build_client()
    with client:
        pass

    assert manager.start_all_called is False
    assert manager.stop_all_called is True
