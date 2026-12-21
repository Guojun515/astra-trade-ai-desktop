"""Supervisor HTTP / WebSocket API 测试。"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from astra_trade.apps.supervisor.api import create_app
from astra_trade.libs.common.contracts import (
    ProcessStatusDTO,
    SupervisorStatusDTO,
)

TOKEN = "test-token"
HEADERS = {"X-Astra-Token": TOKEN}
KNOWN_PROCESSES = {"agent", "worker"}


class FakeManager:
    """用于 API 测试的进程管理器替身。"""

    def __init__(self) -> None:
        """初始化调用记录、生命周期标记与监听器占位。"""
        self.started: list[str] = []
        self.stopped: list[str] = []
        self.restarted: list[str] = []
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

    async def start(self, name: str) -> None:
        """记录单个进程的启动调用。

        Args:
            name: 被启动的进程名。
        """
        self.started.append(name)

    async def stop(self, name: str) -> None:
        """记录单个进程的停止调用。

        Args:
            name: 被停止的进程名。
        """
        self.stopped.append(name)

    async def restart(self, name: str) -> None:
        """记录单个进程的重启调用。

        Args:
            name: 被重启的进程名。
        """
        self.restarted.append(name)

    def snapshot(self) -> SupervisorStatusDTO:
        """返回只包含 agent 进程的固定状态快照。

        Returns:
            用于断言 API 响应的 Supervisor 状态。
        """
        return SupervisorStatusDTO(
            supervisor_pid=123,
            version="0.2.1",
            processes=(self._status("agent"),),
        )

    def get_status(self, name: str) -> ProcessStatusDTO:
        """返回指定进程的状态。

        Args:
            name: 进程名。

        Returns:
            该进程的状态 DTO。

        Raises:
            KeyError: 当进程名不在已知列表中时。
        """
        if name not in KNOWN_PROCESSES:
            raise KeyError(f"未知进程: {name}")
        return self._status(name)

    def tail_log(self, name: str, lines: int = 200) -> str:
        """返回指定进程的模拟日志尾部。

        Args:
            name: 进程名。
            lines: 请求的日志行数，此处不影响固定返回值。

        Returns:
            两行固定日志内容。

        Raises:
            KeyError: 当进程名不在已知列表中时。
        """
        if name not in KNOWN_PROCESSES:
            raise KeyError(f"未知进程: {name}")
        return "line-1\nline-2"

    @staticmethod
    def _status(name: str) -> ProcessStatusDTO:
        """构造指定名称的停止状态 DTO。

        Args:
            name: 进程名。

        Returns:
            状态为 stopped 的进程状态。
        """
        return ProcessStatusDTO(
            name=name,
            role=name,
            state="stopped",
            health_port=8766,
        )


def _build_client() -> tuple[TestClient, FakeManager]:
    """创建挂载替身进程管理器的测试客户端。

    Returns:
        测试客户端及其使用的 FakeManager。
    """
    manager = FakeManager()
    app = create_app(manager, TOKEN, start_processes=False)  # type: ignore[arg-type]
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
    """验证状态接口拒绝匿名请求，并在令牌正确时返回 Supervisor PID。"""
    client, _ = _build_client()
    with client:
        assert client.get("/api/status").status_code == 401

        response = client.get("/api/status", headers=HEADERS)

    assert response.status_code == 200
    assert response.json()["supervisor_pid"] == 123


def test_process_actions() -> None:
    """验证启动、停止、重启接口分别把动作转发给进程管理器。"""
    client, manager = _build_client()
    with client:
        assert client.post("/api/processes/agent/start", headers=HEADERS).status_code == 200
        assert client.post("/api/processes/agent/stop", headers=HEADERS).status_code == 200
        assert client.post("/api/processes/agent/restart", headers=HEADERS).status_code == 200

    assert manager.started == ["agent"]
    assert manager.stopped == ["agent"]
    assert manager.restarted == ["agent"]


def test_process_logs() -> None:
    """验证日志接口按进程名返回日志内容。"""
    client, _ = _build_client()
    with client:
        response = client.get(
            "/api/processes/agent/logs",
            headers=HEADERS,
            params={"lines": 50},
        )

    assert response.status_code == 200
    assert response.json()["content"] == "line-1\nline-2"


def test_unknown_process_returns_404() -> None:
    """验证操作未知进程时返回 404。"""
    client, _ = _build_client()
    with client:
        response = client.post(
            "/api/processes/unknown/start",
            headers=HEADERS,
        )

    assert response.status_code == 404


def test_websocket_sends_snapshot() -> None:
    """验证 WebSocket 建立连接后首先推送状态快照。"""
    client, _ = _build_client()
    with client, client.websocket_connect(f"/ws/status?token={TOKEN}") as websocket:
        event = websocket.receive_json()

    assert event["type"] == "snapshot"
    assert event["status"]["supervisor_pid"] == 123


def test_lifespan_does_not_autostart_when_disabled() -> None:
    """验证禁用自动启动时生命周期只停止进程而不启动。"""
    client, manager = _build_client()
    with client:
        pass

    assert manager.start_all_called is False
    assert manager.stop_all_called is True
