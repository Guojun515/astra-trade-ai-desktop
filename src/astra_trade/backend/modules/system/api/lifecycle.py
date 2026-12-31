"""系统模块 API 路由：后台服务生命周期与状态。"""

from __future__ import annotations

import asyncio
import os
from typing import Any

from fastapi import APIRouter, Depends, Request

from astra_trade.backend.infra.http import require_auth
from astra_trade.backend.modules.system.api.dependencies import get_manager
from astra_trade.backend.modules.system.models.dto import ShutdownResponse
from astra_trade.common.contracts import BackendActionResponse, BackendStatusDTO

router = APIRouter(tags=["system"], dependencies=[Depends(require_auth)])


@router.get("/api/status", response_model=BackendStatusDTO)
async def status(manager: Any = Depends(get_manager)) -> BackendStatusDTO:
    """获取后台服务与各模块运行时状态。"""
    return BackendStatusDTO.model_validate(manager.status())


@router.post("/api/backend/start", response_model=BackendActionResponse)
async def start_backend(manager: Any = Depends(get_manager)) -> BackendActionResponse:
    """启动后台模块运行时与受管任务。"""
    await manager.start_all()
    return BackendActionResponse(status=manager.status(), message="后台服务已启动")


@router.post("/api/backend/stop", response_model=BackendActionResponse)
async def stop_backend(manager: Any = Depends(get_manager)) -> BackendActionResponse:
    """停止后台模块运行时与受管任务。"""
    await manager.stop_all()
    return BackendActionResponse(status=manager.status(), message="后台服务已停止")


@router.post("/api/backend/restart", response_model=BackendActionResponse)
async def restart_backend(manager: Any = Depends(get_manager)) -> BackendActionResponse:
    """重启后台模块运行时与受管任务。"""
    await manager.stop_all()
    await manager.start_all()
    return BackendActionResponse(status=manager.status(), message="后台服务已重启")


@router.post("/api/shutdown", response_model=ShutdownResponse)
async def shutdown(
    request: Request,
    manager: Any = Depends(get_manager),
) -> ShutdownResponse:
    """停止后台服务并退出进程。"""

    async def _shutdown() -> None:
        await asyncio.sleep(0.3)
        await manager.stop_all()
        os._exit(0)

    request.app.state.shutdown_task = asyncio.create_task(_shutdown())
    return ShutdownResponse(status="shutting_down")


__all__ = ["router"]
