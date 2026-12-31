"""行情模块 API 路由公共工具门面。"""

from __future__ import annotations

from .runtime import get_worker_runtime as get_worker_runtime
from .runtime import require_runtime as require_runtime

__all__ = [
    "get_worker_runtime",
    "require_runtime",
]
