"""桌面端对话模式 WebSocket 流式订阅器。

沿用 ``status_ws.py`` 的守护线程 + ``shiboken6.isValid`` 安全投递模式，
避免 Qt 退出时 ``QThread: Destroyed while thread is still running``。
"""

from __future__ import annotations

import asyncio
import json
import threading
from typing import Any

import shiboken6
from PySide6.QtCore import QObject, Signal


class ChatWebSocketThread(QObject):
    """订阅后台服务 ``/ws/chat?session_id=...&token=...``。"""

    event_received = Signal(dict)
    connection_changed = Signal(bool, str)

    def __init__(self, url: str, token: str, session_id: str = "") -> None:
        """创建对话流订阅器。"""
        super().__init__()
        self._url = url.replace("http://", "ws://", 1).replace("https://", "wss://", 1).rstrip("/")
        self._token = token
        self._session_id = session_id
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run,
            name="astra-chat-ws",
            daemon=True,
        )

    def set_session(self, session_id: str) -> None:
        """切换监听会话（重启守护线程连接到新 ``session_id``）。"""
        if session_id == self._session_id and self._thread.is_alive():
            return
        self.stop()
        self._session_id = session_id
        if session_id:
            self.start()

    def start(self) -> None:
        """启动守护线程。"""
        if not self._session_id:
            return
        if not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._run,
                name="astra-chat-ws",
                daemon=True,
            )
            self._thread.start()

    def stop(self) -> None:
        """请求停止；不阻塞 Qt 退出。"""
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _run(self) -> None:  # pragma: no cover - 需要 GUI/网络环境
        asyncio.run(self._consume())

    def _is_alive(self) -> bool:
        return not self._stop.is_set() and shiboken6.isValid(self)

    def _emit_event(self, payload: dict[str, Any]) -> None:
        if not self._is_alive():
            return
        try:
            self.event_received.emit(payload)
        except RuntimeError:
            self._stop.set()

    def _emit_connection(self, connected: bool, message: str) -> None:
        if not self._is_alive():
            return
        try:
            self.connection_changed.emit(connected, message)
        except RuntimeError:
            self._stop.set()

    async def _consume(self) -> None:  # pragma: no cover - 需要 GUI/网络环境
        session_id = self._session_id
        url = f"{self._url}/ws/chat?session_id={session_id}&token={self._token}"
        while self._is_alive() and self._session_id == session_id:
            try:
                import websockets

                async with websockets.connect(
                    url,
                    proxy=None,
                    open_timeout=1.5,
                    close_timeout=0.5,
                ) as connection:
                    if not self._is_alive():
                        return
                    self._emit_connection(True, "")
                    while self._is_alive() and self._session_id == session_id:
                        try:
                            raw = await asyncio.wait_for(connection.recv(), timeout=1.0)
                        except TimeoutError:
                            continue
                        payload = json.loads(raw)
                        if isinstance(payload, dict):
                            self._emit_event(payload)
            except Exception as exc:
                if not self._is_alive() or self._session_id != session_id:
                    return
                self._emit_connection(False, str(exc))
                for _ in range(10):
                    if not self._is_alive() or self._session_id != session_id:
                        return
                    await asyncio.sleep(0.5)


__all__ = ["ChatWebSocketThread"]
