"""舆情后台任务包。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.intel.job.retention import (
        RetentionCleanupResult as RetentionCleanupResult,
    )
    from astra_trade.backend.modules.intel.job.retention import (
        cleanup_intel_data as cleanup_intel_data,
    )
    from astra_trade.backend.modules.intel.job.scheduler import IntelScheduler as IntelScheduler

_EXPORT_MODULES: dict[str, str] = {
    "IntelScheduler": "astra_trade.backend.modules.intel.job.scheduler",
    "RetentionCleanupResult": "astra_trade.backend.modules.intel.job.retention",
    "cleanup_intel_data": "astra_trade.backend.modules.intel.job.retention",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "IntelScheduler",
    "RetentionCleanupResult",
    "cleanup_intel_data",
]
