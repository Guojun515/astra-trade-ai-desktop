"""AstraTrade AI 深色启动页。

纯 QPainter 绘制卡片、K 线装饰、状态胶囊与渐变进度条；单个 QTimer 驱动
呼吸光晕、脉冲光环、曲线高光与进度缓动，避免多定时器竞争。
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from importlib.metadata import version
from typing import Literal

from PySide6.QtCore import (
    QEasingCurve,
    QPointF,
    QPropertyAnimation,
    QRectF,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QCloseEvent,
    QColor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QRadialGradient,
    QShowEvent,
)
from PySide6.QtWidgets import QApplication, QWidget

from astra_trade.apps.desktop.theme.app_icon import load_app_icon
from astra_trade.apps.desktop.theme.icons import logo_pixmap

ModuleName = Literal["supervisor", "agent", "worker"]
ModuleStatus = Literal["pending", "loading", "ready"]

_MODULE_ORDER: tuple[ModuleName, ...] = ("supervisor", "agent", "worker")
_MODULE_LABELS: dict[str, str] = {
    "supervisor": "Supervisor",
    "agent": "Agent",
    "worker": "Worker",
}
_MODULE_WEIGHTS: dict[str, float] = {
    "supervisor": 0.36,
    "agent": 0.30,
    "worker": 0.34,
}

_WINDOW_SIZE = (580, 300)
_CARD = QRectF(20, 20, 540, 260)
_CARD_RADIUS = 16

_CARD_TOP = QColor("#0B0F19")
_CARD_BOTTOM = QColor("#101829")
_TEXT = QColor("#FFFFFF")
_MUTED = QColor("#94A3B8")
_SOFT_TEXT = QColor("#CBD5E1")
_ACCENT = QColor("#38BDF8")
_BLUE = QColor("#3B82F6")
_CYAN = QColor("#67E8F9")
_GREEN = QColor("#22C55E")
_PENDING_DOT = QColor("#475569")
_PENDING_TEXT = QColor("#64748B")


def _version_text() -> str:
    """读取发行版版本号并格式化为 ``v0.1.0``。"""
    try:
        value = version("astra-trade-ai")
    except Exception:
        value = "0.1.0"
    return f"v{value}"


class AstraSplashScreen(QWidget):
    """深色量化风格的启动页。"""

    module_requested = Signal(str, str)
    progress_requested = Signal(float, object)
    finish_requested = Signal(object)

    def __init__(self) -> None:
        """创建无边框透明启动页并居中。"""
        app = QApplication.instance() or QApplication([])
        super().__init__(
            None,
            Qt.WindowType.SplashScreen
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint,
        )
        self._app = app
        self.setWindowIcon(load_app_icon())
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFixedSize(*_WINDOW_SIZE)

        self._version = _version_text()
        self._module_states: dict[str, str] = {name: "pending" for name in _MODULE_LABELS}
        self._progress = 0.0
        self._target = 0.05
        self._message = "正在检查运行环境…"
        self._manual_progress = False
        self._error = False
        self._phase = 0.0
        self._last_tick = time.monotonic()
        self._closing = False
        self._exit_scheduled = False
        self._finish_on_ready = False
        self._finish_callback: Callable[[], None] | None = None
        self._entered = False

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

        self._entry = QPropertyAnimation(self, b"windowOpacity", self)
        self._entry.setDuration(280)
        self._entry.setStartValue(0.0)
        self._entry.setEndValue(1.0)
        self._entry.setEasingCurve(QEasingCurve.Type.OutCubic)

        self._exit = QPropertyAnimation(self, b"windowOpacity", self)
        self._exit.setDuration(200)
        self._exit.setStartValue(1.0)
        self._exit.setEndValue(0.0)
        self._exit.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._exit.finished.connect(self._on_exited)

        self.module_requested.connect(self._apply_module_status)
        self.progress_requested.connect(self._apply_progress)
        self.finish_requested.connect(self._apply_finish)

        self._center()

    @property
    def progress(self) -> float:
        """当前进度（0.0–1.0）。"""
        return self._progress

    @property
    def module_states(self) -> dict[str, str]:
        """模块状态快照。"""
        return dict(self._module_states)

    def set_module_status(self, module: ModuleName, status: ModuleStatus) -> None:
        """线程安全地更新模块状态。

        Args:
            module: ``supervisor`` / ``agent`` / ``worker``。
            status: ``pending`` / ``loading`` / ``ready``。
        """
        if module not in _MODULE_LABELS or status not in {
            "pending",
            "loading",
            "ready",
        }:
            return
        self.module_requested.emit(module, status)

    def set_progress(self, progress: float, message: str | None = None) -> None:
        """线程安全地设置目标进度。

        Args:
            progress: 0.0–1.0；大于 1 时按百分比处理。
            message: 可选状态文案。
        """
        value = float(progress)
        if value > 1.0:
            value /= 100.0
        value = max(0.0, min(1.0, value))
        self.progress_requested.emit(value, message)

    def finish_and_close(self, on_finished: Callable[[], None] | None = None) -> None:
        """把进度拉满、淡出并关闭启动页。

        Args:
            on_finished: 淡出完成后执行的回调，通常用于展示主窗口。
        """
        self.finish_requested.emit(on_finished)

    def set_status(self, text: str) -> None:
        """兼容 launcher 的阶段文案接口。"""
        self._apply_status(text)
        self._app.processEvents()

    def show_error(self, text: str) -> None:
        """显示启动错误并保持窗口。"""
        self._error = True
        self._finish_on_ready = False
        self._message = text
        self._target = max(self._progress, min(0.92, self._target))
        self.update()
        self._app.processEvents()

    def pump(self, milliseconds: int) -> None:
        """在保留窗口显示的同时处理事件。"""
        deadline = time.monotonic() + milliseconds / 1000
        while time.monotonic() < deadline:
            self._app.processEvents()
            time.sleep(0.016)

    def finish(self) -> None:
        """兼容 launcher 的同步关闭接口。"""
        if self._error:
            self._finish_on_ready = False
            self._schedule_exit()
        else:
            self.finish_and_close()
        self.pump(900)
        self.close()

    def _apply_status(self, text: str) -> None:
        """把 launcher 阶段文案映射为模块状态与兜底进度。"""
        self._message = text
        if "等待 Agent" in text:
            self._set_states(
                {
                    "supervisor": "ready",
                    "agent": "ready",
                    "worker": "loading",
                }
            )
        elif "已就绪" in text or "打开界面" in text:
            self._set_states({"supervisor": "ready", "agent": "ready", "worker": "ready"})
        elif "加载桌面" in text:
            self._set_states(
                {
                    "supervisor": "loading",
                    "agent": "pending",
                    "worker": "pending",
                }
            )
        elif "构建" in text:
            self._set_states(
                {
                    "supervisor": "ready",
                    "agent": "loading",
                    "worker": "loading",
                }
            )
        elif "启动后台" in text or "初始化数据库" in text:
            self._set_states(
                {
                    "supervisor": "loading",
                    "agent": "pending",
                    "worker": "pending",
                }
            )
        else:
            self._set_states(
                {
                    "supervisor": "loading",
                    "agent": "pending",
                    "worker": "pending",
                }
            )
        self.update()

    def _set_states(self, states: dict[str, str]) -> None:
        """批量应用模块状态并重新计算兜底目标。"""
        for module, status in states.items():
            if module in self._module_states:
                self._module_states[module] = status
        self._recompute_target()

    def _apply_module_status(self, module: str, status: str) -> None:
        """在主线程应用模块状态。"""
        self._module_states[module] = status
        self._recompute_target()
        self.update()

    def _apply_progress(self, progress: float, message: object) -> None:
        """在主线程应用目标进度。"""
        self._manual_progress = True
        self._target = progress
        if isinstance(message, str) and message:
            self._message = message
        self.update()

    def _recompute_target(self) -> None:
        """按阶段权重计算兜底目标进度。"""
        if all(status == "ready" for status in self._module_states.values()):
            self._target = 1.0
            if not self._error:
                self._message = "所有服务已就绪，正在进入终端…"
                self._finish_on_ready = True
            return
        self._finish_on_ready = False
        if self._manual_progress:
            return
        score = sum(
            _MODULE_WEIGHTS[name]
            * (1.0 if status == "ready" else 0.45 if status == "loading" else 0.0)
            for name, status in self._module_states.items()
        )
        self._target = min(0.92, 0.06 + score * 0.86)

    def _apply_finish(self, callback: object) -> None:
        """在主线程启动就绪退场。"""
        if self._closing:
            return
        if callable(callback):
            self._finish_callback = callback
        self._finish_on_ready = True
        self._manual_progress = True
        self._error = False
        self._module_states = {name: "ready" for name in _MODULE_LABELS}
        self._target = 1.0
        self._message = "所有服务已就绪，正在进入终端…"
        if not self._timer.isActive():
            self._last_tick = time.monotonic()
            self._timer.start()
        if self._progress >= 0.995:
            self._schedule_exit()
        self.update()

    def _tick(self) -> None:
        """统一驱动进度缓动与所有微动效。"""
        now = time.monotonic()
        delta = min(0.1, now - self._last_tick)
        self._last_tick = now
        if not self._closing:
            self._phase += delta
            self._progress += (self._target - self._progress) * min(
                1.0,
                delta * 5.0,
            )
            self._progress = max(0.0, min(1.0, self._progress))
            if abs(self._target - self._progress) < 0.0005:
                self._progress = self._target
            if self._finish_on_ready and self._progress >= 0.995:
                self._schedule_exit()
        self.update()

    def _schedule_exit(self) -> None:
        """停顿 150ms 后开始淡出。"""
        if self._exit_scheduled or self._closing:
            return
        self._exit_scheduled = True
        if not self._error:
            self._message = "所有服务已就绪，正在进入终端…"
        QTimer.singleShot(150, self._start_fade)

    def _start_fade(self) -> None:
        """启动 200ms 淡出动画。"""
        if self._closing:
            return
        self._closing = True
        self._timer.stop()
        self._exit.stop()
        self._exit.setStartValue(self.windowOpacity())
        self._exit.start()

    def _on_exited(self) -> None:
        """关闭启动页并执行回调。"""
        self.close()
        callback = self._finish_callback
        self._finish_callback = None
        if callback is not None:
            callback()

    def _center(self) -> None:
        """居中到主屏幕可用区域。"""
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        geometry = screen.availableGeometry()
        self.move(
            geometry.center().x() - self.width() // 2,
            geometry.center().y() - self.height() // 2,
        )

    def showEvent(self, event: QShowEvent) -> None:
        """显示时启动入场动画与帧定时器。"""
        super().showEvent(event)
        self._center()
        if not self._entered:
            self._entered = True
            self.setWindowOpacity(0.0)
            self._entry.start()
        if not self._timer.isActive():
            self._last_tick = time.monotonic()
            self._timer.start()

    def closeEvent(self, event: QCloseEvent) -> None:
        """关闭时停止定时器与动画。"""
        self._timer.stop()
        self._entry.stop()
        self._exit.stop()
        super().closeEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        """绘制卡片、品牌、状态胶囊与进度条。"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        card_path = QPainterPath()
        card_path.addRoundedRect(_CARD, _CARD_RADIUS, _CARD_RADIUS)

        self._draw_shadow(painter)
        self._draw_card(painter, card_path)
        painter.save()
        painter.setClipPath(card_path)
        self._draw_decorations(painter)
        self._draw_fade(painter)
        self._draw_brand(painter)
        self._draw_modules(painter)
        self._draw_footer(painter)
        painter.restore()

        painter.setPen(QPen(QColor(148, 163, 184, 56), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(card_path)

    def _draw_shadow(self, painter: QPainter) -> None:
        """绘制多层柔和投影。"""
        for offset, alpha in ((4, 22), (7, 16), (11, 12), (15, 8)):
            rect = _CARD.adjusted(-offset, -offset + 2, offset, offset + 4)
            path = QPainterPath()
            path.addRoundedRect(rect, _CARD_RADIUS + offset, _CARD_RADIUS + offset)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, alpha))
            painter.drawPath(path)

    def _draw_card(self, painter: QPainter, path: QPainterPath) -> None:
        """绘制卡片深蓝黑渐变。"""
        gradient = QLinearGradient(_CARD.topLeft(), _CARD.bottomRight())
        gradient.setColorAt(0.0, _CARD_TOP)
        gradient.setColorAt(1.0, _CARD_BOTTOM)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(gradient)
        painter.drawPath(path)

    def _draw_decorations(self, painter: QPainter) -> None:
        """绘制右侧网格、K 线、曲线与流动光点。"""
        area = QRectF(
            _CARD.left() + _CARD.width() * 0.42,
            _CARD.top(),
            _CARD.width() * 0.58,
            _CARD.height(),
        )
        painter.save()
        painter.setClipRect(area)

        grid_pen = QPen(QColor(56, 189, 248, 22), 1)
        painter.setPen(grid_pen)
        step = 26
        x = int(area.left())
        while x < area.right():
            painter.drawLine(
                QPointF(x, area.top()),
                QPointF(x, area.bottom()),
            )
            x += step
        y = int(area.top())
        while y < area.bottom():
            painter.drawLine(
                QPointF(area.left(), y),
                QPointF(area.right(), y),
            )
            y += step

        candle_data = (
            (0.08, 0.56, 0.52, 0.60, 0.48),
            (0.15, 0.54, 0.50, 0.58, 0.46),
            (0.22, 0.51, 0.49, 0.55, 0.45),
            (0.29, 0.49, 0.45, 0.53, 0.41),
            (0.36, 0.48, 0.44, 0.51, 0.39),
            (0.43, 0.44, 0.50, 0.52, 0.40),
            (0.50, 0.50, 0.46, 0.54, 0.42),
            (0.57, 0.46, 0.42, 0.50, 0.38),
            (0.64, 0.43, 0.38, 0.47, 0.34),
            (0.71, 0.38, 0.34, 0.43, 0.30),
            (0.78, 0.35, 0.30, 0.39, 0.26),
            (0.85, 0.30, 0.25, 0.34, 0.21),
            (0.92, 0.25, 0.18, 0.30, 0.14),
        )
        for index, (fx, open_y, close_y, high_y, low_y) in enumerate(candle_data):
            color = QColor(56, 189, 248, 82) if close_y < open_y else QColor(37, 99, 235, 70)
            if index == len(candle_data) - 1:
                color.setAlpha(132)
            cx = area.left() + fx * area.width()
            top = area.top() + min(open_y, close_y) * area.height()
            bottom = area.top() + max(open_y, close_y) * area.height()
            painter.setPen(QPen(color, 1))
            painter.drawLine(
                QPointF(cx, area.top() + high_y * area.height()),
                QPointF(cx, area.top() + low_y * area.height()),
            )
            painter.fillRect(QRectF(cx - 2.5, top, 5.0, max(bottom - top, 1.5)), color)

        curves = (
            self._curve_path(area, 0.83, 0.62, 0.58, 0.42, 0.36, 0.22),
            self._curve_path(area, 0.93, 0.76, 0.70, 0.54, 0.56, 0.34),
        )
        curve_pen = QPen(QColor(56, 189, 248, 105), 1.4)
        curve_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        for path in curves:
            painter.setPen(curve_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)

        for index, path in enumerate(curves):
            for percent in (0.24, 0.55, 0.82):
                point = path.pointAtPercent(percent)
                glow = QRadialGradient(point, 9)
                glow.setColorAt(0.0, QColor(56, 189, 248, 90))
                glow.setColorAt(1.0, QColor(56, 189, 248, 0))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(glow)
                painter.drawEllipse(point, 9, 9)
                painter.setBrush(QColor(103, 232, 249, 180))
                painter.drawEllipse(point, 2.2, 2.2)

            travel = (self._phase * 0.055 + index * 0.37) % 1.0
            point = path.pointAtPercent(travel)
            glow = QRadialGradient(point, 16)
            glow.setColorAt(0.0, QColor(103, 232, 249, 130))
            glow.setColorAt(1.0, QColor(56, 189, 248, 0))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(glow)
            painter.drawEllipse(point, 16, 16)
            painter.setBrush(QColor(224, 242, 254, 220))
            painter.drawEllipse(point, 2.6, 2.6)

        painter.restore()

    @staticmethod
    def _curve_path(
        area: QRectF,
        x0: float,
        y0: float,
        c1x: float,
        c1y: float,
        c2x: float,
        c2y: float,
    ) -> QPainterPath:
        """构造一条装饰用上升贝塞尔曲线。"""
        path = QPainterPath()
        path.moveTo(area.left() + x0 * area.width(), area.top() + y0 * area.height())
        path.cubicTo(
            area.left() + c1x * area.width(),
            area.top() + c1y * area.height(),
            area.left() + c2x * area.width(),
            area.top() + c2y * area.height(),
            area.left() + 0.99 * area.width(),
            area.top() + 0.12 * area.height(),
        )
        return path

    def _draw_fade(self, painter: QPainter) -> None:
        """左侧渐变淡出，保证文字区域可读。"""
        gradient = QLinearGradient(_CARD.left() + 120, 0, _CARD.right(), 0)
        gradient.setColorAt(0.0, QColor(11, 15, 25, 255))
        gradient.setColorAt(0.38, QColor(11, 15, 25, 205))
        gradient.setColorAt(0.68, QColor(11, 15, 25, 120))
        gradient.setColorAt(1.0, QColor(11, 15, 25, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(gradient)
        painter.drawRect(
            QRectF(
                _CARD.left() + 120,
                _CARD.top(),
                _CARD.width() - 120,
                _CARD.height(),
            )
        )

    def _draw_brand(self, painter: QPainter) -> None:
        """绘制 Logo、标题、版本胶囊与副标题。"""
        logo_rect = QRectF(_CARD.left() + 28, _CARD.top() + 28, 64, 64)
        center = logo_rect.center()

        breath = 0.5 + 0.5 * math.sin(self._phase * 2 * math.pi / 2.6)
        for radius, alpha in ((54, 16), (43, 22), (33, 28)):
            glow = QRadialGradient(center, radius)
            glow.setColorAt(0.0, QColor(56, 189, 248, int(alpha + 10 * breath)))
            glow.setColorAt(1.0, QColor(56, 189, 248, 0))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(glow)
            painter.drawEllipse(center, radius, radius)

        logo = logo_pixmap(64)
        painter.save()
        clip = QPainterPath()
        clip.addRoundedRect(logo_rect, 16, 16)
        painter.setClipPath(clip)
        painter.drawPixmap(logo_rect, logo, QRectF(logo.rect()))
        painter.restore()
        painter.setPen(QPen(QColor(148, 163, 184, 76), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(logo_rect, 16, 16)

        title_font = QFont("Microsoft YaHei UI")
        title_font.setPixelSize(25)
        title_font.setWeight(QFont.Weight.Bold)
        painter.setFont(title_font)
        painter.setPen(_TEXT)
        title_rect = QRectF(
            logo_rect.right() + 18,
            _CARD.top() + 30,
            330,
            34,
        )
        painter.drawText(
            title_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            "AstraTrade AI",
        )

        metrics = QFontMetricsF(title_font)
        pill_x = title_rect.left() + metrics.horizontalAdvance("AstraTrade AI") + 10
        version_font = QFont("Microsoft YaHei UI")
        version_font.setPixelSize(11)
        version_font.setWeight(QFont.Weight.DemiBold)
        version_metrics = QFontMetricsF(version_font)
        pill_width = max(58.0, version_metrics.horizontalAdvance(self._version) + 18.0)
        pill_rect = QRectF(pill_x, title_rect.center().y() - 11, pill_width, 22)
        painter.setPen(QPen(QColor(56, 189, 248, 95), 1))
        painter.setBrush(QColor(56, 189, 248, 30))
        painter.drawRoundedRect(pill_rect, 11, 11)
        painter.setFont(version_font)
        painter.setPen(_ACCENT)
        painter.drawText(
            pill_rect,
            Qt.AlignmentFlag.AlignCenter,
            self._version,
        )

        subtitle_font = QFont("Microsoft YaHei UI")
        subtitle_font.setPixelSize(13)
        painter.setFont(subtitle_font)
        painter.setPen(_MUTED)
        painter.drawText(
            QRectF(logo_rect.right() + 20, _CARD.top() + 64, 320, 22),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            "本地 AI 自动交易终端",
        )

    def _draw_modules(self, painter: QPainter) -> None:
        """绘制三个服务就绪状态胶囊。"""
        font = QFont("Microsoft YaHei UI")
        font.setPixelSize(12)
        font.setWeight(QFont.Weight.Medium)
        painter.setFont(font)
        metrics = QFontMetricsF(font)

        x = _CARD.left() + 28
        y = _CARD.top() + 148
        height = 38
        for name in _MODULE_ORDER:
            label = _MODULE_LABELS[name]
            status = self._module_states[name]
            width = 34 + metrics.horizontalAdvance(label) + 14
            rect = QRectF(x, y, width, height)
            self._draw_module_pill(painter, rect, status, label)
            x += width + 10

    def _draw_module_pill(
        self,
        painter: QPainter,
        rect: QRectF,
        status: str,
        label: str,
    ) -> None:
        """绘制单个模块胶囊。"""
        if status == "loading":
            border = QColor(56, 189, 248, 115)
            text_color = QColor("#E2E8F0")
        elif status == "ready":
            border = QColor(148, 163, 184, 54)
            text_color = QColor("#E2E8F0")
        else:
            border = QColor(148, 163, 184, 38)
            text_color = _PENDING_TEXT

        painter.setPen(QPen(border, 1))
        painter.setBrush(QColor(255, 255, 255, 10))
        painter.drawRoundedRect(rect, 8, 8)

        center = QPointF(rect.left() + 18, rect.center().y())
        if status == "ready":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(_GREEN)
            painter.drawEllipse(center, 7.5, 7.5)
            check = QPen(QColor("#FFFFFF"), 1.6)
            check.setCapStyle(Qt.PenCapStyle.RoundCap)
            check.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(check)
            painter.drawLine(
                QPointF(center.x() - 3.4, center.y()),
                QPointF(center.x() - 0.8, center.y() + 2.6),
            )
            painter.drawLine(
                QPointF(center.x() - 0.8, center.y() + 2.6),
                QPointF(center.x() + 3.8, center.y() - 2.8),
            )
        elif status == "loading":
            pulse = (self._phase * 0.85) % 1.0
            for ring in range(3):
                progress = (pulse + ring / 3) % 1.0
                radius = 4.0 + progress * 10.0
                ring_color = QColor(56, 189, 248, int(80 * (1.0 - progress)))
                painter.setPen(QPen(ring_color, 1))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(center, radius, radius)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(_BLUE)
            painter.drawEllipse(center, 4.2, 4.2)
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(_PENDING_DOT)
            painter.drawEllipse(center, 3.5, 3.5)

        painter.setPen(text_color)
        painter.drawText(
            QRectF(rect.left() + 32, rect.top(), rect.width() - 38, rect.height()),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            label,
        )

    def _draw_footer(self, painter: QPainter) -> None:
        """绘制状态文案、百分比与渐变进度条。"""
        message_font = QFont("Microsoft YaHei UI")
        message_font.setPixelSize(13)
        painter.setFont(message_font)
        painter.setPen(QColor("#F87171") if self._error else _SOFT_TEXT)
        painter.drawText(
            QRectF(
                _CARD.left() + 28,
                _CARD.bottom() - 66,
                _CARD.width() - 150,
                24,
            ),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self._message,
        )

        percent_font = QFont("Segoe UI")
        percent_font.setPixelSize(17)
        percent_font.setWeight(QFont.Weight.Bold)
        painter.setFont(percent_font)
        painter.setPen(_ACCENT)
        painter.drawText(
            QRectF(
                _CARD.right() - 130,
                _CARD.bottom() - 68,
                102,
                26,
            ),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            f"{round(self._progress * 100)}%",
        )

        track = QRectF(
            _CARD.left() + 28,
            _CARD.bottom() - 34,
            _CARD.width() - 56,
            6,
        )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(148, 163, 184, 42))
        painter.drawRoundedRect(track, 3, 3)

        if self._progress <= 0.001:
            return

        fill_width = max(6.0, track.width() * self._progress)
        fill = QRectF(track.left(), track.top(), fill_width, track.height())
        fill_path = QPainterPath()
        fill_path.addRoundedRect(fill, 3, 3)
        gradient = QLinearGradient(fill.topLeft(), fill.topRight())
        gradient.setColorAt(0.0, _BLUE)
        gradient.setColorAt(0.55, _ACCENT)
        gradient.setColorAt(1.0, _CYAN)
        painter.setBrush(gradient)
        painter.drawPath(fill_path)

        glow = QRadialGradient(
            QPointF(fill.right(), fill.center().y()),
            18,
        )
        glow.setColorAt(0.0, QColor(103, 232, 249, 105))
        glow.setColorAt(1.0, QColor(103, 232, 249, 0))
        painter.setBrush(glow)
        painter.drawEllipse(
            QPointF(fill.right(), fill.center().y()),
            18,
            12,
        )

        painter.save()
        painter.setClipPath(fill_path)
        shimmer_x = track.left() - 80 + ((self._phase % 1.8) / 1.8) * (track.width() + 160)
        shimmer = QLinearGradient(shimmer_x, 0, shimmer_x + 80, 0)
        shimmer.setColorAt(0.0, QColor(255, 255, 255, 0))
        shimmer.setColorAt(0.5, QColor(255, 255, 255, 110))
        shimmer.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(shimmer)
        painter.drawRect(fill)
        painter.restore()


class StartupLoading(AstraSplashScreen):
    """兼容 launcher 旧接口的启动页。"""


__all__ = ["AstraSplashScreen", "StartupLoading"]
