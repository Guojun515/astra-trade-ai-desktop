"""SQLite 写入协调与锁冲突重试。

设计原则：
- 单进程内：用 ``asyncio.Lock`` 串行化写操作，避免自竞争；
- 跨进程：依靠“每张表只有一个写进程”的归属模型；
- 瞬时错误：对 ``database is locked`` 做指数退避重试。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import TypeVar

from sqlalchemy.exc import OperationalError

T = TypeVar("T")


class DatabaseWriter:
    """串行化进程内写操作，并重试 SQLite 锁错误。"""

    def __init__(self, max_retries: int = 3, base_delay: float = 0.1) -> None:
        """初始化写入器。

        Args:
            max_retries: 最大尝试次数（含首次）。
            base_delay: 首次重试延迟秒数，之后按 2 的幂递增。
        """
        self._lock = asyncio.Lock()
        self._max_retries = max_retries
        self._base_delay = base_delay

    async def run(self, operation: Callable[[], Awaitable[T]]) -> T:
        """在写锁内执行操作，并在锁冲突时重试。

        Args:
            operation: 无参异步函数，内部完成一次数据库写入。

        Returns:
            操作结果。

        Raises:
            OperationalError: 非锁冲突错误立即抛出；重试耗尽后抛出最后一次锁错误。
        """
        async with self._lock:
            last_error: OperationalError | None = None

            for attempt in range(self._max_retries):
                try:
                    return await operation()
                except OperationalError as exc:
                    last_error = exc
                    # 只重试“数据库被锁”这一类瞬时错误。
                    if "database is locked" not in str(exc).lower():
                        raise
                    # 已经是最后一次尝试，跳出循环。
                    if attempt + 1 >= self._max_retries:
                        break
                    # 指数退避：0.1s、0.2s、0.4s ...
                    await asyncio.sleep(self._base_delay * (2**attempt))

            if last_error is None:
                raise RuntimeError("数据库写入重试循环异常结束")
            raise last_error
