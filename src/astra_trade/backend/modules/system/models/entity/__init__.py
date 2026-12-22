"""Module entity exports."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.system.models.entity.config_change import (
        ConfigChangeLog as ConfigChangeLog,
    )
    from astra_trade.backend.modules.system.models.entity.sys import SysConfig as SysConfig

_EXPORT_MODULES: dict[str, str] = {
    "ConfigChangeLog": "astra_trade.backend.modules.system.models.entity.config_change",
    "SysConfig": "astra_trade.backend.modules.system.models.entity.sys",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "ConfigChangeLog",
    "SysConfig",
]
