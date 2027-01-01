"""舆情模块 API 依赖注入。"""

from __future__ import annotations

from typing import Any

from fastapi import Request


def get_intel_runtime(request: Request) -> Any:
    """从 ``app.state`` 读取可选的舆情运行时（未启用时返回 ``None`` 以便优雅降级）。"""
    return getattr(request.app.state, "intel_runtime", None)


__all__ = ["get_intel_runtime"]
