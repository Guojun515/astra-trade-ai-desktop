"""Supervisor WebSocket 后台订阅。

使用守护线程而不是 QThread：即使连接阶段卡住，也不会在 Qt 退出时
触发 ``QThread: Destroyed while thread is still running``。

Note:
    后台线程可能晚于窗口销毁仍在运行。发出信号前必须确认 Qt 对象仍然
    有效（:func:`shiboken6.isValid`），否则会抛
    ``RuntimeError: Signal source has been deleted``；对象销毁后线程直接退出。
"""

from __future__ import annotations

import asyncio
import json
import threading
from typing import Any

import shiboken6
from PySide6.QtCore import QObject, Signal


class StatusWebSocketThread(QObject):
    """订阅 Supervisor ``/ws/status``。"""

    event_received = Signal(dict)
    connection_changed = Signal(bool, str)

    def __init__(self, url: str, token: str) -> None:
        """创建订阅器。"""
        super().__init__()
        self._url = url.replace("http://", "ws://", 1).replace("https://", "wss://", 1)
        self._token = token
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run,
            name="astra-status-ws",
            daemon=True,
        )

    def start(self) -> None:
        """启动守护线程。"""
        if not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._run,
                name="astra-status-ws",
                daemon=True,
            )
            self._thread.start()

    def stop(self) -> None:
        """请求停止；不阻塞 Qt 退出。"""
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _run(self) -> None:  # pragma: no cover - 需要 GUI/网络环境
        """线程入口。"""
        asyncio.run(self._consume())

    def _is_alive(self) -> bool:
        """信号源是否可用：已请求停止或 Qt 对象被销毁时返回 ``False``。"""
        return not self._stop.is_set() and shiboken6.isValid(self)

    def _emit_event(self, payload: dict[str, Any]) -> None:
        """向主线程投递状态事件；信号源已销毁时静默丢弃。"""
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
        """连接、接收并在断线后重连。"""
        url = f"{self._url}/ws/status?token={self._token}"
        while self._is_alive():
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
                    while self._is_alive():
                        try:
                            raw = await asyncio.wait_for(connection.recv(), timeout=1.0)
                        except TimeoutError:
                            continue
                        payload = json.loads(raw)
                        if isinstance(payload, dict):
                            self._emit_event(payload)
            except Exception as exc:
                if not self._is_alive():
                    return
                self._emit_connection(False, str(exc))
                for _ in range(10):
                    if not self._is_alive():
                        return
                    await asyncio.sleep(0.5)


__all__ = ["StatusWebSocketThread"]
