"""启动页无头冒烟测试。"""

from __future__ import annotations

import importlib.util

import pytest

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None,
    reason="未安装 PySide6（uv sync --extra ui）",
)


def test_splash_geometry_and_module_status() -> None:
    """验证启动页尺寸、透明属性与模块状态接口。"""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QLabel

    from astra_trade.desktop.layouts.startup_loading import AstraSplashScreen

    app = QApplication.instance() or QApplication([])
    splash = AstraSplashScreen()
    assert splash.width() == 580
    assert splash.height() == 300
    assert splash.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    assert splash.findChildren(QLabel) == []
    assert splash._version.startswith("v")

    splash.set_module_status("supervisor", "ready")
    splash.set_module_status("agent", "ready")
    splash.set_module_status("worker", "loading")
    app.processEvents()
    assert splash.module_states == {
        "supervisor": "ready",
        "agent": "ready",
        "worker": "loading",
    }
    assert 0.0 < splash._target < 1.0
    splash.deleteLater()
    app.processEvents()


def test_splash_legacy_status_and_finish_callback() -> None:
    """验证 launcher 文案映射、进度与淡出回调。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.layouts.startup_loading import StartupLoading

    app = QApplication.instance() or QApplication([])
    loading = StartupLoading()
    loading.show()
    loading.set_status("正在启动后台服务…")
    assert loading.module_states["supervisor"] == "loading"
    loading.set_status("正在等待 Agent / Trading Worker 就绪…")
    assert loading.module_states == {
        "supervisor": "ready",
        "agent": "ready",
        "worker": "loading",
    }
    assert loading._target <= 0.92

    finished: list[bool] = []
    loading.finish_and_close(lambda: finished.append(True))
    loading.pump(1800)
    assert finished == [True]
    assert not loading.isVisible()
    loading.deleteLater()
    app.processEvents()
