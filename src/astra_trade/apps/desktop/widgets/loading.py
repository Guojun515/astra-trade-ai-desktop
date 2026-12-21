"""全局通用 Loading 组件：旋转指示器、加载按钮与遮罩层。

所有组件均使用 ``QPainter`` 自绘，颜色来自主题主色，
避免引入图片资源或在业务页面里重复实现等待效果。
"""

from __future__ import annotations

from PySide6.QtCore import Property, QEvent, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

DEFAULT_LOADING_COLOR = "#2563EB"


class LoadingSpinner(QWidget):
    """平滑旋转的圆弧指示器。"""

    def __init__(
        self,
        size: int = 16,
        color: str = DEFAULT_LOADING_COLOR,
        parent: QWidget | None = None,
        *,
        line_width: float = 2.0,
        interval_ms: int = 40,
    ) -> None:
        """创建指示器。

        Args:
            size: 组件边长（px），常用 14 / 16 / 24。
            color: 圆弧颜色，默认主题主色。
            parent: 父控件。
            line_width: 线宽（px）。
            interval_ms: 刷新间隔，默认 40ms（约 25fps）。
        """
        super().__init__(parent)
        self.setObjectName("LoadingSpinner")
        self._color = QColor(color)
        self._line_width = max(1.0, line_width)
        self._angle = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(max(16, interval_ms))
        self._timer.timeout.connect(self._advance)
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def start(self) -> None:
        """开始旋转。"""
        if not self._timer.isActive():
            self._timer.start()

    def stop(self) -> None:
        """停止旋转并重绘静止帧。"""
        self._timer.stop()
        self.update()

    def is_running(self) -> bool:
        """当前是否正在旋转。"""
        return self._timer.isActive()

    def _get_color(self) -> QColor:
        """当前圆弧颜色（供 QSS ``qproperty-loadingColor`` 读取）。"""
        return QColor(self._color)

    def _set_color(self, color: QColor | str) -> None:
        """设置圆弧颜色（供 QSS ``qproperty-loadingColor`` 写入）。"""
        value = QColor(color)
        if not value.isValid() or value == self._color:
            return
        self._color = value
        self.update()

    # 全局 QSS 通过该属性下发布主色：主题切换重刷样式表时自动跟随，无需页面逐个监听。
    loadingColor = Property(QColor, _get_color, _set_color)

    def set_color(self, color: str) -> None:
        """切换圆弧颜色。"""
        self._set_color(color)

    def sizeHint(self) -> QSize:
        """默认尺寸。"""
        return QSize(self.width(), self.height())

    def showEvent(self, event: QEvent) -> None:
        """显示时自动开始旋转。"""
        super().showEvent(event)
        self.start()

    def hideEvent(self, event: QEvent) -> None:
        """隐藏时停止计时器，避免后台空转。"""
        super().hideEvent(event)
        self._timer.stop()

    def _advance(self) -> None:
        """每次刷新旋转 30 度。"""
        self._angle = (self._angle + 30.0) % 360.0
        self.update()

    def paintEvent(self, event: QEvent) -> None:
        """绘制 270 度圆弧。"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(self._color, self._line_width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        inset = self._line_width / 2.0 + 0.5
        rect = QRectF(self.rect()).adjusted(inset, inset, -inset, -inset)
        start_angle = int((90.0 - self._angle) * 16)
        painter.drawArc(rect, start_angle, -270 * 16)


class LoadingButton(QPushButton):
    """加载态按钮：禁用防连点，并在文案左侧绘制旋转指示器。"""

    def __init__(
        self,
        text: str = "",
        parent: QWidget | None = None,
        *,
        spinner_size: int = 14,
        color: str = DEFAULT_LOADING_COLOR,
    ) -> None:
        """创建加载按钮。

        Args:
            text: 常态文案。
            parent: 父控件。
            spinner_size: 指示器尺寸。
            color: 指示器颜色；主按钮可传 ``on_accent``。
        """
        super().__init__(text, parent)
        self._original_text = text
        self._loading = False
        self._was_enabled = True
        self._spinner = LoadingSpinner(spinner_size, color, self)
        self._spinner.hide()

    def set_loading(self, loading: bool, text: str | None = None) -> None:
        """切换加载状态。

        Args:
            loading: True 进入加载态；False 恢复常态文案与可用状态。
            text: 加载态文案，例如 ``分析中...``；缺省沿用原文案。
        """
        loading = bool(loading)
        if loading == self._loading:
            if loading and text:
                super().setText(text)
                self._place_spinner()
            return
        self._loading = loading
        if loading:
            self._was_enabled = self.isEnabled()
            self.setEnabled(False)
            super().setText(text or self._original_text)
            self._spinner.show()
            self._spinner.start()
            self._place_spinner()
            return
        self._spinner.stop()
        self._spinner.hide()
        super().setText(self._original_text)
        self.setEnabled(self._was_enabled)

    def is_loading(self) -> bool:
        """当前是否处于加载态。"""
        return self._loading

    def setText(self, text: str) -> None:
        """更新常态文案；加载态结束后恢复为该文案。"""
        self._original_text = text
        if not self._loading:
            super().setText(text)

    def resizeEvent(self, event: QEvent) -> None:
        """尺寸变化时重新摆放指示器。"""
        super().resizeEvent(event)
        self._place_spinner()

    def _place_spinner(self) -> None:
        """把指示器放在文字左侧，使整体视觉居中。"""
        if not self._loading:
            return
        size = self._spinner.width()
        text_width = self.fontMetrics().horizontalAdvance(self.text())
        gap = 6
        x = max(8.0, (self.width() - text_width - gap - size) / 2.0)
        y = (self.height() - size) / 2.0
        self._spinner.move(int(x), int(y))


class LoadingOverlay(QWidget):
    """半透明遮罩 + 居中指示器，用于表格或卡片整块刷新。

    遮罩底色、文字与旋转指示器主色由全局 QSS（``#LoadingOverlay``）按主题 token 提供，
    主题切换时随样式表重应用自动跟随，不在组件内硬编码。
    """

    def __init__(
        self,
        parent: QWidget,
        *,
        text: str = "正在加载…",
        color: str = DEFAULT_LOADING_COLOR,
        hint: str = "",
    ) -> None:
        """创建遮罩。

        Args:
            parent: 被覆盖的控件；遮罩会跟随其尺寸变化。
            text: 居中提示文案。
            color: 指示器颜色。
            hint: 提示文案下方的次要说明。
        """
        super().__init__(parent)
        self.setObjectName("LoadingOverlay")
        # 背景由 QSS 绘制，才能随主题切换自动更新。
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._spinner = LoadingSpinner(24, color, self)
        self._label = QLabel(text, self)
        self._label.setObjectName("LoadingOverlayText")
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._hint = QLabel(hint, self)
        self._hint.setObjectName("LoadingOverlayHint")
        self._hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._hint.setVisible(bool(hint))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addStretch(1)
        layout.addWidget(self._spinner, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self._label, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self._hint, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(1)

        parent.installEventFilter(self)
        self.setGeometry(parent.rect())
        self.hide()

    def show_overlay(self, text: str | None = None, *, spinner: bool = True) -> None:
        """显示遮罩。

        Args:
            text: 居中提示文案；``None`` 保留当前文案。
            spinner: 是否显示旋转指示器。主线程即将被同步重活阻塞时传
                ``False``，只保留静态文字提示，避免指示器停在某一帧上。
        """
        if text is not None:
            self._label.setText(text)
        parent = self.parentWidget()
        if parent is not None:
            self.setGeometry(parent.rect())
        self.show()
        self.raise_()
        if spinner:
            self._spinner.show()
            self._spinner.start()
        else:
            self._spinner.stop()
            self._spinner.hide()

    def hide_overlay(self) -> None:
        """隐藏遮罩并停止计时器。"""
        self._spinner.stop()
        self.hide()

    def set_color(self, color: str) -> None:
        """切换旋转指示器颜色。"""
        self._spinner.set_color(color)

    def eventFilter(self, watched: QWidget, event: QEvent) -> bool:
        """跟随父控件尺寸变化。"""
        parent = self.parentWidget()
        if watched is parent and event.type() in {
            QEvent.Type.Resize,
            QEvent.Type.Show,
        }:
            self.setGeometry(parent.rect())
            if self.isVisible():
                self.raise_()
        return super().eventFilter(watched, event)


__all__ = [
    "DEFAULT_LOADING_COLOR",
    "LoadingButton",
    "LoadingOverlay",
    "LoadingSpinner",
]
