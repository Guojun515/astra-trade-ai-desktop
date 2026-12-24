"""Module entity exports."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.intel.models.entity.intel import IntelFetchLog as IntelFetchLog
    from astra_trade.backend.modules.intel.models.entity.intel import (
        IntelSentimentItem as IntelSentimentItem,
    )
    from astra_trade.backend.modules.intel.models.entity.intel import (
        IntelSentimentMetric as IntelSentimentMetric,
    )
    from astra_trade.backend.modules.intel.models.entity.intel import (
        IntelSentimentSnapshot as IntelSentimentSnapshot,
    )
    from astra_trade.backend.modules.intel.models.entity.intel import (
        IntelTriggerLog as IntelTriggerLog,
    )
    from astra_trade.backend.modules.intel.models.entity.sentiment import (
        SentimentSource as SentimentSource,
    )

_EXPORT_MODULES: dict[str, str] = {
    "IntelFetchLog": "astra_trade.backend.modules.intel.models.entity.intel",
    "IntelSentimentItem": "astra_trade.backend.modules.intel.models.entity.intel",
    "IntelSentimentMetric": "astra_trade.backend.modules.intel.models.entity.intel",
    "IntelSentimentSnapshot": "astra_trade.backend.modules.intel.models.entity.intel",
    "IntelTriggerLog": "astra_trade.backend.modules.intel.models.entity.intel",
    "SentimentSource": "astra_trade.backend.modules.intel.models.entity.sentiment",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "IntelFetchLog",
    "IntelSentimentItem",
    "IntelSentimentMetric",
    "IntelSentimentSnapshot",
    "IntelTriggerLog",
    "SentimentSource",
]
