"""运行时生成的 QSS 图像资源。

Qt 样式表无法直接绘制对勾/箭头，这里用 QPainter 生成小尺寸 PNG 并缓存到
临时目录，再由 :mod:`astra_trade.apps.desktop.theme.styles` 以 ``url()`` 引用。
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import ClassVar

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap

Painter = Callable[[QPainter], None]

_SCALE = 2
_CACHE_DIR = Path(tempfile.gettempdir()) / "astra_trade_ui_assets"


class _AssetCache:
    """按名称缓存已生成的 PNG 路径。"""

    paths: ClassVar[dict[str, Path]] = {}

    @classmethod
    def url(cls, name: str, painter: Painter) -> str:
        """返回资源文件的 QSS url。"""
        cached = cls.paths.get(name)
        if cached is not None and cached.exists():
            return f'"{cached.as_posix()}"'
        path = _CACHE_DIR / f"{name}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            cls._render(path, painter)
        cls.paths[name] = path
        return f'"{path.as_posix()}"'

    @staticmethod
    def _render(path: Path, painter: Painter) -> None:
        """调用绘制函数并保存 PNG。"""
        size = 20
        pixmap = QPixmap(size * _SCALE, size * _SCALE)
        pixmap.setDevicePixelRatio(_SCALE)
        pixmap.fill(Qt.GlobalColor.transparent)
        canvas = QPainter(pixmap)
        canvas.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter(canvas)
        canvas.end()
        pixmap.save(str(path))


def _check(canvas: QPainter) -> None:
    """绘制白色对勾。"""
    pen = QPen(QColor("#FFFFFF"), 2.2)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    canvas.setPen(pen)
    canvas.drawPolyline([QPointF(4.5, 10.2), QPointF(8.3, 14.0), QPointF(15.5, 6.2)])


def _dot(canvas: QPainter) -> None:
    """绘制白色圆点（单选框）。"""
    canvas.setPen(Qt.PenStyle.NoPen)
    canvas.setBrush(QColor("#FFFFFF"))
    canvas.drawEllipse(QRectF(6.0, 6.0, 8.0, 8.0))


def _chevron(color: str, *, up: bool) -> Painter:
    """生成指定颜色的上下箭头绘制函数。"""

    def paint(canvas: QPainter) -> None:
        pen = QPen(QColor(color), 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        canvas.setPen(pen)
        if up:
            canvas.drawPolyline([QPointF(5.0, 12.2), QPointF(10.0, 7.0), QPointF(15.0, 12.2)])
        else:
            canvas.drawPolyline([QPointF(5.0, 8.0), QPointF(10.0, 13.2), QPointF(15.0, 8.0)])

    return paint


def check_url() -> str:
    """复选框选中对勾。"""
    return _AssetCache.url("check", _check)


def dot_url() -> str:
    """单选框选中圆点。"""
    return _AssetCache.url("dot", _dot)


def chevron_url(color: str, *, up: bool = False) -> str:
    """下拉框/步进器箭头。"""
    direction = "up" if up else "down"
    name = f"chevron_{direction}_{color.lstrip('#')}"
    return _AssetCache.url(name, _chevron(color, up=up))


__all__ = ["check_url", "chevron_url", "dot_url"]
