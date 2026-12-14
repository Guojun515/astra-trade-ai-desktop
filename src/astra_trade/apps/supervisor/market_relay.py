"""Supervisor 行情中继。

把 Worker ``/ws/market`` 的聚合行情扇出给桌面端订阅：

- 所有桌面连接的订阅兴趣（sub/unsub）聚合成一路上游订阅，
  Worker 侧再按引用计数映射到 HTX 主题；
- 上游断线自动重连，重连后重发当前兴趣并集；
- 上游断开时向下游广播 ``state`` 事件，桌面端据此显示“数据已过期”。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from typing import Any

import structlog

from astra_trade.apps.supervisor.events import EventHub

logger = structlog.get_logger(__name__)


def interest_keys(message: dict[str, Any]) -> list[tuple[str, str]]:
    """把订阅消息转换为规范化的兴趣键列表。

    Args:
        message: ``{"op", "channel", "symbol"?, "period"?, "symbols"?}``；
            ``tickers`` 频道支持 ``symbols`` 数组（桌面端一次订阅整个列表）。

    Returns:
        ``(兴趣键, 上游消息 JSON)`` 列表；无法识别返回空列表。
    """
    op = str(message.get("op", ""))
    channel = str(message.get("channel", ""))
    period = str(message.get("period", "")).strip()
    if channel == "tickers":
        raw = message.get("symbols")
        symbols = (
            [str(item).strip().upper() for item in raw if str(item).strip()]
            if isinstance(raw, list)
            else []
        )
        single = str(message.get("symbol", "")).strip().upper()
        if not symbols and single:
            symbols = [single]
        return [
            (
                f"tickers:{symbol}",
                json.dumps({"op": op, "channel": "tickers", "symbols": [symbol]}),
            )
            for symbol in symbols
        ]
    symbol = str(message.get("symbol", "")).strip().upper()
    if channel == "kline" and symbol and period:
        key = f"kline:{symbol}:{period}"
        upstream = {"op": op, "channel": "kline", "symbol": symbol, "period": period}
    elif channel in {"depth", "trades"} and symbol:
        key = f"{channel}:{symbol}"
        upstream = {"op": op, "channel": channel, "symbol": symbol}
    else:
        return []
    return [(key, json.dumps(upstream, ensure_ascii=False))]


class MarketRelay:
    """Worker 行情流到桌面端的聚合中继。"""

    def __init__(
        self,
        worker_ws_url: str,
        token: str,
        *,
        queue_size: int = 400,
        reconnect_initial_seconds: float = 1.0,
        reconnect_max_seconds: float = 10.0,
    ) -> None:
        """创建中继。

        Args:
            worker_ws_url: Worker ``/ws/market`` 地址。
            token: 内部访问令牌。
            queue_size: 下游订阅队列容量。
            reconnect_initial_seconds: 重连初始等待。
            reconnect_max_seconds: 重连等待上限。
        """
        self._upstream_url = f"{worker_ws_url}?token={token}"
        self._token = token
        self._market_hub = EventHub(queue_size=queue_size)
        # 兴趣键 -> {下游客户端ID: 1}；非空即需要上游订阅。
        self._interests: dict[str, dict[str, int]] = {}
        # 兴趣键 -> 最近一次发送给上游的操作（避免重连时重复 sub/unsub）。
        self._upstream_sent: dict[str, str] = {}
        self._ws: Any | None = None
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._connected = False
        self._reconnect_initial = reconnect_initial_seconds
        self._reconnect_max = reconnect_max_seconds

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def start(self) -> None:
        """启动上游连接循环（幂等）。"""
        if self._task is not None and not self._task.done():
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run(), name="market-relay")

    async def stop(self) -> None:
        """停止上游连接。"""
        self._stop_event.set()
        if self._ws is not None:
            with contextlib.suppress(Exception):
                await self._ws.close()
            self._ws = None
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        self._connected = False

    @property
    def connected(self) -> bool:
        """上游 Worker 连接是否健康。"""
        return self._connected

    # ------------------------------------------------------------------
    # 下游订阅与兴趣
    # ------------------------------------------------------------------
    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        """注册一个下游桌面订阅队列。"""
        return self._market_hub.subscribe()

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        """移除下游订阅队列。"""
        self._market_hub.unsubscribe(queue)

    async def apply_interest(self, client_id: str, message: Any) -> str | None:
        """登记一个下游客户端的订阅兴趣并同步上游。

        Args:
            client_id: 下游连接唯一 ID。
            message: ``{"op": "sub"|"unsub", "channel": ..., ...}``；
                ``tickers`` 支持 ``symbols`` 数组。

        Returns:
            失败原因；成功返回 ``None``。
        """
        if not isinstance(message, dict):
            return "消息不是 JSON 对象"
        parsed = interest_keys(message)
        if not parsed:
            return f"不支持的订阅: op={message.get('op')} channel={message.get('channel')}"
        op = str(message.get("op", ""))
        for key, upstream_json in parsed:
            if op == "sub":
                holders: dict[str, int] = self._interests.setdefault(key, {})
                holders[client_id] = 1
                await self._sync_upstream(key, upstream_json, "sub")
            else:
                existing = self._interests.get(key)
                if existing is not None:
                    existing.pop(client_id, None)
                    if not existing:
                        self._interests.pop(key, None)
                        await self._sync_upstream(key, upstream_json, "unsub")
        return None

    async def drop_client(self, client_id: str) -> None:
        """下游连接断开：移除其全部兴趣并退订失去引用的主题。"""
        for key in list(self._interests):
            holders = self._interests.get(key)
            if holders is None or client_id not in holders:
                continue
            holders.pop(client_id, None)
            if not holders:
                self._interests.pop(key, None)
                await self._sync_upstream(key, self._upstream_unsub_json(key), "unsub")

    # ------------------------------------------------------------------
    # 上游连接
    # ------------------------------------------------------------------
    async def _run(self) -> None:
        """维护与 Worker 的上游连接，指数退避重连。"""
        import websockets

        backoff = self._reconnect_initial
        while not self._stop_event.is_set():
            try:
                async with websockets.connect(
                    self._upstream_url, proxy=None, open_timeout=2.0, close_timeout=0.5
                ) as ws:
                    self._ws = ws
                    self._set_connected(True)
                    backoff = self._reconnect_initial
                    await self._resend_interests(ws)
                    async for raw in ws:
                        if self._stop_event.is_set():
                            return
                        try:
                            event = json.loads(raw)
                        except (ValueError, TypeError):
                            continue
                        if isinstance(event, dict):
                            await self._market_hub.publish(event)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("market_relay_disconnected", error=str(exc))
            finally:
                self._ws = None
                self._set_connected(False)
            if self._stop_event.is_set():
                return
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, self._reconnect_max)

    async def _resend_interests(self, ws: Any) -> None:
        """重连后按当前兴趣并集重发上游订阅。"""
        for key in self._interests:
            with contextlib.suppress(Exception):
                await ws.send(self._upstream_sub_json(key))

    async def _sync_upstream(self, key: str, upstream_json: str, op: str) -> None:
        """把兴趣变化发给上游；首次出现的订阅也记入重连恢复集。"""
        if self._upstream_sent.get(key) == op:
            return
        self._upstream_sent[key] = op
        ws = self._ws
        if ws is None or not self._connected:
            return
        with contextlib.suppress(Exception):
            await ws.send(upstream_json)

    def _upstream_json(self, key: str, op: str) -> str:
        """按兴趣键构造上游订阅/退订消息。"""
        kind, _, rest = key.partition(":")
        if kind == "tickers":
            return json.dumps({"op": op, "channel": "tickers", "symbols": [rest]})
        if kind == "kline":
            symbol, _, period = rest.partition(":")
            return json.dumps({"op": op, "channel": "kline", "symbol": symbol, "period": period})
        return json.dumps({"op": op, "channel": kind, "symbol": rest})

    def _upstream_sub_json(self, key: str) -> str:
        """按兴趣键构造上游订阅消息。"""
        return self._upstream_json(key, "sub")

    def _upstream_unsub_json(self, key: str) -> str:
        """按兴趣键构造上游退订消息。"""
        return self._upstream_json(key, "unsub")

    def _set_connected(self, connected: bool) -> None:
        """更新连接状态并在变化时广播给下游。"""
        if self._connected == connected:
            return
        self._connected = connected
        with contextlib.suppress(Exception):
            asyncio.get_running_loop().create_task(
                self._market_hub.publish({"channel": "state", "connected": connected})
            )


__all__ = ["MarketRelay", "interest_keys"]
