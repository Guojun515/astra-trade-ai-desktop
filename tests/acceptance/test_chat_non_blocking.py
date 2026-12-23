"""验收测试：大文件解析/导出不阻塞后台事件循环。"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest

from astra_trade.backend.modules.agent.chat.service import ChatRuntime
from astra_trade.common.config import get_settings


def _slow_cpu_work(duration: float) -> str:
    time.sleep(duration)
    return "done"


@pytest.mark.asyncio
async def test_chat_threadpool_does_not_block_event_loop(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证耗时阻塞任务在受限线程池中执行时不阻塞事件循环心跳。"""
    monkeypatch.setenv("ASTRA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ASTRA_LOGS_DIR", str(tmp_path / "logs"))
    get_settings.cache_clear()
    try:
        runtime = ChatRuntime(get_settings(), max_workers=2, io_timeout_seconds=5.0)
        ticks = 0
        stop = False

        async def _heartbeat() -> None:
            nonlocal ticks
            while not stop:
                await asyncio.sleep(0.02)
                ticks += 1

        beat = asyncio.create_task(_heartbeat())
        try:
            res = await runtime.run_in_pool(_slow_cpu_work, 0.2)
            assert res == "done"
        finally:
            stop = True
            await beat
            await runtime.stop()
        # 如果事件循环被阻塞，ticks 会接近 0；线程池卸载后应持续跳动
        assert ticks >= 5
    finally:
        get_settings.cache_clear()
