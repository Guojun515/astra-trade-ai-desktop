"""桌面 UI 进程入口。

PySide6 属于可选依赖 ``ui``：
- 未安装时给出明确提示并退出，不影响后台进程；
- 已安装时创建主窗口并进入 Qt 事件循环。

Phase 2 起：若托盘安装成功，关闭窗口不退出应用。
"""

from __future__ import annotations

import os

import structlog

from astra_trade.common.utils.logging import configure_logging


def main() -> int:
    """桌面 UI 主入口，返回进程退出码。

    Returns:
        0 表示正常退出；缺少 PySide6 时返回 1。
    """
    configure_logging(log_name="desktop")
    log = structlog.get_logger(__name__)

    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        # UI 依赖缺失时只提示，不抛异常，避免 Launcher 误判为崩溃。
        log.warning(
            "desktop.ui_missing",
            message="未安装 PySide6，请执行: uv sync --extra ui",
        )
        return 1

    from astra_trade.desktop.layouts.main_window import create_main_window
    from astra_trade.desktop.layouts.startup_loading import AstraSplashScreen
    from astra_trade.desktop.stores.context import DesktopContext, parse_ui_settings
    from astra_trade.desktop.styles.app_icon import load_app_icon, set_windows_app_user_model_id
    from astra_trade.desktop.styles.theme_manager import ThemeManager, ThemeName
    from astra_trade.desktop.utils.wheel_guard import install_wheel_guard

    # Windows 任务栏按 AppUserModelID 归组，必须在 QApplication 之前设置，
    # 否则窗口会挂在 python.exe 条目下并显示解释器图标。
    set_windows_app_user_model_id()
    # 复用已有 QApplication，便于测试与后续插件化。
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    app.setWindowIcon(load_app_icon())
    install_wheel_guard(app)

    skip_splash = os.environ.get("ASTRA_SKIP_SPLASH", "").lower() in {
        "1",
        "true",
        "yes",
    }
    splash: AstraSplashScreen | None = None
    if not skip_splash:
        splash = AstraSplashScreen()
        splash.set_module_status("backend", "loading")
        splash.set_status("正在加载桌面界面…")
        splash.show()
        splash.pump(320)

    context = DesktopContext()
    # 后台可能尚未完成启动；读取失败时由主窗口首次状态刷新成功后补偿加载。
    saved_settings = context.call("ui_settings") if context.connected else None
    theme = ThemeName.LIGHT
    if saved_settings is not None:
        parsed = parse_ui_settings(saved_settings)
        theme = ThemeName(parsed["theme"])
        context.close_action = parsed["close_action"]
        context.close_prompt = parsed["close_prompt"]
        context.tray_notify = parsed["tray_notify"]
        context.depth_color = parsed["depth_color"]
        context.kline_session_mode = parsed["kline_session_mode"]
    context.theme = ThemeManager(theme)

    if splash is not None:
        splash.set_status("正在构建交易终端…")
        app.processEvents()

    window = create_main_window(context)
    context.theme.apply(app)

    # 有托盘时，关闭最后一个窗口不退出应用。
    if getattr(window, "_tray", None) is not None:
        app.setQuitOnLastWindowClosed(False)

    if splash is not None:
        splash.finish_and_close(window.show)
    else:
        window.show()
    # 进入 Qt 事件循环，返回值作为退出码。
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
