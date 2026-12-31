"""交易所模块 API 依赖注入与运行时重载辅助。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import Any, cast

from fastapi import Request

from astra_trade.backend.infra.http import ServiceUnavailableError
from astra_trade.common.config import Settings, get_settings


def get_app_settings(request: Request) -> Settings:
    """从 ``app.state`` 读取应用配置，缺失时回退默认单例。"""
    settings = getattr(request.app.state, "settings", None)
    return settings if isinstance(settings, Settings) else get_settings()


async def reload_worker_from_request(request: Request) -> None:
    """配置变更后尽力通知交易与 Agent 运行时重载。"""
    with suppress(Exception):
        worker = getattr(request.app.state, "worker_runtime", None)
        if worker is not None and hasattr(worker, "reload"):
            await worker.reload()
    with suppress(Exception):
        agent = getattr(request.app.state, "agent_runtime", None)
        if agent is not None and hasattr(agent, "reload"):
            await agent.reload()


def get_test_exchange_cb(request: Request) -> Callable[[str | None], Awaitable[Any]]:
    """读取交易所连接测试回调；未注入时返回 503。"""
    cb = getattr(request.app.state, "test_exchange", None)
    if not callable(cb):
        raise ServiceUnavailableError("后台服务暂不可用: 未注入交易所测试回调")
    return cast(Callable[[str | None], Awaitable[Any]], cb)


def get_list_leverage_cb(request: Request) -> Callable[[str | None, bool], Awaitable[Any]]:
    """读取杠杆查询回调；未注入时返回 503。"""
    cb = getattr(request.app.state, "list_leverage", None)
    if not callable(cb):
        raise ServiceUnavailableError("后台服务暂不可用: 未注入杠杆查询回调")
    return cast(Callable[[str | None, bool], Awaitable[Any]], cb)


def get_save_leverage_cb(
    request: Request,
) -> Callable[[str | None, dict[str, Any]], Awaitable[Any]]:
    """读取杠杆保存回调；未注入时返回 503。"""
    cb = getattr(request.app.state, "save_leverage", None)
    if not callable(cb):
        raise ServiceUnavailableError("后台服务暂不可用: 未注入杠杆保存回调")
    return cast(Callable[[str | None, dict[str, Any]], Awaitable[Any]], cb)


def get_sync_leverage_cb(
    request: Request,
) -> Callable[[str | None, dict[str, Any]], Awaitable[Any]]:
    """读取杠杆下发同步回调；未注入时返回 503。"""
    cb = getattr(request.app.state, "sync_leverage", None)
    if not callable(cb):
        raise ServiceUnavailableError("后台服务暂不可用: 未注入杠杆同步回调")
    return cast(Callable[[str | None, dict[str, Any]], Awaitable[Any]], cb)


__all__ = [
    "get_app_settings",
    "get_list_leverage_cb",
    "get_save_leverage_cb",
    "get_sync_leverage_cb",
    "get_test_exchange_cb",
    "reload_worker_from_request",
]
