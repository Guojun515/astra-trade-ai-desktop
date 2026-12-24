"""外部工具适配器错误定义。"""

from __future__ import annotations

from astra_trade.backend.modules.agent.tools.common.definition import ToolError


class ExternalToolError(ToolError):
    """外部工具源（MCP / HTTP 等）调用或连接失败。"""


class CircuitOpenError(ExternalToolError):
    """外部工具源连续崩溃/超时触发熔断保护。"""


__all__ = ["CircuitOpenError", "ExternalToolError"]
