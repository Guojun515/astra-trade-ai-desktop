"""进程常驻内存读取（不依赖第三方库）。

Windows 走 ``psapi!GetProcessMemoryInfo`` 取工作集大小，Linux 读
``/proc/<pid>/status`` 的 ``VmRSS``；平台不支持或读取失败一律返回
``None``，调用方按 ``--`` 展示即可，不能因为看板指标拖垮业务。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# OpenProcess 只需要「有限查询」权限即可读内存统计，不必拿 VM_READ。
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def own_rss() -> int | None:
    """当前进程的常驻内存字节数。"""
    return process_rss(os.getpid())


def process_rss(pid: int | None) -> int | None:
    """读取指定进程的常驻内存字节数。

    Args:
        pid: 目标进程 ID；``None`` 或非正数直接返回 ``None``。

    Returns:
        字节数；进程不存在、权限不足或平台不支持时为 ``None``。
    """
    if not pid or pid <= 0:
        return None
    if sys.platform == "win32":
        return _windows_rss(int(pid))
    return _proc_rss(int(pid))


def _windows_rss(pid: int) -> int | None:
    """Windows：通过 psapi 读取工作集大小（字节）。"""
    import ctypes
    from ctypes import wintypes

    class _Counters(ctypes.Structure):
        """PROCESS_MEMORY_COUNTERS 结构体。"""

        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    win_dll = getattr(ctypes, "WinDLL", None)
    if win_dll is None:
        return None
    kernel32 = win_dll("kernel32", use_last_error=True)
    psapi = win_dll("psapi", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    psapi.GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_Counters),
        wintypes.DWORD,
    ]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL

    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        counters = _Counters()
        counters.cb = ctypes.sizeof(_Counters)
        if not psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            return None
        return int(counters.WorkingSetSize)
    finally:
        kernel32.CloseHandle(handle)


def _proc_rss(pid: int) -> int | None:
    """Linux：解析 ``/proc/<pid>/status`` 的 VmRSS（kB 转字节）。"""
    try:
        status = Path(f"/proc/{pid}/status").read_text(encoding="utf-8")
    except OSError:
        return None
    for line in status.splitlines():
        if not line.startswith("VmRSS:"):
            continue
        parts = line.split()
        if len(parts) >= 2 and parts[1].isdigit():
            return int(parts[1]) * 1024
    return None


__all__ = ["own_rss", "process_rss"]
