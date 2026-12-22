"""工具中心契约（元数据、写白名单、工具源）测试。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest

from astra_trade.backend.modules.agent.tools.common import (
    ToolDefinition,
    ToolError,
    ToolRegistry,
)
from astra_trade.backend.modules.agent.tools.service import ToolService, ToolSourceService


async def _echo(args: Mapping[str, Any]) -> dict[str, Any]:
    return {"ok": True, **dict(args)}


def test_tool_definition_carries_required_metadata() -> None:
    """工具定义统一带信任标签、可消费模式、策略与描述指纹。"""
    tool = ToolDefinition("demo_read", "演示只读工具", _echo)
    assert tool.trust == "builtin"
    assert tool.enabled_for == ("auto", "chat")
    assert tool.policy == "allow"
    assert len(tool.description_hash) == 32

    descriptor = _register_and_describe(tool)
    assert descriptor["trust"] == "builtin"
    assert descriptor["enabled_for"] == ["auto", "chat"]
    assert descriptor["policy"] == "allow"
    assert descriptor["description_hash"] == tool.description_hash

    changed = ToolDefinition("demo_read", "演示只读工具（说明变更）", _echo)
    assert changed.description_hash != tool.description_hash


def _register_and_describe(tool: ToolDefinition) -> dict[str, Any]:
    """注册工具并返回其描述字典。"""
    registry = ToolRegistry()
    registry.register(tool)
    return registry.descriptors()[0]


async def test_tool_service_enforces_write_whitelist() -> None:
    """ToolService 在执行前强制校验写操作白名单。"""
    registry = ToolRegistry()
    registry.register(ToolDefinition("demo_write", "未列入白名单的写工具", _echo, write=True))
    registry.register(ToolDefinition("create_strategy", "白名单内写工具", _echo, write=True))
    service = ToolService(registry)

    assert await service.call("create_strategy", {"x": 1}) == {"ok": True, "x": 1}
    with pytest.raises(ToolError, match="白名单"):
        await service.call("demo_write", {})


def test_tool_source_service_lists_builtin_and_external_sources() -> None:
    """工具源服务汇总内置工具源，并支持登记外部工具源元数据。"""
    registry = ToolRegistry()
    registry.register(ToolDefinition("get_market_data", "行情", _echo))
    registry.register(ToolDefinition("get_kline", "K 线", _echo))

    service = ToolSourceService(lambda: registry.descriptors())
    sources = service.list_sources()
    assert len(sources) == 1
    builtin = sources[0]
    assert builtin["source_id"] == "builtin"
    assert builtin["trust"] == "builtin"
    assert builtin["tool_count"] == 2
    assert set(builtin["enabled_for"]) == {"auto", "chat"}
    assert len(builtin["description_hash"]) == 32

    service.register_external_source(
        "mcp__notion",
        kind="mcp",
        tool_count=3,
        description_hash="abc",
    )
    sources = service.list_sources()
    assert len(sources) == 2
    external = sources[1]
    assert external["trust"] == "external"
    assert external["enabled_for"] == ["chat"]
    assert "mcp__notion" in service.source_snapshot()
    assert service.remove_external_source("mcp__notion") is True
    assert service.remove_external_source("mcp__notion") is False
