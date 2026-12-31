"""交易模块 API 依赖注入。"""

from __future__ import annotations

from typing import Any

from fastapi import Request

from astra_trade.backend.infra.http import ServiceUnavailableError
from astra_trade.backend.modules.exchange import service as _exchange_service


def get_trading_runtime(request: Request) -> Any:
    """从 ``app.state`` 读取交易运行时；未注入时抛出 503。"""
    runtime = getattr(request.app.state, "worker_runtime", None)
    if runtime is None:
        raise ServiceUnavailableError("后台服务暂不可用: 未注入交易运行时")
    return runtime


def get_manager(request: Request) -> Any:
    """从 ``app.state`` 读取后台运行时管理器。"""
    manager = getattr(request.app.state, "manager", None)
    if manager is None:
        raise ServiceUnavailableError("后台服务暂不可用: 未注入运行时管理器")
    return manager


def get_optional_agent_runtime(request: Request) -> Any:
    """从 ``app.state`` 读取可选 Agent 运行时。"""
    return getattr(request.app.state, "agent_runtime", None)


async def resolve_account_key(account_id: int | None = None) -> str | None:
    """把账户主键解析为运行时键。"""
    return await _exchange_service.account_key(account_id)


__all__ = [
    "get_manager",
    "get_optional_agent_runtime",
    "get_trading_runtime",
    "resolve_account_key",
]
