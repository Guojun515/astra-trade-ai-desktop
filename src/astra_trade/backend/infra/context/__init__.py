"""后台路由共享上下文。

把各模块路由所需的进程内运行时、事件总线与回调集中注入，避免 API 层
再通过 HTTP/ASGI 转发调用其他模块。
"""

from __future__ import annotations

import secrets
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import Header, HTTPException

from astra_trade.backend.infra.events import EventHub
from astra_trade.common.config import Settings
from astra_trade.common.utils.token import TOKEN_HEADER


def _token_dependency(expected: str) -> Any:
    """创建校验内部令牌的 FastAPI 依赖。"""

    async def require_token(
        x_astra_token: str | None = Header(default=None, alias=TOKEN_HEADER),
    ) -> None:
        """校验请求头中的内部访问令牌。"""
        if not x_astra_token or not secrets.compare_digest(x_astra_token, expected):
            raise HTTPException(status_code=401, detail="无效的内部访问令牌")

    return require_token


class GatewayContext:
    """汇总后台路由共享依赖与进程内回调。"""

    def __init__(
        self,
        *,
        settings: Settings,
        manager: Any,
        token: str,
        worker_runtime: Any = None,
        agent_runtime: Any = None,
        intel_runtime: Any = None,
        chat_runtime: Any = None,
        hub: EventHub,
        market_relay: Any = None,
        prompt_provider: Any = None,
        agent_token_summary: Callable[[], Awaitable[dict[str, Any]]] | None = None,
        agent_model_calls: Callable[[str | None, int], Awaitable[list[dict[str, Any]]]]
        | None = None,
        market_history_pruner: Callable[[int], Awaitable[int]] | None = None,
        worker_cleanup: Callable[[bool], Awaitable[dict[str, Any]]] | None = None,
        set_kline_session_mode: Callable[[str], None] | None = None,
        reset_agent_scanner_cache: Callable[[], None] | None = None,
        test_exchange: Callable[[str | None], Awaitable[Any]] | None = None,
        list_leverage: Callable[[str | None, bool], Awaitable[Any]] | None = None,
        save_leverage: Callable[[str | None, dict[str, Any]], Awaitable[Any]] | None = None,
        sync_leverage: Callable[[str | None, dict[str, Any]], Awaitable[Any]] | None = None,
    ) -> None:
        """保存路由共享依赖并创建令牌依赖。"""
        self.settings = settings
        self.manager = manager
        self.token = token
        self.expected_token = token
        self.require_token = _token_dependency(token)
        self.worker_runtime = worker_runtime
        self.agent_runtime = agent_runtime
        self.intel_runtime = intel_runtime
        self.chat_runtime = chat_runtime
        self.hub = hub
        self.market_relay = market_relay
        self.prompt_provider = prompt_provider
        self.agent_token_summary = agent_token_summary
        self.agent_model_calls = agent_model_calls
        self.market_history_pruner = market_history_pruner
        self.worker_cleanup = worker_cleanup
        self.set_kline_session_mode = set_kline_session_mode
        self.reset_agent_scanner_cache = reset_agent_scanner_cache
        self.test_exchange = test_exchange
        self.list_leverage = list_leverage
        self.save_leverage = save_leverage
        self.sync_leverage = sync_leverage


__all__ = ["GatewayContext"]
