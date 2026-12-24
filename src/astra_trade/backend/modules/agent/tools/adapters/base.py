"""外部工具源适配器协议（MCP / HTTP / 受控网页等统一入口）。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from astra_trade.backend.modules.agent.tools.common import ToolError


class ToolSourceAdapter(Protocol):
    """外部工具源统一适配协议。"""

    async def list_tools(self) -> list[dict[str, Any]]:
        """列出该工具源提供的工具描述（含 name/description/parameters）。"""
        ...

    async def call(self, name: str, args: Mapping[str, Any]) -> dict[str, Any]:
        """调用指定工具并返回 JSON 字典结果。"""
        ...

    async def test_connection(self) -> dict[str, Any]:
        """测试工具源连通性并返回诊断信息。"""
        ...

    async def aclose(self) -> None:
        """幂等关闭底层连接或子进程。"""
        ...


__all__ = ["ToolError", "ToolSourceAdapter"]
