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
    from astra_trade.desktop.components.common.loading import LoadingSpinner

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
    from astra_trade.desktop.components.common.loading import LoadingButton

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

    from astra_trade.desktop.components.common.loading import LoadingOverlay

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


def test_loading_overlay_colors_follow_theme_qss() -> None:
    """验证遮罩颜色由主题 QSS 提供：深色主题不再是白色遮罩，组件无内联硬编码。"""
    from PySide6.QtWidgets import QWidget

    from astra_trade.desktop.components.common.loading import LoadingOverlay
    from astra_trade.desktop.styles.styles import build_stylesheet
    from astra_trade.desktop.styles.tokens import DARK_TOKENS, LIGHT_TOKENS

    app = _app()
    dark_qss = build_stylesheet(DARK_TOKENS)
    light_qss = build_stylesheet(LIGHT_TOKENS)
    # 深色主题遮罩底色是深色 surface，而不是旧的固定白色。
    assert "QWidget#LoadingOverlay {\n    background-color: rgba(17, 23, 31, 0.78);" in dark_qss
    assert "rgba(255, 255, 255, 0.78)" in light_qss
    assert "QLabel#LoadingOverlayText" in dark_qss
    # 指示器主色同样由 QSS 下发，主题切换时无需逐页面手动同步。
    assert f"qproperty-loadingColor: {DARK_TOKENS.accent};" in dark_qss
    assert f"qproperty-loadingColor: {LIGHT_TOKENS.accent};" in light_qss

    host = QWidget()
    overlay = LoadingOverlay(host, text="正在处理…", hint="次要说明")
    # 颜色全部交给全局 QSS，内联样式为空才能随主题切换自动更新。
    assert overlay.styleSheet() == ""
    host.deleteLater()
    app.processEvents()


def test_loading_overlay_spinner_follows_theme_stylesheet() -> None:
    """验证主题样式表重应用时，遮罩内指示器主色随新主题同步更新。"""
    from PySide6.QtWidgets import QWidget

    from astra_trade.desktop.components.common.loading import LoadingOverlay
    from astra_trade.desktop.styles.styles import build_stylesheet
    from astra_trade.desktop.styles.tokens import DARK_TOKENS, LIGHT_TOKENS

    app = _app()
    host = QWidget()
    overlay = LoadingOverlay(host, text="正在切换主题…")

    overlay.setStyleSheet(build_stylesheet(LIGHT_TOKENS))
    app.processEvents()
    assert overlay._spinner._color.name().lower() == LIGHT_TOKENS.accent.lower()

    overlay.setStyleSheet(build_stylesheet(DARK_TOKENS))
    app.processEvents()
    assert overlay._spinner._color.name().lower() == DARK_TOKENS.accent.lower()

    host.deleteLater()
    app.processEvents()
