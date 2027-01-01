"""桌面样式包（延迟导出，避免无 PySide6 环境导入 launcher 时失败）。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.desktop.styles.app_icon import load_app_icon as load_app_icon
    from astra_trade.desktop.styles.app_icon import set_title_bar_dark as set_title_bar_dark
    from astra_trade.desktop.styles.app_icon import (
        set_windows_app_user_model_id as set_windows_app_user_model_id,
    )
    from astra_trade.desktop.styles.icons import logo_pixmap as logo_pixmap
    from astra_trade.desktop.styles.icons import make_icon as make_icon
    from astra_trade.desktop.styles.theme_manager import ThemeManager as ThemeManager
    from astra_trade.desktop.styles.theme_manager import ThemeName as ThemeName
    from astra_trade.desktop.styles.theme_manager import current_stylesheet as current_stylesheet
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS as LIGHT_TOKENS
    from astra_trade.desktop.styles.tokens import ThemeTokens as ThemeTokens

_EXPORTS: dict[str, tuple[str, str]] = {
    "load_app_icon": ("astra_trade.desktop.styles.app_icon", "load_app_icon"),
    "set_title_bar_dark": ("astra_trade.desktop.styles.app_icon", "set_title_bar_dark"),
    "set_windows_app_user_model_id": (
        "astra_trade.desktop.styles.app_icon",
        "set_windows_app_user_model_id",
    ),
    "logo_pixmap": ("astra_trade.desktop.styles.icons", "logo_pixmap"),
    "make_icon": ("astra_trade.desktop.styles.icons", "make_icon"),
    "ThemeManager": ("astra_trade.desktop.styles.theme_manager", "ThemeManager"),
    "ThemeName": ("astra_trade.desktop.styles.theme_manager", "ThemeName"),
    "current_stylesheet": ("astra_trade.desktop.styles.theme_manager", "current_stylesheet"),
    "LIGHT_TOKENS": ("astra_trade.desktop.styles.tokens", "LIGHT_TOKENS"),
    "ThemeTokens": ("astra_trade.desktop.styles.tokens", "ThemeTokens"),
}

__all__ = list(_EXPORTS)


def __getattr__(name: str) -> Any:
    """按需导入子模块导出，避免未安装 PySide6 时触发 Qt 导入。"""
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = target
    value = getattr(importlib.import_module(module_name), attr_name)
    globals()[name] = value
    return value
