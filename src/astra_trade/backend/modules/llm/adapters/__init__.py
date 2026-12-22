"""Package."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.llm.adapters.base import LlmClient as LlmClient
    from astra_trade.backend.modules.llm.adapters.factory import (
        UnsupportedProviderError as UnsupportedProviderError,
    )
    from astra_trade.backend.modules.llm.adapters.factory import (
        create_llm_client as create_llm_client,
    )

_EXPORT_MODULES: dict[str, str] = {
    "LlmClient": "astra_trade.backend.modules.llm.adapters.base",
    "UnsupportedProviderError": "astra_trade.backend.modules.llm.adapters.factory",
    "create_llm_client": "astra_trade.backend.modules.llm.adapters.factory",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "LlmClient",
    "UnsupportedProviderError",
    "create_llm_client",
]
