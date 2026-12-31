"""Agent 模块 API 依赖注入。"""

from __future__ import annotations

from typing import Any

from fastapi import Request

from astra_trade.backend.infra.http import ServiceUnavailableError


def get_agent_runtime(request: Request) -> Any:
    """读取必填 Agent 运行时；未注入时返回 503。"""
    runtime = getattr(request.app.state, "agent_runtime", None)
    if runtime is None:
        raise ServiceUnavailableError("后台服务暂不可用: 未注入 Agent 运行时")
    return runtime


def get_optional_agent_runtime(request: Request) -> Any:
    """读取可选 Agent 运行时。"""
    return getattr(request.app.state, "agent_runtime", None)


def get_chat_runtime(request: Request) -> Any:
    """读取对话运行时；未注入时返回 503。"""
    runtime = getattr(request.app.state, "chat_runtime", None)
    if runtime is None:
        raise ServiceUnavailableError("对话运行时尚未初始化")
    return runtime


__all__ = ["get_agent_runtime", "get_chat_runtime", "get_optional_agent_runtime"]
