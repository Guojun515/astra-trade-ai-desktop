"""可选 MCP 工具服务。

``mcp`` 属于可选依赖 ``ai``，未安装时不影响核心交易。
工具执行始终复用 :class:`ToolRegistry`，因此 MCP 只是传输层，
不绕过 Worker 风控。
"""

from __future__ import annotations

from typing import Any

from astra_trade.apps.agent.tools.registry import ToolRegistry


class McpUnavailable(RuntimeError):
    """未安装 mcp 依赖。"""


def create_mcp_server(registry: ToolRegistry, *, name: str = "astratrade") -> Any:
    """创建 FastMCP 服务并把注册表中的工具暴露出去。

    Args:
        registry: 已构建的工具注册表。
        name: MCP 服务名称。

    Returns:
        FastMCP 实例。

    Raises:
        McpUnavailable: 未安装 ``mcp`` 可选依赖。
    """
    try:
        import importlib

        module = importlib.import_module("mcp.server.fastmcp")
        FastMCP = module.FastMCP
    except (ImportError, AttributeError) as exc:
        raise McpUnavailable("未安装 mcp，请执行: uv sync --extra ai") from exc

    server = FastMCP(name)

    for spec in registry.specs():
        tool_name = str(spec["name"])

        async def _handler(_name: str = tool_name, **kwargs: Any) -> dict[str, Any]:
            """把 MCP 调用转发到统一注册表。"""
            return await registry.call(_name, kwargs)

        # FastMCP 通过装饰器注册；参数 schema 由函数签名与 docstring 描述。
        server.tool(name=tool_name, description=str(spec.get("description", "")))(_handler)
    return server


__all__ = ["McpUnavailable", "create_mcp_server"]
