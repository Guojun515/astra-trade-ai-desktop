"""系统模块 API 依赖注入。"""

from __future__ import annotations

from typing import Any

from fastapi import Request

from astra_trade.backend.infra.http import ServiceUnavailableError


def get_manager(request: Request) -> Any:
    """从 ``app.state`` 读取后台运行时管理器。"""
    manager = getattr(request.app.state, "manager", None)
    if manager is None:
        raise ServiceUnavailableError("后台服务暂不可用: 未注入运行时管理器")
    return manager


__all__ = ["get_manager"]
