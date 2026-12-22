"""应用图标资源与 Windows 任务栏标识。

窗口、任务栏、系统托盘与打包后的 exe 共用同一套图标：
优先读取 ``assets/app_icon.ico``（含 16–256 全尺寸帧），
缺失时退回 ``app_icon.png`` 逐尺寸注册；路径同时兼容开发目录与 PyInstaller。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING

from astra_trade.common.utils.paths import resource_root

if TYPE_CHECKING:
    from PySide6.QtGui import QIcon

# Windows 用 AppUserModelID 把窗口归组到自己的任务栏项，缺省会挂在 python.exe 下。
APP_USER_MODEL_ID = "AstraTrade.AI.Desktop"
APP_ICON_STEM = "app_icon"
ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)

_ICON_CACHE: list[QIcon] = []


def _assets_dir() -> Path | None:
    """定位图标资源目录，兼容源码、onedir 与 onefile 打包。"""
    candidates = (
        resource_root() / "src" / "astra_trade" / "desktop" / "assets",
        resource_root() / "astra_trade" / "desktop" / "assets",
        Path(__file__).resolve().parents[1] / "assets",
    )
    for path in candidates:
        if path.is_dir():
            return path
    return None


def get_app_icon_path() -> Path | None:
    """返回应用图标文件路径（优先多尺寸 ico），资源缺失时返回 None。"""
    directory = _assets_dir()
    if directory is None:
        return None
    for name in (f"{APP_ICON_STEM}.ico", f"{APP_ICON_STEM}.png"):
        path = directory / name
        if path.is_file():
            return path
    return None


def load_app_icon() -> QIcon:
    """加载应用图标（带缓存）。

    有 ico 时一次性取到全部尺寸帧；只有 png 时按 ``ICON_SIZES`` 逐档注册，
    保证任务栏、标题栏与高 DPI 桌面缩放都不必二次放大。
    """
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QIcon

    if _ICON_CACHE:
        return _ICON_CACHE[0]

    icon = QIcon()
    path = get_app_icon_path()
    if path is not None:
        if path.suffix.lower() == ".ico":
            icon = QIcon(str(path))
        if icon.isNull():
            png = path if path.suffix.lower() == ".png" else path.with_suffix(".png")
            if png.is_file():
                for size in ICON_SIZES:
                    icon.addFile(str(png), QSize(size, size))
    _ICON_CACHE.append(icon)
    return icon


def set_windows_app_user_model_id(app_id: str = APP_USER_MODEL_ID) -> bool:
    """在创建 QApplication 之前设置进程 AppUserModelID。

    必须在 QApplication 之前调用，否则 Windows 已把进程归到解释器条目，
    任务栏会显示 python 图标而不是应用图标。

    Returns:
        设置成功返回 True；非 Windows 或调用失败返回 False。
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except (AttributeError, OSError):
        return False
    return True


def reset_icon_cache() -> None:
    """清空图标缓存（供测试使用）。"""
    _ICON_CACHE.clear()


def set_title_bar_dark(window: object, dark: bool) -> bool:
    """切换 Windows 原生标题栏的深/浅色（immersive dark mode）。

    Qt 的 QSS 只作用于客户区，标题栏由 DWM 绘制，需通过
    ``DwmSetWindowAttribute`` 单独设置，否则深色主题下标题栏仍是白底。

    Args:
        window: 拥有原生窗口的 Qt 窗口（提供 ``winId()``）。
        dark: True 用深色标题栏，False 恢复浅色。

    Returns:
        调用成功返回 True；非 Windows、窗口无效或 API 失败返回 False。
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        hwnd = int(window.winId())  # type: ignore[attr-defined]
        if not hwnd:
            return False
        value = ctypes.c_int(1 if dark else 0)
        dwm = ctypes.windll.dwmapi
        # DWMWA_USE_IMMERSIVE_DARK_MODE=20（Win10 2004+/Win11）；
        # 早期 19 号构建用同一属性，两个值都试一次以兼容旧系统。
        for attribute in (20, 19):
            if (
                dwm.DwmSetWindowAttribute(
                    ctypes.c_void_p(hwnd),
                    ctypes.c_int(attribute),
                    ctypes.byref(value),
                    ctypes.sizeof(value),
                )
                == 0
            ):
                return True
    except (AttributeError, OSError, TypeError, ValueError):
        return False
    return False


__all__ = [
    "APP_USER_MODEL_ID",
    "ICON_SIZES",
    "get_app_icon_path",
    "load_app_icon",
    "reset_icon_cache",
    "set_title_bar_dark",
    "set_windows_app_user_model_id",
]
