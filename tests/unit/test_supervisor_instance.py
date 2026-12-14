"""Supervisor 单实例锁测试。"""

from __future__ import annotations

import os
from pathlib import Path

from astra_trade.apps.supervisor.instance import SupervisorInstance, is_pid_running


def test_current_pid_is_running() -> None:
    """验证当前进程的 PID 被判定为正在运行。"""
    assert is_pid_running(os.getpid()) is True


def test_acquire_and_release(tmp_path: Path) -> None:
    """验证单实例锁获取、重复获取失败、释放后可重新获取。"""
    pid_file = tmp_path / "supervisor.pid"
    first = SupervisorInstance(pid_file)

    assert first.acquire() is True
    assert pid_file.exists()
    assert first.pid == os.getpid()

    # 同一实例再次获取应失败，因为 PID 文件已被自己占用。
    second = SupervisorInstance(pid_file)
    assert second.acquire() is False
    assert second.pid == os.getpid()

    first.release()
    assert not pid_file.exists()

    # 释放后可以重新获取。
    assert first.acquire() is True
    first.release()


def test_stale_pid_file_is_replaced(tmp_path: Path) -> None:
    """验证上次异常退出留下的失效 PID 文件会被新实例覆盖。"""
    pid_file = tmp_path / "supervisor.pid"
    # 一个几乎不可能存在的 PID，模拟上一次异常退出留下的文件。
    pid_file.write_text(str(2**31 - 1), encoding="utf-8")

    instance = SupervisorInstance(pid_file)
    assert instance.acquire() is True
    assert pid_file.read_text(encoding="utf-8").strip() == str(os.getpid())
    instance.release()
