"""工具服务包。

导出进程内工具服务门面，具体实现位于子模块中。
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.agent.tools.service.ext_source_service import (
        ExternalToolSourceService as ExternalToolSourceService,
    )
    from astra_trade.backend.modules.agent.tools.service.source_service import (
        ToolSourceService as ToolSourceService,
    )
    from astra_trade.backend.modules.agent.tools.service.tool_service import (
        ToolService as ToolService,
    )

_EXPORT_MODULES: dict[str, str] = {
    "ExternalToolSourceService": (
        "astra_trade.backend.modules.agent.tools.service.ext_source_service"
    ),
    "ToolService": "astra_trade.backend.modules.agent.tools.service.tool_service",
    "ToolSourceService": ("astra_trade.backend.modules.agent.tools.service.source_service"),
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "ExternalToolSourceService",
    "ToolService",
    "ToolSourceService",
]
