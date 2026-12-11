"""全局 Loading 组件无头冒烟测试。"""

from __future__ import annotations

import importlib.util

import pytest

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None,
    reason="未安装 PySide6（uv sync --extra ui）",
)


def _app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_loading_spinner_start_stop() -> None:
    """验证指示器可启动、停止并保持固定尺寸。"""
    from astra_trade.desktop.widgets.loading import LoadingSpinner

    app = _app()
    spinner = LoadingSpinner(16, "#2563EB")
    assert spinner.width() == 16 and spinner.height() == 16
    spinner.start()
    assert spinner.is_running() is True
    spinner.stop()
    assert spinner.is_running() is False
    spinner.deleteLater()
    app.processEvents()


def test_loading_button_toggles_text_and_enabled_state() -> None:
    """验证加载态禁用防连点、切换文案，并在结束后恢复。"""
    from astra_trade.desktop.widgets.loading import LoadingButton

    app = _app()
    button = LoadingButton("测试连接")
    button.set_loading(True, "测试中...")
    assert button.is_loading() is True
    assert button.isEnabled() is False
    assert button.text() == "测试中..."
    button.set_loading(False)
    assert button.is_loading() is False
    assert button.isEnabled() is True
    assert button.text() == "测试连接"
    button.deleteLater()
    app.processEvents()


def test_loading_overlay_show_and_hide() -> None:
    """验证遮罩跟随父控件显示与隐藏。"""
    from PySide6.QtWidgets import QWidget

    from astra_trade.desktop.widgets.loading import LoadingOverlay

    app = _app()
    host = QWidget()
    host.resize(320, 200)
    overlay = LoadingOverlay(host, text="正在刷新…")
    assert overlay.isHidden()
    overlay.show_overlay("正在刷新模型配置…")
    assert overlay.isHidden() is False
    assert overlay.width() == host.width()
    overlay.hide_overlay()
    assert overlay.isHidden() is True
    host.deleteLater()
    app.processEvents()
