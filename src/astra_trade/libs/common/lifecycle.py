"""进程生命周期原语。

用于在多个异步服务之间共享“请求关闭”信号，
让各服务可以协作式退出，而不是被强制终止。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field


@dataclass(slots=True)
class ShutdownController:
    """协作式关闭控制器。

    Example:
        1. 信号处理器调用 ``request_shutdown()``；
        2. 各服务通过 ``await wait()`` 等待关闭信号；
        3. 收到信号后完成清理并退出。
    """

    _event: asyncio.Event = field(default_factory=asyncio.Event)

    def request_shutdown(self) -> None:
        """请求关闭（可被多次调用，幂等）。"""
        self._event.set()

    @property
    def is_requested(self) -> bool:
        """是否已收到关闭请求。"""
        return self._event.is_set()

    async def wait(self) -> None:
        """阻塞直到收到关闭请求。"""
        await self._event.wait()
