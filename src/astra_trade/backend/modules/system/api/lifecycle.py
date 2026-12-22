"""系统模块 API 路由：后台服务生命周期与状态。"""
# mypy: disable-error-code="no-any-return"

from __future__ import annotations

import asyncio
import os

from fastapi import APIRouter, Depends, FastAPI

from astra_trade.backend.infra.context import GatewayContext
from astra_trade.common.contracts import BackendActionResponse, BackendStatusDTO


def build_lifecycle_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建后台服务状态与启停路由。"""
    router = APIRouter()
    manager = ctx.manager
    require_token = ctx.require_token

    @router.get("/api/status", dependencies=[Depends(require_token)])
    async def status() -> BackendStatusDTO:
        """获取后台服务与各模块运行时状态。"""
        return manager.status()

    @router.post("/api/backend/start", dependencies=[Depends(require_token)])
    async def start_backend() -> BackendActionResponse:
        """启动后台模块运行时与受管任务。"""
        await manager.start_all()
        return BackendActionResponse(status=manager.status(), message="后台服务已启动")

    @router.post("/api/backend/stop", dependencies=[Depends(require_token)])
    async def stop_backend() -> BackendActionResponse:
        """停止后台模块运行时与受管任务。"""
        await manager.stop_all()
        return BackendActionResponse(status=manager.status(), message="后台服务已停止")

    @router.post("/api/backend/restart", dependencies=[Depends(require_token)])
    async def restart_backend() -> BackendActionResponse:
        """重启后台模块运行时与受管任务。"""
        await manager.stop_all()
        await manager.start_all()
        return BackendActionResponse(status=manager.status(), message="后台服务已重启")

    @router.post("/api/shutdown", dependencies=[Depends(require_token)])
    async def shutdown() -> dict[str, str]:
        """停止后台服务并退出进程。"""

        async def _shutdown() -> None:
            await asyncio.sleep(0.3)
            await manager.stop_all()
            os._exit(0)

        app.state.shutdown_task = asyncio.create_task(_shutdown())
        return {"status": "shutting_down"}

    return router
