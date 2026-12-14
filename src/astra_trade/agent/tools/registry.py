"""Tool registry."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from astra_trade.agent.tools.backend import ToolError
from astra_trade.agent.tools.definition import ToolDefinition


class ToolRegistry:
    """Register and invoke agent tools."""

    def __init__(self) -> None:
        """Initialize an empty registry."""
        self._tools: dict[str, ToolDefinition] = {}

    def register(self, tool: ToolDefinition) -> None:
        """Register a tool; duplicates are rejected."""
        if tool.name in self._tools:
            raise ToolError(f"Tool duplicate registration: {tool.name}")
        self._tools[tool.name] = tool

    def get(self, name: str) -> ToolDefinition:
        """Get a tool definition."""
        try:
            return self._tools[name]
        except KeyError as exc:
            raise ToolError(f"Unknown tool: {name}") from exc

    def specs(self, *, write: bool | None = None) -> list[dict[str, Any]]:
        """List tool specs."""
        return [
            tool.spec() for tool in self._tools.values() if write is None or tool.write is write
        ]

    async def call(self, name: str, arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Invoke a tool and return a JSON dictionary."""
        tool = self.get(name)
        args = dict(arguments or {})
        if tool.requires_strategy and not str(args.get("strategy_id") or "").strip():
            raise ToolError(f"Tool {name} requires strategy_id")
        try:
            return await tool.handler(args)
        except ToolError:
            raise
        except Exception as exc:
            raise ToolError(f"Tool {name} execution failed: {exc}") from exc


__all__ = ["ToolRegistry"]
