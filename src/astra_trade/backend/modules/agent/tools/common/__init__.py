"""Agent 工具定义、描述指纹、命名空间、截断、SSRF 防护与注册表包门面。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.agent.tools.common.definition import (
        ToolDefinition as ToolDefinition,
    )
    from astra_trade.backend.modules.agent.tools.common.definition import ToolError as ToolError
    from astra_trade.backend.modules.agent.tools.common.definition import ToolHandler as ToolHandler
    from astra_trade.backend.modules.agent.tools.common.definition import ToolResult as ToolResult
    from astra_trade.backend.modules.agent.tools.common.definition import (
        ToolRiskLevel as ToolRiskLevel,
    )
    from astra_trade.backend.modules.agent.tools.common.definition import (
        risk_level_allowed as risk_level_allowed,
    )
    from astra_trade.backend.modules.agent.tools.common.errors import (
        CircuitOpenError as CircuitOpenError,
    )
    from astra_trade.backend.modules.agent.tools.common.errors import (
        ExternalToolError as ExternalToolError,
    )
    from astra_trade.backend.modules.agent.tools.common.namespace import (
        external_tool_name as external_tool_name,
    )
    from astra_trade.backend.modules.agent.tools.common.registry import ToolRegistry as ToolRegistry
    from astra_trade.backend.modules.agent.tools.common.ssrf import (
        ResolverFunc as ResolverFunc,
    )
    from astra_trade.backend.modules.agent.tools.common.ssrf import (
        SsrfBlockedError as SsrfBlockedError,
    )
    from astra_trade.backend.modules.agent.tools.common.ssrf import (
        ValidatedUrl as ValidatedUrl,
    )
    from astra_trade.backend.modules.agent.tools.common.ssrf import (
        validate_url as validate_url,
    )
    from astra_trade.backend.modules.agent.tools.common.truncate import (
        truncate_tool_payload as truncate_tool_payload,
    )

_EXPORT_MODULES: dict[str, str] = {
    "CircuitOpenError": "astra_trade.backend.modules.agent.tools.common.errors",
    "ExternalToolError": "astra_trade.backend.modules.agent.tools.common.errors",
    "ResolverFunc": "astra_trade.backend.modules.agent.tools.common.ssrf",
    "SsrfBlockedError": "astra_trade.backend.modules.agent.tools.common.ssrf",
    "ToolDefinition": "astra_trade.backend.modules.agent.tools.common.definition",
    "ToolError": "astra_trade.backend.modules.agent.tools.common.definition",
    "ToolHandler": "astra_trade.backend.modules.agent.tools.common.definition",
    "ToolRegistry": "astra_trade.backend.modules.agent.tools.common.registry",
    "ToolResult": "astra_trade.backend.modules.agent.tools.common.definition",
    "ToolRiskLevel": "astra_trade.backend.modules.agent.tools.common.definition",
    "ValidatedUrl": "astra_trade.backend.modules.agent.tools.common.ssrf",
    "external_tool_name": "astra_trade.backend.modules.agent.tools.common.namespace",
    "risk_level_allowed": "astra_trade.backend.modules.agent.tools.common.definition",
    "truncate_tool_payload": "astra_trade.backend.modules.agent.tools.common.truncate",
    "validate_url": "astra_trade.backend.modules.agent.tools.common.ssrf",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "CircuitOpenError",
    "ExternalToolError",
    "ResolverFunc",
    "SsrfBlockedError",
    "ToolDefinition",
    "ToolError",
    "ToolHandler",
    "ToolRegistry",
    "ToolResult",
    "ToolRiskLevel",
    "ValidatedUrl",
    "external_tool_name",
    "risk_level_allowed",
    "truncate_tool_payload",
    "validate_url",
]
