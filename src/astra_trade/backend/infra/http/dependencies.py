"""跨模块复用的 FastAPI 公共依赖注入函数（单一真相源）。"""

from __future__ import annotations

from typing import Any

from fastapi import Request

from astra_trade.backend.infra.http.errors import ServiceUnavailableError
from astra_trade.common.config import Settings, get_settings


def get_app_settings(request: Request) -> Settings:
    """从 ``app.state`` 读取应用配置，缺失时回退至默认单例。"""
    settings = getattr(request.app.state, "settings", None)
    return settings if isinstance(settings, Settings) else get_settings()


def get_manager(request: Request) -> Any:
    """从 ``app.state`` 读取后台运行时管理器；未注入时抛出 503。"""
    manager = getattr(request.app.state, "manager", None)
    if manager is None:
        raise ServiceUnavailableError("后台服务暂不可用: 未注入运行时管理器")
    return manager


def get_agent_runtime(request: Request) -> Any:
    """从 ``app.state`` 读取必填 Agent 运行时；未注入时抛出 503。"""
    runtime = getattr(request.app.state, "agent_runtime", None)
    if runtime is None:
        raise ServiceUnavailableError("后台服务暂不可用: 未注入 Agent 运行时")
    return runtime


def get_optional_agent_runtime(request: Request) -> Any:
    """从 ``app.state`` 读取可选 Agent 运行时。"""
    return getattr(request.app.state, "agent_runtime", None)


def get_trading_runtime(request: Request) -> Any:
    """从 ``app.state`` 读取必填交易运行时；未注入时抛出 503。"""
    runtime = getattr(request.app.state, "worker_runtime", None)
    if runtime is None:
        raise ServiceUnavailableError("后台服务暂不可用: 未注入交易运行时")
    return runtime


__all__ = [
    "get_agent_runtime",
    "get_app_settings",
    "get_manager",
    "get_optional_agent_runtime",
    "get_trading_runtime",
]
