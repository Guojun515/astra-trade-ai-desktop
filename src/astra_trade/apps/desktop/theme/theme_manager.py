"""主题选择与颜色令牌查询。

主题的持久化由 Supervisor 写入 SQLite ``sys_config``，
UI 启动时通过 API 读取；ThemeManager 只负责进程内状态。

样式表采用局部作用域：``apply`` / ``set_theme(app=...)`` 只把当前 QSS
发布到 Qt 应用对象，由主窗口应用到侧栏、顶栏与当前可见页面；隐藏页保留
旧样式并在显示时补刷新，弹窗显示时按需套用，避免全量重刷所有页面控件。
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from enum import StrEnum

from astra_trade.apps.desktop.theme.tokens import DARK_TOKENS, LIGHT_TOKENS, ThemeTokens

DEFAULT_THEME = "light"
_CURRENT_QSS_ATTR = "_astra_current_stylesheet"
_STYLESHEET_CACHE: dict[str, str] = {}


def current_stylesheet() -> str:
    """返回当前已发布到 Qt 应用的 QSS；未发布或未安装 PySide6 时返回空串。"""
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        return ""
    return str(getattr(app, _CURRENT_QSS_ATTR, "") or "")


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

    def stylesheet(self) -> str:
        """当前主题对应的 QSS（按主题名缓存，避免每次切换重复构建）。"""
        cached = _STYLESHEET_CACHE.get(self._theme.value)
        if cached is None:
            from astra_trade.apps.desktop.theme.styles import build_stylesheet

            cached = build_stylesheet(self.tokens)
            _STYLESHEET_CACHE[self._theme.value] = cached
        return cached

    def _publish(self, app: object) -> None:
        """把当前 QSS 发布到 Qt 应用对象，供局部作用域根控件与弹窗读取。"""
        with contextlib.suppress(Exception):
            setattr(app, _CURRENT_QSS_ATTR, self.stylesheet())

    def set_theme(self, theme: ThemeName, *, app: object | None = None) -> None:
        """切换进程内主题；持久化由调用方通过 Supervisor API 完成。

        Args:
            theme: 目标主题。
            app: 传入 Qt 应用对象时先发布新主题 QSS，再通知监听器；
                监听器据此把样式应用到当前可见作用域并同步自绘控件与
                原生标题栏，避免标题栏已变色而页面仍停在旧主题。

        Note:
            未传 ``app`` 时仅更新进程内状态并通知监听器。
        """
        self._theme = theme
        if app is not None:
            self._publish(app)
        for listener in list(self._listeners):
            listener(self.tokens)

    def add_listener(self, callback: Callable[[ThemeTokens], None]) -> None:
        """注册主题变化监听器（图表等自绘控件使用）。"""
        self._listeners.append(callback)

    def apply(self, app: object) -> None:
        """发布当前主题 QSS 并通知监听器，用于启动阶段初始化可见界面样式。

        Args:
            app: Qt 应用对象。
        """
        self._publish(app)
        for listener in list(self._listeners):
            listener(self.tokens)


__all__ = ["DEFAULT_THEME", "ThemeManager", "ThemeName", "current_stylesheet"]
