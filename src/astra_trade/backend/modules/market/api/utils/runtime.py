"""行情路由依赖注入辅助。"""

from __future__ import annotations

from typing import Any

from fastapi import Request

from astra_trade.backend.infra.http import ServiceUnavailableError


def get_worker_runtime(request: Request) -> Any:
    """从 ``app.state`` 读取交易运行时（提供行情源与缓存）；未注入时返回 503。"""
    runtime = getattr(request.app.state, "worker_runtime", None)
    if runtime is None:
        raise ServiceUnavailableError("后台服务暂不可用: 未注入交易运行时")
    return runtime


def require_runtime(ctx: Any) -> Any:
    """兼容旧调用：从上下文对象读取交易运行时；未注入时抛出 503。"""
    runtime = getattr(ctx, "worker_runtime", None)
    if runtime is None:
        raise ServiceUnavailableError("后台服务暂不可用: 未注入交易运行时")
    return runtime


__all__ = ["get_worker_runtime", "require_runtime"]
