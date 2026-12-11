"""Supervisor 行情 WebSocket 订阅。

与 :mod:`status_ws` 相同的守护线程模式：即使连接阶段卡住，
也不会在 Qt 退出时触发 ``QThread: Destroyed while thread is still running``。

在接收推送之外还支持发送订阅消息（sub/unsub）：
Qt 主线程通过 :meth:`MarketWebSocketThread.send_message` 线程安全地投递，
实际发送在后台事件循环完成；断线期间的消息在重连后自动补发。

Note:
    后台线程可能晚于窗口销毁仍在运行。发出信号前必须确认 Qt 对象仍然
    有效（:func:`shiboken6.isValid`），否则会抛
    ``RuntimeError: Signal source has been deleted``；对象销毁后线程直接退出。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import threading
from typing import Any

import shiboken6
from PySide6.QtCore import QObject, Signal


class MarketWebSocketThread(QObject):
    """订阅 Supervisor ``/ws/market``。"""

    event_received = Signal(dict)
    connection_changed = Signal(bool, str)

    def __init__(self, url: str, token: str) -> None:
        """创建订阅器。"""
        super().__init__()
        self._url = url.replace("http://", "ws://", 1).replace("https://", "wss://", 1)
        self._token = token
        self._stop = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._send_queue: asyncio.Queue[dict[str, str]] | None = None
        self._pending: list[dict[str, str]] = []
        self._pending_lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, name="astra-market-ws", daemon=True)

    def start(self) -> None:
        """启动守护线程。"""
        if self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="astra-market-ws", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """请求停止；不阻塞 Qt 退出。"""
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def send_message(self, message: dict[str, str]) -> None:
        """线程安全地投递一条订阅/退订消息。

        连接尚未建立时先缓存，重连后按序补发。
        """
        if self._stop.is_set():
            return
        loop = self._loop
        queue = self._send_queue
        if loop is not None and loop.is_running() and queue is not None:
            try:
                loop.call_soon_threadsafe(queue.put_nowait, message)
                return
            except RuntimeError:
                # 事件循环正在退出，落入本地缓存等待重启。
                pass
        with self._pending_lock:
            self._pending.append(message)

    def _run(self) -> None:  # pragma: no cover - 需要 GUI/网络环境
        """线程入口。"""
        try:
            asyncio.run(self._consume())
        finally:
            # 事件循环已关闭，丢弃残留句柄，避免重启用旧循环投递消息。
            self._loop = None
            self._send_queue = None

    def _is_alive(self) -> bool:
        """信号源是否可用：已请求停止或 Qt 对象被销毁时返回 ``False``。"""
        return not self._stop.is_set() and shiboken6.isValid(self)

    def _emit_event(self, payload: dict[str, Any]) -> None:
        """向主线程投递行情事件；信号源已销毁时静默丢弃。"""
        if not self._is_alive():
            return
        try:
            self.event_received.emit(payload)
        except RuntimeError:
            # 检查与 emit 之间对象被销毁：停止线程，不再继续发送。
            self._stop.set()

    def _emit_connection(self, connected: bool, message: str) -> None:
        """向主线程投递连接状态；信号源已销毁时静默丢弃。"""
        if not self._is_alive():
            return
        try:
            self.connection_changed.emit(connected, message)
        except RuntimeError:
            self._stop.set()

    async def _consume(self) -> None:  # pragma: no cover - 需要 GUI/网络环境
        """连接、接收、发送，并在断线后重连。"""
        import websockets

        loop = asyncio.get_running_loop()
        self._loop = loop
        self._send_queue = asyncio.Queue()
        with self._pending_lock:
            for message in self._pending:
                self._send_queue.put_nowait(message)
            self._pending.clear()

        url = f"{self._url}/ws/market?token={self._token}"
        while self._is_alive():
            try:
                async with websockets.connect(
                    url,
                    proxy=None,
                    open_timeout=1.5,
                    close_timeout=0.5,
                ) as connection:
                    if not self._is_alive():
                        return
                    self._emit_connection(True, "")
                    sender = asyncio.create_task(self._send_loop(connection))
                    try:
                        while self._is_alive():
                            try:
                                raw = await asyncio.wait_for(connection.recv(), timeout=1.0)
                            except TimeoutError:
                                continue
                            payload = json.loads(raw)
                            if isinstance(payload, dict):
                                self._emit_event(payload)
                    finally:
                        sender.cancel()
                        with contextlib.suppress(asyncio.CancelledError):
                            await sender
            except Exception as exc:
                if not self._is_alive():
                    return
                self._emit_connection(False, str(exc))
                for _ in range(10):
                    if not self._is_alive():
                        return
                    await asyncio.sleep(0.5)

    async def _send_loop(self, connection: Any) -> None:  # pragma: no cover - 需要网络环境
        """持续把队列中的订阅消息发给 Supervisor。"""
        queue = self._send_queue
        if queue is None:
            return
        while True:
            message = await queue.get()
            await connection.send(json.dumps(message))


__all__ = ["MarketWebSocketThread"]
