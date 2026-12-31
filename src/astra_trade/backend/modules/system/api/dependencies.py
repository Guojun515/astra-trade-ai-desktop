"""系统模块 API 依赖注入。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import Request

from astra_trade.backend.infra.http import ServiceUnavailableError
from astra_trade.common.config import Settings, get_settings


def get_manager(request: Request) -> Any:
    """从 ``app.state`` 读取后台运行时管理器。"""
    manager = getattr(request.app.state, "manager", None)
    if manager is None:
        raise ServiceUnavailableError("后台服务暂不可用: 未注入运行时管理器")
    return manager


def get_app_settings(request: Request) -> Settings:
    """从 ``app.state`` 读取应用配置，缺失时回退至默认单例。"""
    settings = getattr(request.app.state, "settings", None)
    return settings if isinstance(settings, Settings) else get_settings()


def get_worker_cleanup(request: Request) -> Callable[[bool], Awaitable[dict[str, Any]]] | None:
    """读取可选的交易运行时内存清理回调。"""
    cb = getattr(request.app.state, "worker_cleanup", None)
    return cb if callable(cb) else None


def get_market_history_pruner(request: Request) -> Callable[[int], Awaitable[int]] | None:
    """读取可选的行情历史 K 线裁剪回调。"""
    cb = getattr(request.app.state, "market_history_pruner", None)
    return cb if callable(cb) else None


def get_kline_mode_setter(request: Request) -> Callable[[str], None] | None:
    """读取可选的 K 线时区基准同步回调。"""
    cb = getattr(request.app.state, "set_kline_session_mode", None)
    return cb if callable(cb) else None


def get_scanner_cache_resetter(request: Request) -> Callable[[], None] | None:
    """读取可选的扫描器缓存重置回调。"""
    cb = getattr(request.app.state, "reset_agent_scanner_cache", None)
    return cb if callable(cb) else None


__all__ = [
    "get_app_settings",
    "get_kline_mode_setter",
    "get_manager",
    "get_market_history_pruner",
    "get_scanner_cache_resetter",
    "get_worker_cleanup",
]
