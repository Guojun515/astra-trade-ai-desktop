"""系统模块 API 路由：后台服务状态与进程管理。"""
# mypy: disable-error-code="no-any-return"

from __future__ import annotations

import asyncio
import os

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query

from astra_trade.backend.infra.context import GatewayContext
from astra_trade.common.contracts import ProcessActionResponse, SupervisorStatusDTO


def build_processes_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建后台服务状态与进程管理路由。"""
    router = APIRouter()
    manager = ctx.manager
    require_token = ctx.require_token

    @router.get("/api/status", dependencies=[Depends(require_token)])
    async def status() -> SupervisorStatusDTO:
        """获取 Supervisor 与所有子进程状态。"""
        return manager.snapshot()

    @router.post(
        "/api/processes/{name}/start",
        dependencies=[Depends(require_token)],
    )
    async def start_process(name: str) -> ProcessActionResponse:
        """启动指定子进程。

        Args:
            name: 进程名称。

        Returns:
            启动后的进程状态与提示信息。
        """
        try:
            await manager.start(name)
            process = manager.get_status(name)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return ProcessActionResponse(process=process, message=f"进程 {name} 已启动")

    @router.post(
        "/api/processes/{name}/stop",
        dependencies=[Depends(require_token)],
    )
    async def stop_process(name: str) -> ProcessActionResponse:
        """停止指定子进程。

        Args:
            name: 进程名称。

        Returns:
            停止后的进程状态与提示信息。
        """
        try:
            await manager.stop(name)
            process = manager.get_status(name)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return ProcessActionResponse(process=process, message=f"进程 {name} 已停止")

    @router.post(
        "/api/processes/{name}/restart",
        dependencies=[Depends(require_token)],
    )
    async def restart_process(name: str) -> ProcessActionResponse:
        """重启指定子进程。

        Args:
            name: 进程名称。

        Returns:
            重启后的进程状态与提示信息。
        """
        try:
            await manager.restart(name)
            process = manager.get_status(name)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return ProcessActionResponse(process=process, message=f"进程 {name} 已重启")

    @router.get(
        "/api/processes/{name}/logs",
        dependencies=[Depends(require_token)],
    )
    async def process_logs(
        name: str,
        lines: int = Query(default=200, ge=1, le=5000),
    ) -> dict[str, str]:
        """读取指定子进程日志尾部。

        Args:
            name: 进程名称。
            lines: 读取行数，范围 1..5000。

        Returns:
            包含进程名称与日志内容的字典。
        """
        try:
            content = manager.tail_log(name, lines=lines)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"name": name, "content": content}

    @router.post("/api/shutdown", dependencies=[Depends(require_token)])
    async def shutdown() -> dict[str, str]:
        """停止全部子进程并退出 Supervisor。"""

        async def _shutdown() -> None:
            await asyncio.sleep(0.3)
            await manager.stop_all()
            os._exit(0)

        app.state.shutdown_task = asyncio.create_task(_shutdown())
        return {"status": "shutting_down"}

    return router
