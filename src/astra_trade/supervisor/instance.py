"""Supervisor 单实例控制。

通过数据目录下的 PID 文件避免同时启动多个 Supervisor：
- 文件不存在：原子创建并写入当前 PID；
- 文件存在且进程仍存活：启动失败；
- 文件存在但进程已退出：视为陈旧文件，删除后重试。
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path


def is_pid_running(pid: int) -> bool:
    """判断指定 PID 的进程是否仍然存活。

    Args:
        pid: 操作系统进程 ID。

    Returns:
        进程存在且可访问时返回 True。
    """
    if pid <= 0:
        return False

    if os.name == "nt":
        return _is_pid_running_windows(pid)

    try:
        # 信号 0 不实际发送信号，仅做存在性检查。
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # 进程存在但当前用户无权限，仍视为存活。
        return True
    return True


def _is_pid_running_windows(pid: int) -> bool:
    """Windows 下通过 Win32 API 判断进程是否存活。"""
    import ctypes

    process_query_limited_information = 0x1000
    still_active = 259

    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
    if not handle:
        return False

    try:
        exit_code = ctypes.c_ulong()
        ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
        return bool(ok) and exit_code.value == still_active
    finally:
        kernel32.CloseHandle(handle)


class SupervisorInstance:
    """Supervisor 单实例锁（基于 PID 文件）。"""

    def __init__(self, pid_file: Path) -> None:
        """绑定 PID 文件路径。

        Args:
            pid_file: 单实例 PID 文件路径。
        """
        self._pid_file = pid_file
        self._pid: int | None = None

    @property
    def pid(self) -> int | None:
        """当前占用锁的 Supervisor PID。"""
        return self._pid

    def acquire(self) -> bool:
        """尝试获取单实例锁；成功返回 True。

        Returns:
            成功创建 PID 文件并占用锁时返回 True；已有实例运行时返回 False。
        """
        self._pid_file.parent.mkdir(parents=True, exist_ok=True)

        # 最多重试一次：第一次发现陈旧 PID 文件时清理后重试。
        for _ in range(2):
            try:
                fd = os.open(
                    self._pid_file,
                    os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                )
            except FileExistsError:
                existing_pid = self._read_pid()
                if existing_pid is not None and is_pid_running(existing_pid):
                    self._pid = existing_pid
                    return False

                # 进程已不存在，清理陈旧 PID 文件后重试。
                with contextlib.suppress(FileNotFoundError):
                    self._pid_file.unlink()
                continue

            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(str(os.getpid()))
            self._pid = os.getpid()
            return True

        return False

    def release(self) -> None:
        """释放单实例锁；仅当 PID 文件属于当前进程时删除。"""
        if self._pid != os.getpid():
            return
        with contextlib.suppress(FileNotFoundError):
            self._pid_file.unlink()
        self._pid = None

    def _read_pid(self) -> int | None:
        """读取 PID 文件内容，格式非法时返回 None。"""
        try:
            raw = self._pid_file.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            return None
        try:
            return int(raw)
        except ValueError:
            return None
