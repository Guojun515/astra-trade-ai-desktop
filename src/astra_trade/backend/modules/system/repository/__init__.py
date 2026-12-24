"""Package."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.system.repository.config_change_repository import (
        ConfigChangeLogRepository as ConfigChangeLogRepository,
    )
    from astra_trade.backend.modules.system.repository.system_repository import (
        SystemConfigRepository as SystemConfigRepository,
    )

_EXPORT_MODULES: dict[str, str] = {
    "ConfigChangeLogRepository": (
        "astra_trade.backend.modules.system.repository.config_change_repository"
    ),
    "SystemConfigRepository": "astra_trade.backend.modules.system.repository.system_repository",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "ConfigChangeLogRepository",
    "SystemConfigRepository",
]
