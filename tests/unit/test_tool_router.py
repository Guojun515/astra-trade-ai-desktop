"""多后端工具动态发现与本地写白名单测试。"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from astra_trade.apps.agent.tools.router import RemoteToolRouter
from astra_trade.apps.agent.tools.write_whitelist import (
    AGENT_WRITE_TOOL_WHITELIST,
    is_allowed_write_execution,
    is_write_tool,
)
from astra_trade.libs.common.contracts.tools import ToolSpecDTO
from astra_trade.libs.common.tools import ToolError


def _mock_transport(catalogs: dict[str, dict[str, Any]]) -> httpx.MockTransport:
    """构造返回预设 ``/api/tools`` 与处理 ``POST /api/tools/{name}`` 的 MockTransport。"""

    def handler(request: httpx.Request) -> httpx.Response:
        base = f"{request.url.scheme}://{request.url.host}:{request.url.port}"
        if request.method == "GET" and request.url.path == "/api/tools":
            if base not in catalogs:
                return httpx.Response(503, json={"detail": "down"})
            return httpx.Response(200, json=catalogs[base])
        if request.method == "POST" and request.url.path.startswith("/api/tools/"):
            tool_name = request.url.path.split("/")[-1]
            payload = json.loads(request.content.decode("utf-8") or "{}")
            return httpx.Response(
                200,
                json={"service": catalogs[base]["service"], "tool": tool_name, "args": payload},
            )
        return httpx.Response(404)

    return httpx.MockTransport(handler)


async def test_router_discovers_and_routes_across_multiple_services() -> None:
    """路由器能从多个服务发现工具并按工具名称精确路由调用。"""
    catalogs = {
        "http://127.0.0.1:8767": {
            "service": "worker",
            "tools": [
                {
                    "name": "get_market_data",
                    "description": "获取行情",
                    "parameters": {"type": "object", "properties": {}},
                    "write": False,
                    "requires_strategy": False,
                },
                {
                    "name": "execute_trade",
                    "description": "下单",
                    "parameters": {"type": "object", "properties": {}},
                    "write": True,
                    "requires_strategy": True,
                },
            ],
        },
        "http://127.0.0.1:8768": {
            "service": "intel",
            "tools": [
                {
                    "name": "get_news",
                    "description": "查询快讯",
                    "parameters": {"type": "object", "properties": {}},
                    "write": False,
                    "requires_strategy": False,
                }
            ],
        },
    }
    async with httpx.AsyncClient(transport=_mock_transport(catalogs)) as client:
        router = RemoteToolRouter(client=client)
        w_count = await router.discover_service("worker", "http://127.0.0.1:8767", "tok")
        i_count = await router.discover_service("intel", "http://127.0.0.1:8768", "tok")
        skipped = await router.discover_service(
            "optional_svc", "http://127.0.0.1:8799", "tok", optional=True
        )

        assert w_count == 2
        assert i_count == 1
        assert skipped == 0

        read_names = [item["name"] for item in router.specs(write=False)]
        assert read_names == ["get_market_data", "get_news"]
        assert [item["name"] for item in router.specs(write=True)] == ["execute_trade"]

        res_worker = await router.call("get_market_data", {"symbol": "BTC-USDT"})
        res_intel = await router.call("get_news", {"symbol": "BTC-USDT"})
        assert res_worker["service"] == "worker"
        assert res_intel["service"] == "intel"


async def test_router_enforces_local_write_whitelist_and_conflicts() -> None:
    """远端声称未在白名单内的写工具会被拒绝执行，重复注册工具名会报错。"""
    router = RemoteToolRouter()
    # 即使远端把 write 标为 False，只要在本地白名单内也视为写工具。
    router.register_remote_tool(
        "worker",
        "http://127.0.0.1:8767",
        "tok",
        ToolSpecDTO(name="execute_trade", description="x", write=False, requires_strategy=True),
    )
    assert [item["name"] for item in router.specs(write=False)] == []
    assert is_write_tool("execute_trade", remote_write=False)
    assert "execute_trade" in AGENT_WRITE_TOOL_WHITELIST

    # 未知写工具即使远端标了 write=True，也不允许调用。
    router.register_remote_tool(
        "intel",
        "http://127.0.0.1:8768",
        "tok",
        ToolSpecDTO(name="rogue_write", description="bad", write=True),
    )
    assert not is_allowed_write_execution("rogue_write")
    with pytest.raises(ToolError, match="白名单"):
        await router.call("rogue_write", {})

    # 重复注册同名工具抛出异常。
    with pytest.raises(ToolError, match="工具名冲突"):
        router.register_remote_tool(
            "intel",
            "http://127.0.0.1:8768",
            "tok",
            ToolSpecDTO(name="execute_trade", description="dup", write=True),
        )


async def test_router_get_exposes_write_attribute_and_intel_backend_routes() -> None:
    """RemoteToolRouter.get().write 兼容工作流检查，且 RemoteIntelBackend 可挂载到工具注册表。"""
    from astra_trade.apps.agent.tools.builder import build_tool_registry
    from astra_trade.apps.agent.tools.remote import RemoteIntelBackend, RemoteToolBackend

    catalogs = {
        "http://127.0.0.1:8767": {"service": "worker", "tools": []},
        "http://127.0.0.1:8768": {"service": "intel", "tools": []},
    }
    router = RemoteToolRouter()
    router.register_remote_tool(
        "worker",
        "http://127.0.0.1:8767",
        "tok",
        ToolSpecDTO(name="execute_trade", description="x", write=False, requires_strategy=True),
    )
    assert router.get("execute_trade").write is True

    async with httpx.AsyncClient(transport=_mock_transport(catalogs)) as client:
        worker_backend = RemoteToolBackend("http://127.0.0.1:8767", "tok", client=client)
        intel_backend = RemoteIntelBackend("http://127.0.0.1:8768", "tok", client=client)
        registry = build_tool_registry(worker_backend, intel_backend=intel_backend)

        read_names = {item["name"] for item in registry.specs(write=False)}
        assert {
            "get_derivatives_sentiment",
            "get_sentiment_snapshot",
            "get_sentiment_history",
            "get_news",
            "get_news_detail",
            "search_news",
        } <= read_names

        deriv_res = await registry.call("get_derivatives_sentiment", {"symbol": "DOGE-USDT"})
        news_res = await registry.call("get_news", {"symbol": "DOGE-USDT", "limit": 5})
        assert deriv_res["service"] == "worker"
        assert deriv_res["tool"] == "get_derivatives_sentiment"
        assert news_res["service"] == "intel"
        assert news_res["tool"] == "get_news"
        assert news_res["args"]["limit"] == 5
