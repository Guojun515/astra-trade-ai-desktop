"""行情模块 API 路由：行情推送 WebSocket（标准静态 APIRouter）。"""

from __future__ import annotations

import asyncio
import contextlib
import uuid

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from astra_trade.backend.infra.http import verify_ws_token

router = APIRouter(tags=["market"])


@router.websocket("/ws/market")
async def websocket_market(
    websocket: WebSocket,
    token: str | None = None,
) -> None:
    """行情推送流：把行情总线的聚合行情推送给桌面端。"""
    if not verify_ws_token(websocket.app.state, token):
        await websocket.close(code=4401)
        return

    await websocket.accept()
    market_relay = getattr(websocket.app.state, "market_relay", None)
    if market_relay is None:
        await websocket.send_json({"channel": "state", "connected": False})
        await websocket.close()
        return

    client_id = uuid.uuid4().hex
    queue = market_relay.subscribe()

    async def pump() -> None:
        """把中继事件转发到这条连接。"""
        while True:
            event = await queue.get()
            try:
                await websocket.send_json(event)
            except Exception:
                return

    pump_task = asyncio.create_task(pump())
    try:
        await websocket.send_json({"channel": "state", "connected": market_relay.connected})
        while True:
            try:
                message = await websocket.receive_json()
            except ValueError:
                await websocket.send_json({"channel": "error", "message": "消息不是 JSON 对象"})
                continue
            failure = await market_relay.apply_interest(client_id, message)
            if failure is not None:
                await websocket.send_json({"channel": "error", "message": failure})
    except WebSocketDisconnect:
        pass
    finally:
        pump_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await pump_task
        await market_relay.drop_client(client_id)
        market_relay.unsubscribe(queue)


__all__ = ["router"]
