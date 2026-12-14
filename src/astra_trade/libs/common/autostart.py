r"""Windows 开机自启动注册。

使用当前用户注册表，不需要管理员权限：
``HKCU\Software\Microsoft\Windows\CurrentVersion\Run``

开发环境注册 ``pythonw -m astra_trade.apps.launcher.main --no-ui``；
打包环境注册可执行文件本身。
"""

from __future__ import annotations

import contextlib
import sys
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "AstraTradeSupervisor"


def _autostart_command() -> str:
    """构造开机自启动命令。"""
    if getattr(sys, "frozen", False):
        # PyInstaller 打包后直接运行可执行文件，并禁止打开 UI。
        return f'"{sys.executable}" --no-ui'

    python = Path(sys.executable)
    # 优先使用 pythonw，避免开机时弹出控制台窗口。
    pythonw = python.with_name("pythonw.exe")
    runner = pythonw if pythonw.exists() else python
    return f'"{runner}" -m astra_trade.apps.launcher.main --no-ui'


def enable_autostart() -> None:
    """注册开机自启动。"""
    if sys.platform != "win32":
        raise RuntimeError("开机自启动仅支持 Windows")

    import winreg

    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER,
        RUN_KEY,
        0,
        winreg.KEY_SET_VALUE,
    ) as key:
        winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, _autostart_command())


def disable_autostart() -> None:
    """取消开机自启动。"""
    if sys.platform != "win32":
        raise RuntimeError("开机自启动仅支持 Windows")

    import winreg

    with (
        winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            RUN_KEY,
            0,
            winreg.KEY_SET_VALUE,
        ) as key,
        contextlib.suppress(FileNotFoundError),
    ):
        winreg.DeleteValue(key, VALUE_NAME)


def is_autostart_enabled() -> bool:
    """检查是否已注册开机自启动。

    Returns:
        注册表中存在有效自启动命令时返回 True；非 Windows 平台返回 False。
    """
    if sys.platform != "win32":
        return False

    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            RUN_KEY,
            0,
            winreg.KEY_READ,
        ) as key:
            value, _ = winreg.QueryValueEx(key, VALUE_NAME)
    except FileNotFoundError:
        return False
    return bool(value)
