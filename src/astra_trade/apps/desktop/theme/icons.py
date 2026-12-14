"""轻量矢量图标。

不引入第三方图标库：用 QPainter 在内存中绘制线性图标，
并按 QIcon 的 Off/On 状态分别着色，供侧边栏选中态使用。
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)

from astra_trade.apps.desktop.theme.app_icon import load_app_icon
from astra_trade.libs.common.paths import resource_root

Painter = Callable[[QPainter, float, QColor], None]
_LOGO_CACHE: dict[int, QPixmap] = {}


def _brand_asset(name: str) -> Path | None:
    """查找品牌图标资源，兼容开发目录、安装包与 PyInstaller。"""
    candidates = (
        resource_root() / "src" / "astra_trade" / "apps" / "desktop" / "assets" / name,
        resource_root() / "astra_trade" / "apps" / "desktop" / "assets" / name,
        Path(__file__).resolve().parent.parent / "assets" / name,
    )
    for path in candidates:
        if path.exists():
            return path
    return None


def make_icon(
    name: str,
    color: str,
    *,
    size: int = 18,
    selected_color: str | None = None,
) -> QIcon:
    """生成图标；提供 ``selected_color`` 时同时注册选中态颜色。"""
    drawer = _ICONS.get(name)
    if drawer is None:
        return QIcon()

    icon = QIcon()
    icon.addPixmap(
        _render(drawer, color, size),
        QIcon.Mode.Normal,
        QIcon.State.Off,
    )
    icon.addPixmap(
        _render(drawer, color, size),
        QIcon.Mode.Active,
        QIcon.State.Off,
    )
    active = selected_color or color
    icon.addPixmap(
        _render(drawer, active, size),
        QIcon.Mode.Normal,
        QIcon.State.On,
    )
    icon.addPixmap(
        _render(drawer, active, size),
        QIcon.Mode.Active,
        QIcon.State.On,
    )
    return icon


def logo_pixmap(
    size: int = 36,
    *,
    accent: str = "#2563EB",
    accent_hover: str = "#1D4ED8",
) -> QPixmap:
    """生成品牌方形 Logo；优先加载打包图标，缺失时矢量绘制。"""
    cached = _LOGO_CACHE.get(size)
    if cached is not None:
        return cached

    asset = _brand_asset("app_icon.png")
    if asset is not None:
        pixmap = QPixmap(str(asset))
        if not pixmap.isNull():
            scale = 2
            pixmap = pixmap.scaled(
                size * scale,
                size * scale,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            pixmap.setDevicePixelRatio(scale)
            _LOGO_CACHE[size] = pixmap
            return pixmap

    scale = 2
    pixmap = QPixmap(size * scale, size * scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    pixmap.setDevicePixelRatio(scale)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    gradient = QLinearGradient(0, 0, size, size)
    gradient.setColorAt(0.0, QColor(accent))
    gradient.setColorAt(1.0, QColor(accent_hover))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(gradient)
    painter.drawRoundedRect(QRectF(0, 0, size, size), size * 0.28, size * 0.28)

    pen = QPen(QColor("#FFFFFF"))
    pen.setWidthF(size * 0.085)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    path = QPainterPath()
    path.moveTo(size * 0.28, size * 0.74)
    path.lineTo(size * 0.5, size * 0.27)
    path.lineTo(size * 0.72, size * 0.74)
    path.moveTo(size * 0.38, size * 0.56)
    path.lineTo(size * 0.62, size * 0.56)
    painter.drawPath(path)
    painter.end()
    _LOGO_CACHE[size] = pixmap
    return pixmap


def logo_icon() -> QIcon:
    """返回应用/窗口图标：统一使用 ``assets/app_icon.ico`` 的多尺寸图标。"""
    return load_app_icon()


def _render(drawer: Painter, color: str, size: int) -> QPixmap:
    """把绘制函数渲染为带 HiDPI 缩放的 pixmap。"""
    scale = 2
    pixmap = QPixmap(size * scale, size * scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    pixmap.setDevicePixelRatio(scale)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    pen = QPen(QColor(color))
    pen.setWidthF(max(1.2, size * 0.088))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    drawer(painter, float(size), QColor(color))
    painter.end()
    return pixmap


def _dashboard(p: QPainter, s: float, c: QColor) -> None:
    unit = s / 18
    for x, y, w, h in (
        (2.6, 2.6, 5.0, 5.0),
        (10.4, 2.6, 5.0, 3.0),
        (10.4, 7.4, 5.0, 7.0),
        (2.6, 9.4, 5.0, 5.0),
    ):
        p.drawRoundedRect(QRectF(x * unit, y * unit, w * unit, h * unit), 1.4, 1.4)


def _chart(p: QPainter, s: float, c: QColor) -> None:
    unit = s / 18
    path = QPainterPath()
    path.moveTo(3 * unit, 2.8 * unit)
    path.lineTo(3 * unit, 15 * unit)
    path.lineTo(15.2 * unit, 15 * unit)
    p.drawPath(path)
    line = QPainterPath()
    line.moveTo(5.2 * unit, 11.8 * unit)
    line.lineTo(8.2 * unit, 8.2 * unit)
    line.lineTo(10.8 * unit, 10.0 * unit)
    line.lineTo(15 * unit, 5.0 * unit)
    p.drawPath(line)
    p.setBrush(c)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(QPointF(15 * unit, 5.0 * unit), 1.15 * unit, 1.15 * unit)


def _layers(p: QPainter, s: float, c: QColor) -> None:
    unit = s / 18
    nodes = [(5.2, 4.4), (13.0, 9.0), (5.2, 13.6)]
    for x1, y1 in nodes[:1]:
        for x2, y2 in nodes[1:]:
            p.drawLine(
                QPointF(x1 * unit, y1 * unit),
                QPointF(x2 * unit, y2 * unit),
            )
    for x, y in nodes:
        p.setBrush(c)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(x * unit, y * unit), 1.9 * unit, 1.9 * unit)


def _swap(p: QPainter, s: float, c: QColor) -> None:
    unit = s / 18
    p.drawLine(QPointF(3.4 * unit, 6.4 * unit), QPointF(14.6 * unit, 6.4 * unit))
    p.drawLine(QPointF(12.0 * unit, 4.0 * unit), QPointF(14.8 * unit, 6.4 * unit))
    p.drawLine(QPointF(12.0 * unit, 8.8 * unit), QPointF(14.8 * unit, 6.4 * unit))
    p.drawLine(QPointF(14.6 * unit, 11.6 * unit), QPointF(3.4 * unit, 11.6 * unit))
    p.drawLine(QPointF(6.0 * unit, 9.2 * unit), QPointF(3.2 * unit, 11.6 * unit))
    p.drawLine(QPointF(6.0 * unit, 14.0 * unit), QPointF(3.2 * unit, 11.6 * unit))


def _shield(p: QPainter, s: float, c: QColor) -> None:
    unit = s / 18
    path = QPainterPath()
    path.moveTo(9 * unit, 2.4 * unit)
    path.lineTo(14.8 * unit, 4.4 * unit)
    path.lineTo(14.8 * unit, 8.8 * unit)
    path.cubicTo(
        14.8 * unit,
        12.6 * unit,
        12.2 * unit,
        14.6 * unit,
        9 * unit,
        15.8 * unit,
    )
    path.cubicTo(
        5.8 * unit,
        14.6 * unit,
        3.2 * unit,
        12.6 * unit,
        3.2 * unit,
        8.8 * unit,
    )
    path.lineTo(3.2 * unit, 4.4 * unit)
    path.closeSubpath()
    p.drawPath(path)
    check = QPainterPath()
    check.moveTo(6.1 * unit, 9.1 * unit)
    check.lineTo(8.1 * unit, 11.0 * unit)
    check.lineTo(11.9 * unit, 6.9 * unit)
    p.drawPath(check)


def _bank(p: QPainter, s: float, c: QColor) -> None:
    unit = s / 18
    roof = QPainterPath()
    roof.moveTo(2.8 * unit, 7.6 * unit)
    roof.lineTo(9 * unit, 3.2 * unit)
    roof.lineTo(15.2 * unit, 7.6 * unit)
    p.drawPath(roof)
    for x in (4.8, 9.0, 13.2):
        p.drawLine(QPointF(x * unit, 9.0 * unit), QPointF(x * unit, 14.0 * unit))
    p.drawLine(QPointF(4.0 * unit, 15.2 * unit), QPointF(14.0 * unit, 15.2 * unit))


def _spark(p: QPainter, s: float, c: QColor) -> None:
    unit = s / 18
    star = QPainterPath()
    star.moveTo(8.2 * unit, 2.2 * unit)
    star.lineTo(9.8 * unit, 7.0 * unit)
    star.lineTo(14.6 * unit, 8.6 * unit)
    star.lineTo(9.8 * unit, 10.2 * unit)
    star.lineTo(8.2 * unit, 15.0 * unit)
    star.lineTo(6.6 * unit, 10.2 * unit)
    star.lineTo(1.8 * unit, 8.6 * unit)
    star.lineTo(6.6 * unit, 7.0 * unit)
    star.closeSubpath()
    p.setBrush(c)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawPath(star)
    p.drawEllipse(QPointF(14.4 * unit, 3.4 * unit), 1.3 * unit, 1.3 * unit)


def _sliders(p: QPainter, s: float, c: QColor) -> None:
    unit = s / 18
    for y in (5.2, 9.0, 12.8):
        p.drawLine(QPointF(2.6 * unit, y * unit), QPointF(15.4 * unit, y * unit))
    p.setBrush(c)
    p.setPen(Qt.PenStyle.NoPen)
    for x, y in ((6.4, 5.2), (11.6, 9.0), (7.6, 12.8)):
        p.drawEllipse(QPointF(x * unit, y * unit), 1.9 * unit, 1.9 * unit)


def _bell(p: QPainter, s: float, c: QColor) -> None:
    unit = s / 18
    path = QPainterPath()
    path.moveTo(4.6 * unit, 12.4 * unit)
    path.lineTo(5.6 * unit, 10.2 * unit)
    path.lineTo(5.6 * unit, 7.8 * unit)
    path.cubicTo(
        5.6 * unit,
        5.4 * unit,
        7.1 * unit,
        3.6 * unit,
        9.0 * unit,
        3.6 * unit,
    )
    path.cubicTo(
        10.9 * unit,
        3.6 * unit,
        12.4 * unit,
        5.4 * unit,
        12.4 * unit,
        7.8 * unit,
    )
    path.lineTo(12.4 * unit, 10.2 * unit)
    path.lineTo(13.4 * unit, 12.4 * unit)
    path.closeSubpath()
    p.drawPath(path)
    p.drawLine(QPointF(3.8 * unit, 12.4 * unit), QPointF(14.2 * unit, 12.4 * unit))
    p.drawArc(QRectF(7.4 * unit, 13.0 * unit, 3.2 * unit, 2.6 * unit), 180 * 16, 180 * 16)


def _plus(p: QPainter, s: float, c: QColor) -> None:
    unit = s / 18
    p.drawLine(QPointF(9 * unit, 4 * unit), QPointF(9 * unit, 14 * unit))
    p.drawLine(QPointF(4 * unit, 9 * unit), QPointF(14 * unit, 9 * unit))


def _minus(p: QPainter, s: float, c: QColor) -> None:
    unit = s / 18
    p.drawLine(QPointF(4 * unit, 9 * unit), QPointF(14 * unit, 9 * unit))


def _search(p: QPainter, s: float, c: QColor) -> None:
    unit = s / 18
    p.drawEllipse(QRectF(3.2 * unit, 3.2 * unit, 8.6 * unit, 8.6 * unit))
    p.drawLine(QPointF(10.6 * unit, 10.6 * unit), QPointF(15.2 * unit, 15.2 * unit))


def _refresh(p: QPainter, s: float, c: QColor) -> None:
    unit = s / 18
    p.drawArc(QRectF(3.2 * unit, 3.2 * unit, 11.6 * unit, 11.6 * unit), 40 * 16, 280 * 16)
    path = QPainterPath()
    path.moveTo(13.9 * unit, 3.4 * unit)
    path.lineTo(14.9 * unit, 7.4 * unit)
    path.lineTo(10.9 * unit, 6.9 * unit)
    p.drawPath(path)


def _chevron(p: QPainter, s: float, c: QColor) -> None:
    unit = s / 18
    path = QPainterPath()
    path.moveTo(5.4 * unit, 7.2 * unit)
    path.lineTo(9 * unit, 10.8 * unit)
    path.lineTo(12.6 * unit, 7.2 * unit)
    p.drawPath(path)


def _chat(p: QPainter, s: float, c: QColor) -> None:
    unit = s / 18
    path = QPainterPath()
    path.addRoundedRect(QRectF(2.6 * unit, 3.0 * unit, 12.8 * unit, 9.6 * unit), 2.4, 2.4)
    p.drawPath(path)
    tail = QPainterPath()
    tail.moveTo(5.6 * unit, 12.6 * unit)
    tail.lineTo(4.2 * unit, 15.4 * unit)
    tail.lineTo(8.2 * unit, 12.6 * unit)
    p.drawPath(tail)
    p.drawLine(QPointF(5.8 * unit, 6.8 * unit), QPointF(12.2 * unit, 6.8 * unit))
    p.drawLine(QPointF(5.8 * unit, 9.4 * unit), QPointF(10.0 * unit, 9.4 * unit))


def _log(p: QPainter, s: float, c: QColor) -> None:
    unit = s / 18
    p.drawRoundedRect(QRectF(3.4 * unit, 2.6 * unit, 11.2 * unit, 12.8 * unit), 1.8, 1.8)
    for y in (6.0, 9.0, 12.0):
        p.drawLine(QPointF(6.0 * unit, y * unit), QPointF(12.0 * unit, y * unit))


def _audit(p: QPainter, s: float, c: QColor) -> None:
    unit = s / 18
    p.drawRoundedRect(QRectF(2.8 * unit, 3.2 * unit, 12.4 * unit, 11.6 * unit), 2.0, 2.0)
    p.drawLine(QPointF(6.0 * unit, 11.6 * unit), QPointF(6.0 * unit, 8.8 * unit))
    p.drawLine(QPointF(9.0 * unit, 11.6 * unit), QPointF(9.0 * unit, 6.4 * unit))
    p.drawLine(QPointF(12.0 * unit, 11.6 * unit), QPointF(12.0 * unit, 7.6 * unit))


def _bot(p: QPainter, s: float, c: QColor) -> None:
    unit = s / 18
    p.drawLine(QPointF(9.0 * unit, 2.4 * unit), QPointF(9.0 * unit, 4.8 * unit))
    p.drawRoundedRect(QRectF(3.2 * unit, 4.8 * unit, 11.6 * unit, 9.6 * unit), 2.4, 2.4)
    p.setBrush(c)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(QPointF(6.8 * unit, 9.2 * unit), 1.1 * unit, 1.1 * unit)
    p.drawEllipse(QPointF(11.2 * unit, 9.2 * unit), 1.1 * unit, 1.1 * unit)


def _collapse(p: QPainter, s: float, c: QColor) -> None:
    unit = s / 18
    p.drawRoundedRect(QRectF(2.6 * unit, 3.0 * unit, 12.8 * unit, 12.0 * unit), 2.0, 2.0)
    p.drawLine(QPointF(6.8 * unit, 3.0 * unit), QPointF(6.8 * unit, 15.0 * unit))
    p.drawLine(QPointF(12.4 * unit, 7.0 * unit), QPointF(10.0 * unit, 9.0 * unit))
    p.drawLine(QPointF(12.4 * unit, 11.0 * unit), QPointF(10.0 * unit, 9.0 * unit))


_ICONS: dict[str, Painter] = {
    "chat": _chat,
    "log": _log,
    "audit": _audit,
    "bot": _bot,
    "collapse": _collapse,
    "dashboard": _dashboard,
    "chart": _chart,
    "layers": _layers,
    "swap": _swap,
    "shield": _shield,
    "bank": _bank,
    "spark": _spark,
    "sliders": _sliders,
    "bell": _bell,
    "plus": _plus,
    "minus": _minus,
    "search": _search,
    "refresh": _refresh,
    "chevron": _chevron,
}

__all__ = ["logo_icon", "logo_pixmap", "make_icon"]
