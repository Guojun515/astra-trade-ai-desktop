"""FastAPI 标准化基础设施与契约测试（httpx.AsyncClient + dependency_overrides）。"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from astra_trade.backend.app import create_app
from astra_trade.backend.infra.http import (
    AuthProvider,
    UnauthorizedError,
)
from astra_trade.backend.modules.trading.api.dependencies import get_trading_runtime
from astra_trade.common.contracts.system import BackendStatusDTO, RuntimeStatusDTO

TOKEN = "contract-test-token"
HEADERS = {"X-Astra-Token": TOKEN}


class _FakeManager:
    def set_listener(self, listener: Any) -> None:
        self.listener = listener

    async def start_all(self) -> None:
        return None

    async def stop_all(self) -> None:
        return None

    def status(self) -> BackendStatusDTO:
        return BackendStatusDTO(
            pid=999,
            version="0.2.3",
            state="healthy",
            started_at_ms=1000,
            runtimes=(RuntimeStatusDTO(name="worker", state="running", started_at_ms=1000),),
        )

    def job_statuses(self) -> list[dict[str, Any]]:
        return []


class _AlwaysDenyAuth:
    def verify_http(self, request: Any, token: str | None) -> None:
        _ = request, token
        raise UnauthorizedError("自定义鉴权拒绝", code="CUSTOM_UNAUTH")

    def verify_ws(self, token: str | None) -> bool:
        _ = token
        return False


def _build_app(*, auth_provider: AuthProvider | None = None) -> Any:
    return create_app(
        _FakeManager(),  # type: ignore[arg-type]
        TOKEN,
        start_runtime=False,
        auth_provider=auth_provider,
    )


@pytest.mark.asyncio
async def test_unified_error_envelope_401_and_503() -> None:
    """验证 401/503 错误统一返回 ErrorResponse 信封与 request_id。"""
    app = _build_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        unauth = await client.get("/api/status", headers={"X-Request-ID": "req_401"})
        assert unauth.status_code == 401
        body = unauth.json()
        assert body["code"] == "UNAUTHORIZED"
        assert body["message"] == body["detail"]
        assert body["request_id"] == "req_401"

        unavailable = await client.get("/api/orders", headers=HEADERS)
        assert unavailable.status_code == 503
        body_503 = unavailable.json()
        assert body_503["code"] == "SERVICE_UNAVAILABLE"
        assert body_503["request_id"].startswith("req_")


@pytest.mark.asyncio
async def test_validation_error_envelope_422_and_dependency_override() -> None:
    """验证 Pydantic 校验失败返回 422 信封且支持 dependency_overrides。"""
    app = _build_app()
    app.dependency_overrides[get_trading_runtime] = lambda: object()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        invalid = await client.post(
            "/api/positions/close",
            headers=HEADERS,
            json={"symbol": "BTC-USDT", "position_side": "invalid", "volume": -1},
        )
    assert invalid.status_code == 422
    payload = invalid.json()
    assert payload["code"] == "VALIDATION_ERROR"
    assert payload["details"]["errors"]
    assert payload["request_id"].startswith("req_")


@pytest.mark.asyncio
async def test_unexpected_exception_is_redacted() -> None:
    """验证未预期异常返回 500 脱敏信息且不泄漏内部细节。"""
    app = _build_app()

    @app.get("/api/__boom")
    async def _boom() -> dict[str, str]:
        raise RuntimeError("secret-internal-dsn-password")

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/api/__boom")
    assert resp.status_code == 500
    body = resp.json()
    assert body["code"] == "INTERNAL_ERROR"
    assert "secret-internal-dsn-password" not in resp.text
    assert body["request_id"].startswith("req_")


@pytest.mark.asyncio
async def test_pluggable_auth_provider_override() -> None:
    """验证 create_app 支持注入自定义 AuthProvider。"""
    app = _build_app(auth_provider=_AlwaysDenyAuth())
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/api/status", headers=HEADERS)
    assert resp.status_code == 401
    assert resp.json()["code"] == "CUSTOM_UNAUTH"


@pytest.mark.asyncio
async def test_openapi_schema_exposes_standardized_dtos(monkeypatch: pytest.MonkeyPatch) -> None:
    """验证开启文档开关后 OpenAPI schema 包含标准化 DTO 与核心路径。"""
    monkeypatch.setenv("ASTRA_ENABLE_DOCS", "true")
    from astra_trade.common.config import get_settings

    get_settings.cache_clear()
    try:
        app = _build_app()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/openapi.json")
        assert resp.status_code == 200
        schema = resp.json()
        assert schema["info"]["version"] == "0.2.3"
        schemas = schema["components"]["schemas"]
        assert "HealthResponse" in schemas
        assert "ClosePositionRequest" in schemas
        assert "StrategyWriteRequest" in schemas
        assert "/api/orders" in schema["paths"]
        assert "/api/health" in schema["paths"]
        assert "/api/tools" in schema["paths"]
        assert "/api/agent/tools" not in schema["paths"]
        assert "/api/reports/runs/{run_id}/export" in schema["paths"]
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_not_found_envelope_404_and_page_result_schema() -> None:
    """验证 404 统一错误信封与通用分页模型 PageResult 契约。"""
    from astra_trade.backend.infra.http import PageParams, PageResult

    app = _build_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/api/nonexistent-endpoint-023", headers=HEADERS)
    assert resp.status_code == 404
    body = resp.json()
    assert body["code"] == "NOT_FOUND"
    assert body["request_id"].startswith("req_")

    params = PageParams(limit=20, offset=40)
    page = PageResult[str](items=["a", "b"], total=42, limit=params.limit, offset=params.offset)
    assert page.model_dump() == {"items": ["a", "b"], "total": 42, "limit": 20, "offset": 40}
