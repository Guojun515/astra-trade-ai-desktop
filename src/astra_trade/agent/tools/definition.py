"""Tool definition DTO."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from astra_trade.agent.tools.backend import ToolError

ToolHandler = Callable[[Mapping[str, Any]], Awaitable[dict[str, Any]]]


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    """Metadata and handler for one agent tool."""

    name: str
    description: str
    handler: ToolHandler
    write: bool = False
    requires_strategy: bool = False
    schema: Mapping[str, Any] | None = None

    def spec(self) -> dict[str, Any]:
        """Convert to a model-readable tool spec."""
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.schema or {"type": "object", "properties": {}},
        }


__all__ = ["ToolDefinition", "ToolHandler"]
