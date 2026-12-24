"""行情模块 API 路由：行情推送 WebSocket。"""

from __future__ import annotations

import asyncio
import contextlib
import secrets
import uuid

from fastapi import APIRouter, FastAPI, WebSocket, WebSocketDisconnect

from astra_trade.backend.infra.context import GatewayContext


def build_market_ws_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建行情推送 WebSocket 路由。"""
    router = APIRouter()
    market_relay = ctx.market_relay
    expected_token = ctx.expected_token

    @router.websocket("/ws/market")
    async def websocket_market(
        websocket: WebSocket,
        token: str | None = None,
    ) -> None:
        """行情推送流：把行情总线的聚合行情推送给桌面端。

        桌面端发送 ``{"op": "sub"|"unsub", "channel": ..., ...}`` 管理订阅；
        未注入行情中继（无行情总线）时先告知断开状态再关闭连接。
        """
        if not token or not secrets.compare_digest(token, expected_token):
            await websocket.close(code=4401)
            return

        await websocket.accept()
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
                    # 连接已断开；由外层 receive 循环感知并清理。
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

    return router
