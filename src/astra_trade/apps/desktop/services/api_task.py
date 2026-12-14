"""在后台线程执行同步 API 调用，避免阻塞 Qt 主线程。"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, Signal

from astra_trade.apps.desktop.utils.error_formatter import format_api_error


class ApiTask(QObject):
    """执行 ``fn() -> Any`` 的守护线程任务。

    使用守护线程而不是 QThread，避免窗口/应用快速关闭时出现
    ``QThread: Destroyed while thread is still running``。
    """

    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, fn: Callable[[], Any]) -> None:
        """保存待执行函数。"""
        super().__init__()
        self._fn = fn
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run,
            name="astra-api-task",
            daemon=True,
        )

    def start(self) -> None:
        """启动线程。"""
        self._thread.start()

    def wait(self, timeout: float = 3.0) -> None:
        """等待任务结束，供应用退出时使用。"""
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def _run(self) -> None:
        """执行请求并通过信号返回结果；失败时发送人话提示。"""
        try:
            result = self._fn()
        except Exception as exc:
            if not self._stop.is_set():
                self.failed.emit(format_api_error(exc)[0])
            return
        if not self._stop.is_set():
            self.succeeded.emit(result)


__all__ = ["ApiTask"]
