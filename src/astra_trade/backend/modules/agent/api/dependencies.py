"""Agent 模块 API 依赖注入。"""

from __future__ import annotations

from typing import Any

from fastapi import Request

from astra_trade.backend.infra.http import (
    ServiceUnavailableError,
    get_agent_runtime,
    get_optional_agent_runtime,
)
from astra_trade.backend.modules.agent.chat.service import ReportService, build_report_repository


def get_chat_runtime(request: Request) -> Any:
    """读取对话运行时；未注入时返回 503。"""
    runtime = getattr(request.app.state, "chat_runtime", None)
    if runtime is None:
        raise ServiceUnavailableError("对话运行时尚未初始化")
    return runtime


def get_report_repo(request: Request) -> Any:
    """获取或构建绑定当前会话工厂的报告仓储。"""
    repo = getattr(request.app.state, "report_repository", None)
    if repo is not None:
        return repo
    agent_rt = getattr(request.app.state, "agent_runtime", None)
    built = build_report_repository(agent_rt)
    if built is None:
        raise ServiceUnavailableError("后台服务暂不可用: 未注入报告仓储")
    return built


def get_report_service(request: Request) -> ReportService:
    """构造 ``ReportService`` 实例（统一依赖工厂）。"""
    repo = get_report_repo(request)
    agent_rt = getattr(request.app.state, "agent_runtime", None)
    return ReportService(repo, runtime=agent_rt)


__all__ = [
    "get_agent_runtime",
    "get_chat_runtime",
    "get_optional_agent_runtime",
    "get_report_repo",
    "get_report_service",
]
