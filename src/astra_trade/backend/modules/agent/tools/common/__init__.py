"""Agent 工具定义、描述指纹、SSRF 防护与注册表包。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.agent.tools.common.definition import (
        ToolDefinition as ToolDefinition,
    )
    from astra_trade.backend.modules.agent.tools.common.definition import ToolError as ToolError
    from astra_trade.backend.modules.agent.tools.common.definition import ToolHandler as ToolHandler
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

_EXPORT_MODULES: dict[str, str] = {
    "ResolverFunc": "astra_trade.backend.modules.agent.tools.common.ssrf",
    "SsrfBlockedError": "astra_trade.backend.modules.agent.tools.common.ssrf",
    "ToolDefinition": "astra_trade.backend.modules.agent.tools.common.definition",
    "ToolError": "astra_trade.backend.modules.agent.tools.common.definition",
    "ToolHandler": "astra_trade.backend.modules.agent.tools.common.definition",
    "ToolRegistry": "astra_trade.backend.modules.agent.tools.common.registry",
    "ValidatedUrl": "astra_trade.backend.modules.agent.tools.common.ssrf",
    "validate_url": "astra_trade.backend.modules.agent.tools.common.ssrf",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "ResolverFunc",
    "SsrfBlockedError",
    "ToolDefinition",
    "ToolError",
    "ToolHandler",
    "ToolRegistry",
    "ValidatedUrl",
    "validate_url",
]
