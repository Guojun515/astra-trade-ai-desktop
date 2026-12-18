"""系统托盘集成。

行为：
- 关闭主窗口时隐藏到托盘，后台进程继续运行；
- 托盘菜单提供“显示主窗口”和“退出”；
- 单击（或双击）托盘图标恢复主窗口。
"""

from __future__ import annotations

from typing import Any


def install_tray(window: Any) -> Any | None:
    """为主窗口安装系统托盘图标。

    Args:
        window: 主窗口对象。

    Returns:
        托盘图标对象；系统不支持托盘时返回 None。
    """
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

    from astra_trade.apps.desktop.theme.app_icon import load_app_icon

    if not QSystemTrayIcon.isSystemTrayAvailable():
        return None

    # 与窗口、任务栏共用同一套应用图标，避免托盘显示系统默认图标。
    tray = QSystemTrayIcon(load_app_icon(), window)

    menu = QMenu(window)
    show_action = QAction("显示主窗口", menu)
    show_action.triggered.connect(lambda: _show_window(window))
    quit_action = QAction("退出程序", menu)
    quit_action.triggered.connect(
        lambda: window.request_exit() if hasattr(window, "request_exit") else QApplication.quit()
    )

    menu.addAction(show_action)
    menu.addSeparator()
    menu.addAction(quit_action)

    tray.setContextMenu(menu)
    tray.setToolTip("AstraTrade AI")
    tray.activated.connect(
        lambda reason: (
            _show_window(window)
            if reason
            in {
                QSystemTrayIcon.ActivationReason.Trigger,
                QSystemTrayIcon.ActivationReason.DoubleClick,
            }
            else None
        )
    )
    tray.show()
    return tray


def _show_window(window: Any) -> None:
    """恢复并激活主窗口。

    Args:
        window: 主窗口对象。
    """
    window.showNormal()
    window.raise_()
    window.activateWindow()
