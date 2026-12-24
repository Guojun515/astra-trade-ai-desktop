"""进程常驻内存读取测试（不依赖第三方库）。"""

from __future__ import annotations

from astra_trade.common.utils.memory import own_rss, process_rss

# 远超 Windows/Linux 正常 PID 范围的值，用来验证读取失败时返回 None。
_MISSING_PID = 2_147_483_647


def test_process_rss_ignores_invalid_pid() -> None:
    """验证空值与非法 PID 直接返回 None，不去调用系统接口。"""
    assert process_rss(None) is None
    assert process_rss(0) is None
    assert process_rss(-1) is None


def test_own_rss_reads_current_process() -> None:
    """验证能读到当前进程的内存；平台不支持时才允许为空。"""
    value = own_rss()
    if value is None:
        return
    assert value > 0
    # 同一进程两次读取应该在同一量级，避免误读到别的进程。
    assert abs(value - own_rss()) < 512 * 1024 * 1024


def test_process_rss_missing_process_returns_none() -> None:
    """验证不存在的进程返回 None，而不是抛异常。"""
    assert process_rss(_MISSING_PID) is None
