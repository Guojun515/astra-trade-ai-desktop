"""LLM 模块 API 依赖注入与运行时热重载辅助。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import Any, cast

from fastapi import Request

from astra_trade.backend.infra.http import ServiceUnavailableError


async def reload_agent_from_request(request: Request) -> None:
    """配置变更后尽力通知 ``app.state.agent_runtime`` 重新加载。"""
    with suppress(Exception):
        agent = getattr(request.app.state, "agent_runtime", None)
        if agent is not None and hasattr(agent, "reload"):
            await agent.reload()


async def reload_llm_runtimes_from_request(request: Request) -> None:
    """模型、供应商或任务绑定变更后刷新 Agent 与舆情运行时。"""
    await reload_agent_from_request(request)
    with suppress(Exception):
        intel = getattr(request.app.state, "intel_runtime", None)
        if intel is not None and hasattr(intel, "reload_llm"):
            await intel.reload_llm()


def get_token_summary_loader(request: Request) -> Callable[[], Awaitable[dict[str, Any]]]:
    """读取 Token 聚合查询回调；未注入时返回 503。"""
    cb = getattr(request.app.state, "agent_token_summary", None)
    if not callable(cb):
        raise ServiceUnavailableError("后台服务暂不可用: 未注入 Agent 查询服务")
    return cast(Callable[[], Awaitable[dict[str, Any]]], cb)


def get_model_calls_loader(
    request: Request,
) -> Callable[[str | None, int], Awaitable[list[dict[str, Any]]]]:
    """读取模型调用日志查询回调；未注入时返回 503。"""
    cb = getattr(request.app.state, "agent_model_calls", None)
    if not callable(cb):
        raise ServiceUnavailableError("后台服务暂不可用: 未注入 Agent 查询服务")
    return cast(Callable[[str | None, int], Awaitable[list[dict[str, Any]]]], cb)


__all__ = [
    "get_model_calls_loader",
    "get_token_summary_loader",
    "reload_agent_from_request",
    "reload_llm_runtimes_from_request",
]
