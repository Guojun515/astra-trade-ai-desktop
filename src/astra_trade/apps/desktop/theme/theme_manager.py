"""主题选择与颜色令牌查询。

主题的持久化由 Supervisor 写入 SQLite ``sys_config``，
UI 启动时通过 API 读取；ThemeManager 只负责进程内状态。
"""

from __future__ import annotations

from collections.abc import Callable
from enum import StrEnum

from astra_trade.apps.desktop.theme.tokens import DARK_TOKENS, LIGHT_TOKENS, ThemeTokens

DEFAULT_THEME = "light"


class ThemeName(StrEnum):
    """支持的主题名称。"""

    DARK = "dark"
    LIGHT = "light"


class ThemeManager:
    """管理当前主题，并向 UI 提供对应颜色令牌。"""

    def __init__(self, theme: ThemeName | None = None) -> None:
        """指定初始主题。

        Args:
            theme: 初始主题；None 时使用默认浅色主题。
        """
        self._theme = theme if theme is not None else ThemeName(DEFAULT_THEME)
        self._listeners: list[Callable[[ThemeTokens], None]] = []

    @property
    def theme(self) -> ThemeName:
        """当前主题名称。"""
        return self._theme

    @property
    def tokens(self) -> ThemeTokens:
        """当前主题对应的颜色令牌集合。"""
        return DARK_TOKENS if self._theme is ThemeName.DARK else LIGHT_TOKENS

    def set_theme(self, theme: ThemeName) -> None:
        """切换进程内主题；持久化由调用方通过 Supervisor API 完成。

        Args:
            theme: 目标主题。

        Note:
            切换后需要由 UI 层重新应用 QSS 并刷新图表颜色。
        """
        self._theme = theme
        for listener in list(self._listeners):
            listener(self.tokens)

    def add_listener(self, callback: Callable[[ThemeTokens], None]) -> None:
        """注册主题变化监听器（图表等自绘控件使用）。"""
        self._listeners.append(callback)

    def apply(self, app: object) -> None:
        """把当前主题 QSS 应用到 QApplication。

        Args:
            app: Qt 应用对象。
        """
        from astra_trade.apps.desktop.theme.styles import build_stylesheet

        app.setStyleSheet(build_stylesheet(self.tokens))  # type: ignore[attr-defined]


__all__ = ["DEFAULT_THEME", "ThemeManager", "ThemeName"]
