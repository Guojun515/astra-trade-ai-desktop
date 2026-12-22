"""系统模块 API 路由：状态推送 WebSocket。"""

from __future__ import annotations

import secrets

from fastapi import APIRouter, FastAPI, WebSocket, WebSocketDisconnect

from astra_trade.backend.infra.context import GatewayContext
from astra_trade.common.utils.ids import new_request_id


def build_status_ws_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建状态推送 WebSocket 路由。"""
    router = APIRouter()
    manager = ctx.manager
    hub = ctx.hub
    expected_token = ctx.expected_token

    @router.websocket("/ws/status")
    async def websocket_status(
        websocket: WebSocket,
        token: str | None = None,
        request_id: str | None = None,
    ) -> None:
        """推送 Supervisor 状态变化。"""
        if not token or not secrets.compare_digest(token, expected_token):
            # 令牌不匹配时直接关闭连接。
            await websocket.close(code=4401)
            return

        await websocket.accept()
        queue = hub.subscribe()
        try:
            # 连接建立后先发送一次完整快照，后续只推送增量事件。
            await websocket.send_json(
                {
                    "type": "snapshot",
                    "request_id": request_id or new_request_id(),
                    "status": manager.snapshot().model_dump(),
                }
            )
            while True:
                event = await queue.get()
                await websocket.send_json(event)
        except WebSocketDisconnect:
            pass
        finally:
            hub.unsubscribe(queue)

    return router
