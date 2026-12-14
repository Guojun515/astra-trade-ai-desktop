"""子进程健康检查接口测试。"""

from __future__ import annotations

import os

from fastapi.testclient import TestClient

from astra_trade.libs.common.ipc.health import create_health_app


def test_health_requires_token() -> None:
    """验证健康检查接口拒绝匿名访问，并在令牌正确时返回角色与 PID。"""
    app = create_health_app("agent", "secret-token")

    with TestClient(app) as client:
        assert client.get("/health").status_code == 401

        response = client.get(
            "/health",
            headers={"X-Astra-Token": "secret-token"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["role"] == "agent"
    assert payload["pid"] == os.getpid()


def test_health_rejects_wrong_token() -> None:
    """验证健康检查接口在令牌不匹配时返回 401。"""
    app = create_health_app("worker", "secret-token")

    with TestClient(app) as client:
        response = client.get(
            "/health",
            headers={"X-Astra-Token": "wrong-token"},
        )

    assert response.status_code == 401
