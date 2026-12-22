"""Agent 工具中心网关路由。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, FastAPI

from astra_trade.backend.infra.context import GatewayContext
from astra_trade.backend.modules.agent.auto import service as _service


def build_tools_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建模块网关路由。"""
    router = APIRouter()
    require_token = ctx.require_token

    @router.get("/api/agent/tools", dependencies=[Depends(require_token)])
    async def list_agent_tools() -> dict[str, Any]:
        """返回 Agent 内置工具目录。

        工具中心由 ``agent`` 模块独占：行情/交易/舆情内置工具全部在进程内注册，
        这里直接读取 Agent 运行时的工具注册表描述。
        """
        return {
            "services": {"agent": "online"},
            "tools": _service.tool_descriptors(ctx.agent_runtime),
        }

    @router.get("/api/tools", dependencies=[Depends(require_token)])
    async def list_tools() -> dict[str, Any]:
        """工具目录统一入口（与 ``/api/agent/tools`` 同源）。"""
        return {
            "services": {"agent": "online"},
            "tools": _service.tool_descriptors(ctx.agent_runtime),
        }

    @router.get("/api/tool-sources", dependencies=[Depends(require_token)])
    async def list_tool_sources() -> list[dict[str, Any]]:
        """工具源清单：当前包含内置工具源，外部工具源按需登记。"""
        return _service.tool_sources(ctx.agent_runtime)

    return router
