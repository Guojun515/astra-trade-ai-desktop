"""应用图标资源与 Windows 任务栏标识测试。"""

from __future__ import annotations

import importlib.util
import struct
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None,
    reason="未安装 PySide6（uv sync --extra ui）",
)

_ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)


def _app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _ico_sizes(path: Path) -> list[int]:
    """读取 ICO 目录，返回每帧宽度（0 表示 256）。"""
    data = path.read_bytes()
    count = struct.unpack_from("<H", data, 4)[0]
    sizes: list[int] = []
    for index in range(count):
        width = struct.unpack_from("<B", data, 6 + index * 16)[0]
        sizes.append(256 if width == 0 else width)
    return sizes


def test_app_icon_assets_cover_all_sizes() -> None:
    """验证 ico 与 png 同名共存，且 ico 含 16–256 全部帧。"""
    from astra_trade.apps.desktop.theme.app_icon import get_app_icon_path

    path = get_app_icon_path()
    assert path is not None
    assert path.name == "app_icon.ico"
    assert path.with_suffix(".png").is_file()
    assert _ico_sizes(path) == list(_ICON_SIZES)


def test_load_app_icon_exposes_multiple_frames() -> None:
    """验证 QIcon 一次拿到多档尺寸，并有缓存。"""
    from astra_trade.apps.desktop.theme.app_icon import load_app_icon, reset_icon_cache

    _app()
    reset_icon_cache()
    icon = load_app_icon()
    assert icon.isNull() is False
    sizes = {(size.width(), size.height()) for size in icon.availableSizes()}
    assert (16, 16) in sizes
    assert (256, 256) in sizes
    assert load_app_icon() is icon


def test_logo_icon_returns_app_icon() -> None:
    """验证窗口图标走统一入口，而不是旧的自绘字号图标。"""
    from astra_trade.apps.desktop.theme.app_icon import load_app_icon, reset_icon_cache
    from astra_trade.apps.desktop.theme.icons import logo_icon

    _app()
    reset_icon_cache()
    assert logo_icon() is load_app_icon()


def test_frozen_mode_resolves_assets_from_meipass(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """验证 PyInstaller 冻结模式从 sys._MEIPASS 下读取图标。"""
    from astra_trade.apps.desktop.theme import app_icon

    assets = tmp_path / "src" / "astra_trade" / "apps" / "desktop" / "assets"
    assets.mkdir(parents=True)
    icon = assets / "app_icon.ico"
    icon.write_bytes(b"ico")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert app_icon.get_app_icon_path() == icon


def test_windows_app_user_model_id() -> None:
    """验证 Windows 上能设置 AppUserModelID，其他平台安全返回 False。"""
    from astra_trade.apps.desktop.theme.app_icon import (
        APP_USER_MODEL_ID,
        set_windows_app_user_model_id,
    )

    result = set_windows_app_user_model_id()
    if sys.platform == "win32":
        assert result is True
        assert APP_USER_MODEL_ID == "AstraTrade.AI.Desktop"
    else:
        assert result is False
