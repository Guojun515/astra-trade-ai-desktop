"""Supervisor WebSocket 客户端。

用于接收进程状态、持仓、订单、通知等实时推送。
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import websockets


async def stream_status(base_url: str, token: str) -> AsyncIterator[dict[str, Any]]:
    """连接 Supervisor，持续产出状态事件。

    Args:
        base_url: HTTP 根地址，例如 ``http://127.0.0.1:8765``。
        token: 内部访问令牌。

    Yields:
        每条 Supervisor 状态事件。
    """
    ws_url = base_url.replace("http://", "ws://", 1) + f"/ws/status?token={token}"
    async with websockets.connect(ws_url, proxy=None) as connection:
        async for raw in connection:
            payload = json.loads(raw)
            if isinstance(payload, dict):
                yield payload
