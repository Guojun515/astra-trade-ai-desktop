"""系统模块 API 路由：状态推送 WebSocket（标准静态 APIRouter）。"""

from __future__ import annotations

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from astra_trade.backend.infra.http import verify_ws_token
from astra_trade.common.utils.ids import new_request_id

router = APIRouter(tags=["system"])


@router.websocket("/ws/status")
async def websocket_status(
    websocket: WebSocket,
    token: str | None = None,
    request_id: str | None = None,
) -> None:
    """推送后台服务状态变化。"""
    if not verify_ws_token(websocket.app.state, token):
        await websocket.close(code=4401)
        return

    manager = getattr(websocket.app.state, "manager", None)
    hub = getattr(websocket.app.state, "hub", None)
    if manager is None or hub is None:
        await websocket.close(code=1011)
        return

    await websocket.accept()
    queue = hub.subscribe()
    try:
        await websocket.send_json(
            {
                "type": "snapshot",
                "request_id": request_id or new_request_id(),
                "status": manager.status().model_dump(),
            }
        )
        while True:
            event = await queue.get()
            await websocket.send_json(event)
    except WebSocketDisconnect:
        pass
    finally:
        hub.unsubscribe(queue)


__all__ = ["router"]
