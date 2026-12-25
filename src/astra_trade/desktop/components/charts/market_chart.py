"""pyqtgraph K 线图。

pyqtgraph 属于可选 UI 依赖；未安装时显示占位提示，不影响其余页面。

布局对齐 Java 版 ``MarketView.vue``（lightweight-charts）的做法：

- 蜡烛与成交量共用同一个画布与同一条时间轴，成交量按 ``scaleMargins``
  固定占据底部 18%，因此两者逐根对齐，不会因为两个独立视口宽度不同而错位；
- 视窗贴着右端时自动跟随新增 K 线，用户左移浏览历史后停止跟随，双击复位；
- 容器尺寸变化时重新适配可见根数（等价 ResizeObserver + fitContent）。
"""

from __future__ import annotations

import math
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QHideEvent,
    QPainter,
    QPalette,
    QPen,
    QResizeEvent,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from astra_trade.desktop.components.charts.countdown import (
    PERIOD_SECONDS,
    format_countdown,
    period_seconds,
    period_seconds_from_timestamps,
    remaining_seconds,
    supports_countdown,
)
from astra_trade.desktop.styles.tokens import ThemeTokens

_CHART_MIN_HEIGHT = 240
# 单根 K 线占用的目标像素宽度，用于按容器宽度换算可见根数。
_TARGET_SPACING = 10.0
_CANDLE_WIDTH = 0.55
# 主图均线周期与配色（MA5/MA10/MA20）。
_MA_PERIODS = (5, 10, 20)
_MA_COLORS = ("#F5A623", "#4A90E2", "#E0439C")
# Wilder ATR 指标周期与配色。
_ATR_PERIOD = 14
_ATR_COLOR = "#8B5CF6"
# Java 版 volumeSeries.priceScale().applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } })：
# 成交量固定占据画布底部 18%，价格区从 20% 起，两个系列互不遮挡。
_VOLUME_BAND = 0.18
_PRICE_BOTTOM = 0.20
# 右侧预留 5 根 K 线宽度（等价 lightweight-charts 的 rightOffset）。
_RIGHT_OFFSET = 5.0
_LEFT_MARGIN = 0.6
# 价签倒计时每秒刷新一次：即使期间没有新的 K 线推送也持续递减。
_COUNTDOWN_INTERVAL_MS = 1_000
# 最新价价签的最小宽度（像素）：只兜底倒计时跳字抖动，避免卡片过宽。
_LATEST_LABEL_MIN_WIDTH_PX = 72.0
# 倒计时数字用等宽字体，保证 ``04:33`` 这类文本宽度恒定。
# 字体名用单引号：style 属性本身是双引号包裹，内层再写双引号会被 HTML 解析截断。
_MONO_DIGITS_STYLE = "font-family:'Consolas','DejaVu Sans Mono','Courier New',monospace;"
# 悬浮详情卡片与主图边缘保持的留白，以及自动换边时的鼠标避让距离。
_TOOLTIP_MARGIN = 10.0
_TOOLTIP_AVOID_PAD = 28.0
# 右侧价格轴的最小宽度；实际宽度会按标签/刻度文本动态扩展，防止数字被裁切。
_RIGHT_AXIS_MIN_WIDTH = 112.0


class _KlineTooltip(QWidget):
    """K 线详情悬浮卡片：两列对齐、等宽数字右对齐、半透明圆角背景。"""

    _FIELDS = ("时间", "开", "高", "低", "收", "涨跌额", "涨跌幅", "振幅", "成交量")

    def __init__(self, tokens: ThemeTokens, parent: QWidget) -> None:
        """创建悬浮卡片。"""
        super().__init__(parent)
        self._tokens = tokens
        self._direction = "flat"
        self._color_signature = ""
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAutoFillBackground(False)
        grid = QGridLayout(self)
        grid.setContentsMargins(12, 10, 12, 10)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(5)
        self._key_labels: dict[str, QLabel] = {}
        self._value_labels: dict[str, QLabel] = {}
        value_font = QFont()
        value_font.setFamilies(["Consolas", "DejaVu Sans Mono", "Courier New"])
        value_font.setStyleHint(QFont.StyleHint.Monospace)
        for row, name in enumerate(self._FIELDS):
            key_label = QLabel(name, self)
            key_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            key_label.setWordWrap(False)
            key_label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
            value_label = QLabel("--", self)
            value_label.setFont(value_font)
            value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            value_label.setWordWrap(False)
            value_label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
            self._key_labels[name] = key_label
            self._value_labels[name] = value_label
            grid.addWidget(key_label, row, 0)
            grid.addWidget(value_label, row, 1)
        self._apply_styles()

    def value_font(self) -> QFont:
        """右侧数值列使用的等宽字体，供外部测量稳定列宽。"""
        return self._value_labels["时间"].font()

    def set_value_width(self, width: float) -> None:
        """统一右侧数值列的最小宽度，避免鼠标移动时卡片左右抖动。"""
        minimum = max(1, int(width + 0.999))
        for label in self._value_labels.values():
            label.setMinimumWidth(minimum)
        self.adjustSize()

    def update_values(self, values: dict[str, str], direction: str) -> None:
        """更新各字段文本与涨跌语义色。"""
        for name, text in values.items():
            label = self._value_labels.get(name)
            if label is not None and label.text() != text:
                label.setText(text)
        self._direction = direction
        self._apply_value_colors()
        self.adjustSize()

    def value_texts(self) -> dict[str, str]:
        """返回当前各字段显示文本，供测试与无障碍读取。"""
        return {name: label.text() for name, label in self._value_labels.items()}

    def set_theme(self, tokens: ThemeTokens) -> None:
        """主题切换后更新文字、边框与半透明底色。"""
        self._tokens = tokens
        self._color_signature = ""
        self._apply_styles()

    def _apply_styles(self) -> None:
        for label in self._key_labels.values():
            self._set_label_color(label, self._tokens.muted)
        self._apply_value_colors()

    def _apply_value_colors(self) -> None:
        tokens = self._tokens
        change_color = {
            "up": tokens.up,
            "down": tokens.down,
            "flat": tokens.muted,
        }.get(self._direction, tokens.text)
        signature = f"{tokens.text}|{change_color}"
        if signature == self._color_signature:
            return
        self._color_signature = signature
        for name, label in self._value_labels.items():
            color = change_color if name in {"涨跌额", "涨跌幅"} else tokens.text
            self._set_label_color(label, color)

    @staticmethod
    def _set_label_color(label: QLabel, color: str) -> None:
        """用调色板直接改文字颜色，避免主题切换时反复解析局部 QSS 造成卡顿。"""
        palette = label.palette()
        qcolor = QColor(color)
        palette.setColor(QPalette.ColorRole.WindowText, qcolor)
        palette.setColor(QPalette.ColorRole.Text, qcolor)
        label.setPalette(palette)

    def paintEvent(self, event: Any) -> None:
        """绘制半透明圆角卡片与 1px 细边框。"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        background = QColor(self._tokens.elevated)
        background.setAlpha(232 if self._tokens.name == "light" else 226)
        border = QColor(self._tokens.border)
        pen = QPen(border)
        pen.setWidthF(1.0)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.setBrush(background)
        painter.drawRoundedRect(rect, 8.0, 8.0)


class MarketChart(QWidget):
    """蜡烛图 + 成交量副图，带十字光标与真实时间轴。"""

    def __init__(self, tokens: ThemeTokens, parent: QWidget | None = None) -> None:
        """创建图表。"""
        super().__init__(parent)
        self.setMinimumHeight(_CHART_MIN_HEIGHT)
        self._tokens = tokens
        self._plot: Any | None = None
        self._candles: Any | None = None
        self._volume_item: Any | None = None
        self._latest: Any | None = None
        self._crosshair: Any | None = None
        self._time_axis: Any | None = None
        self._price_axis: Any | None = None
        self._right_axis: Any | None = None
        self._ma_items: list[Any] = []
        self._ma_values: dict[int, list[float]] = {}
        self._atr_values: list[float | None] = []
        self._visible_high: tuple[int, float] | None = None
        self._visible_low: tuple[int, float] | None = None
        self._visible_high_label: Any | None = None
        self._visible_low_label: Any | None = None
        self._data: list[tuple[int, Decimal, Decimal, Decimal, Decimal]] = []
        self._timestamps: list[int] = []
        self._volumes: list[float] = []
        self._hover_index: int | None = None
        self._hover_viewport_pos: Any | None = None
        self._hover_price: float | None = None
        self._tooltip: _KlineTooltip | None = None
        self._right_axis_width = _RIGHT_AXIS_MIN_WIDTH
        self._legend_enabled = True
        # 用户是否已手动把视窗移离右端；为 True 时不再自动跟随最新 K 线。
        self._manual_view = False
        # 价签第二行是收线倒计时，跟系统时钟每秒递减，故用定时器驱动重绘。
        self._latest_price: float | None = None
        self._latest_html = ""
        self._period_seconds = PERIOD_SECONDS["1m"]
        self._interval: str | None = None
        self._countdown_timer = QTimer(self)
        self._countdown_timer.setInterval(_COUNTDOWN_INTERVAL_MS)
        self._countdown_timer.timeout.connect(self._refresh_latest_label)

        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(6)

        self._legend = QLabel(self)
        self._legend.setObjectName("ChartLegend")
        self._legend.setTextFormat(Qt.TextFormat.RichText)
        self._legend.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Preferred,
        )
        self._legend.hide()
        self._hint = QLabel("滚轮缩放 · 拖动平移 · 双击复位", self)
        self._hint.setObjectName("Muted")
        self._hint.hide()
        legend_row = QHBoxLayout()
        legend_row.setContentsMargins(0, 0, 0, 0)
        legend_row.setSpacing(10)
        legend_row.addWidget(self._legend, 1)
        legend_row.addWidget(self._hint, 0, Qt.AlignmentFlag.AlignRight)
        self._layout.addLayout(legend_row)

        self._placeholder = QLabel("正在加载行情…", self)
        self._placeholder.setObjectName("Muted")
        self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._layout.addWidget(self._placeholder, 1)
        self._build()

    def _build(self) -> None:
        """延迟构建 pyqtgraph。"""
        try:
            import pyqtgraph as pg

            from astra_trade.desktop.components.charts.plot import (
                Crosshair,
                PriceAxis,
                RoundedInfLineLabel,
                TimeAxis,
                style_plot,
            )
        except ImportError:
            self._placeholder.setText("未安装 pyqtgraph，无法绘制 K 线")
            return

        pg.setConfigOptions(antialias=True)
        self._price_axis = PriceAxis(orientation="left")
        self._right_axis = PriceAxis(orientation="right")
        self._time_axis = TimeAxis(orientation="bottom")
        self._plot = pg.PlotWidget(
            axisItems={
                "left": self._price_axis,
                "right": self._right_axis,
                "bottom": self._time_axis,
            },
            parent=self,
        )

        style_plot(self._plot, self._tokens)
        self._plot.hideAxis("left")
        self._plot.showAxis("right")
        self._plot.hideAxis("top")

        self._plot.getViewBox().sigXRangeChanged.connect(self._on_x_range_changed)
        self._plot.getViewBox().sigYRangeChanged.connect(self._sync_right_axis)

        self._volume_item = _VolumeItem(self._tokens)
        self._plot.addItem(self._volume_item)
        self._candles = _CandleItem(self._tokens)
        self._plot.addItem(self._candles)
        self._crosshair = Crosshair(
            self._plot,
            self._tokens,
            right_axis=self._right_axis,
        )
        self._latest = pg.InfiniteLine(
            angle=0,
            movable=False,
            pen=pg.mkPen(
                self._tokens.accent,
                width=1,
                style=Qt.PenStyle.DashLine,
            ),
        )
        # 最新价价签显示两行（价格 + 收线倒计时），圆角略大一号更显得成一个胶囊。
        latest_fill, latest_text = _latest_label_colors(self._tokens)
        self._latest.label = RoundedInfLineLabel(
            self._latest,
            text=" ",
            # 价签覆盖右侧价格轴，不再占用蜡烛图绘图区。
            position=0.98,
            anchors=[(0, 0.5)],
            axis=self._right_axis,
            color=latest_text,
            fill=pg.mkBrush(latest_fill),
            border=pg.mkPen(self._tokens.border_strong),
            radius_px=7.0,
            min_width_px=_LATEST_LABEL_MIN_WIDTH_PX,
        )
        self._latest.label.setZValue(100)
        self._plot.addItem(self._latest, ignoreBounds=True)
        self._latest.label.detach_to_scene()
        self._latest.label.hide()
        self._latest.hide()

        for color in _MA_COLORS:
            item = pg.PlotDataItem(pen=pg.mkPen(color, width=1.2))
            self._plot.addItem(item)
            self._ma_items.append(item)

        # 可视区间最高/最低价标牌（挂在极值影线上下方，采用中性文字色避免与红绿蜡烛混淆）。
        self._visible_high_label = pg.TextItem(
            text="",
            color=self._tokens.muted,
            anchor=(0.5, 1.0),
        )
        self._visible_high_label.setZValue(50)
        self._visible_high_label.hide()
        self._plot.addItem(self._visible_high_label, ignoreBounds=True)
        self._visible_low_label = pg.TextItem(
            text="",
            color=self._tokens.muted,
            anchor=(0.5, 0.0),
        )
        self._visible_low_label.setZValue(50)
        self._visible_low_label.hide()
        self._plot.addItem(self._visible_low_label, ignoreBounds=True)

        self._plot.scene().sigMouseMoved.connect(self._on_mouse_moved)
        self._plot.getViewBox().sigResized.connect(self._on_view_resized)
        self._plot.viewport().installEventFilter(self)
        self._tooltip = _KlineTooltip(self._tokens, self._plot.viewport())
        self._tooltip.raise_()
        self._layout.addWidget(self._plot, 1)
        self._plot.hide()

    def eventFilter(self, watched: Any, event: Any) -> bool:
        """鼠标离开绘图区时隐藏十字光标；双击复位视窗。"""
        if self._plot is not None and watched is self._plot.viewport():
            if event.type() == QEvent.Type.Leave:
                self._clear_hover()
            elif event.type() == QEvent.Type.MouseButtonDblClick:
                self._reset_view()
                return True
        return super().eventFilter(watched, event)

    def _on_mouse_moved(self, scene_pos: Any) -> None:
        """把鼠标位置映射为 K 线索引并更新十字光标、悬浮卡片与动态价格标签。"""
        if self._plot is None or self._crosshair is None or not self._data:
            return
        view = self._plot.getViewBox()
        if not view.sceneBoundingRect().contains(scene_pos):
            self._clear_hover()
            return
        view_pos = view.mapSceneToView(scene_pos)
        index = round(view_pos.x())
        if not 0 <= index < len(self._data):
            self._clear_hover()
            return
        self._hover_index = index
        self._hover_price = float(view_pos.y())
        self._hover_viewport_pos = self._plot.mapFromScene(scene_pos)
        self._crosshair.show()
        self._crosshair.set_position(index, view_pos.y())
        self._crosshair.set_time_text(self._time_text(index))
        self._crosshair.set_price_html(self._cursor_price_html(self._hover_price))
        self._update_legend(index)
        self._update_tooltip(index)
        self._ensure_right_axis_width()

    def _clear_hover(self) -> None:
        """隐藏十字光标、悬浮卡片与动态价格标签，并恢复最新一根 K 线的读数。"""
        if self._crosshair is not None:
            self._crosshair.hide()
        if self._tooltip is not None:
            self._tooltip.hide()
        self._hover_index = None
        self._hover_viewport_pos = None
        self._hover_price = None
        if self._data:
            self._update_legend(len(self._data) - 1)

    def _time_text(self, index: int) -> str:
        """索引对应的时间文本。"""
        if 0 <= index < len(self._timestamps) and self._timestamps[index] > 0:
            moment = datetime.fromtimestamp(self._timestamps[index] / 1000)
            return moment.strftime("%Y-%m-%d %H:%M")
        return f"#{index}"

    def _tooltip_time_text(self, index: int) -> str:
        """悬浮卡片时间：日线及以上显示日期，日内显示 MM-DD HH:mm。"""
        if 0 <= index < len(self._timestamps) and self._timestamps[index] > 0:
            moment = datetime.fromtimestamp(self._timestamps[index] / 1000)
            if self._period_seconds >= 86_400:
                return moment.strftime("%Y-%m-%d")
            return moment.strftime("%m-%d %H:%M")
        return f"#{index}"

    def _cursor_price_html(self, price: float) -> str:
        """光标价格标签两行 HTML：精确价格 + 相对最新价的涨跌幅偏离。"""
        latest = self._latest_price
        if latest is None or latest <= 0:
            latest = float(self._data[-1][4]) if self._data else price
        pct = ((price - latest) / latest * 100.0) if latest else 0.0
        sign = "+" if pct >= 0 else ""
        pct_text = f"{sign}{pct:.2f}%"
        if pct > 0:
            pct_color = self._tokens.up
        elif pct < 0:
            pct_color = self._tokens.down
        else:
            pct_color = "#CBD5E1"
        return (
            f'<span style="font-size:10pt;">{_format_price(price)}</span>'
            f'<br><span style="font-size:9pt; color:{pct_color}; {_MONO_DIGITS_STYLE}">'
            f"{pct_text}</span>"
        )

    def _tooltip_values(self, index: int) -> tuple[dict[str, str], str]:
        """生成悬浮卡片各字段文本与涨跌方向。"""
        _, open_d, high_d, low_d, close_d = self._data[index]
        open_value = float(open_d)
        high_value = float(high_d)
        low_value = float(low_d)
        close_value = float(close_d)
        change = close_value - open_value
        change_pct = (change / open_value * 100.0) if open_value else 0.0
        amplitude = ((high_value - low_value) / open_value * 100.0) if open_value else 0.0
        change_sign = "+" if change >= 0 else "-"
        pct_sign = "+" if change_pct >= 0 else ""
        volume = self._volumes[index] if index < len(self._volumes) else 0.0
        direction = "up" if close_value >= open_value else "down"
        values = {
            "时间": self._tooltip_time_text(index),
            "开": _format_price(open_value),
            "高": _format_price(high_value),
            "低": _format_price(low_value),
            "收": _format_price(close_value),
            "涨跌额": f"{change_sign}{_format_price(abs(change))}",
            "涨跌幅": f"{pct_sign}{change_pct:.2f}%",
            "振幅": f"{amplitude:.2f}%",
            "成交量": _compact(volume),
        }
        return values, direction

    def _update_tooltip(self, index: int) -> None:
        """刷新并显示悬浮卡片，自动避开鼠标所在区域与画布边界。"""
        if self._tooltip is None:
            return
        values, direction = self._tooltip_values(index)
        self._tooltip.update_values(values, direction)
        self._tooltip.adjustSize()
        self._position_tooltip()
        self._tooltip.show()
        self._tooltip.raise_()

    def _plot_viewport_rect(self) -> QRectF:
        """主图绘图区在当前视口坐标中的矩形。"""
        if self._plot is None:
            return QRectF()
        view = self._plot.getViewBox()
        scene_rect = view.sceneBoundingRect()
        top_left = self._plot.mapFromScene(scene_rect.topLeft())
        bottom_right = self._plot.mapFromScene(scene_rect.bottomRight())
        return QRectF(
            min(top_left.x(), bottom_right.x()),
            min(top_left.y(), bottom_right.y()),
            abs(bottom_right.x() - top_left.x()),
            abs(bottom_right.y() - top_left.y()),
        )

    def _position_tooltip(self) -> None:
        """默认停靠左上角；鼠标进入左半区靠近卡片时切到右上角，并钳制在画布内。"""
        if self._tooltip is None or self._plot is None:
            return
        rect = self._plot_viewport_rect()
        if rect.width() <= 0 or rect.height() <= 0:
            return
        self._tooltip.adjustSize()
        width = float(self._tooltip.width())
        height = float(self._tooltip.height())
        margin = _TOOLTIP_MARGIN
        top_y = rect.top() + margin
        left_x = rect.left() + margin
        right_x = rect.right() - width - margin
        x = left_x
        cursor = self._hover_viewport_pos
        if cursor is not None:
            mx = float(cursor.x())
            my = float(cursor.y())
            near_left_card = (
                mx <= rect.center().x()
                and mx >= left_x - _TOOLTIP_AVOID_PAD
                and mx <= left_x + width + _TOOLTIP_AVOID_PAD
                and my <= top_y + height + _TOOLTIP_AVOID_PAD
            )
            if near_left_card:
                x = right_x
        min_x = rect.left() + 2.0
        max_x = max(min_x, rect.right() - width - 2.0)
        min_y = rect.top() + 2.0
        max_y = max(min_y, rect.bottom() - height - 2.0)
        x = min(max(x, min_x), max_x)
        y = min(max(top_y, min_y), max_y)
        self._tooltip.move(round(x), round(y))

    def _refresh_tooltip_widths(self) -> None:
        """按当前字体与数据范围预先算好悬浮卡片数值列宽，避免移动时抖动。"""
        if self._tooltip is None:
            return
        metrics = QFontMetrics(self._tooltip.value_font())
        time_sample = "0000-00-00" if self._period_seconds >= 86_400 else "00-00 00:00"
        widths = {"时间": float(metrics.horizontalAdvance(time_sample))}
        if self._data:
            prices: list[float] = []
            max_change = 0.0
            max_pct = 0.0
            max_amplitude = 0.0
            for _, open_d, high_d, low_d, close_d in self._data:
                open_value = float(open_d)
                high_value = float(high_d)
                low_value = float(low_d)
                close_value = float(close_d)
                prices.extend((open_value, high_value, low_value, close_value))
                change = abs(close_value - open_value)
                max_change = max(max_change, change)
                if open_value:
                    max_pct = max(max_pct, abs(change / open_value * 100.0))
                    max_amplitude = max(
                        max_amplitude,
                        abs(high_value - low_value) / open_value * 100.0,
                    )
            price_samples = [_format_price(min(prices)), _format_price(max(prices))]
            price_width = max(metrics.horizontalAdvance(text) for text in price_samples)
            widths["开"] = float(price_width)
            widths["高"] = float(price_width)
            widths["低"] = float(price_width)
            widths["收"] = float(price_width)
            widths["涨跌额"] = float(metrics.horizontalAdvance("+" + _format_price(max_change)))
            widths["涨跌幅"] = float(metrics.horizontalAdvance(f"+{max_pct:.2f}%"))
            widths["振幅"] = float(metrics.horizontalAdvance(f"{max_amplitude:.2f}%"))
            max_volume = max(self._volumes, default=0.0)
            widths["成交量"] = float(metrics.horizontalAdvance(_compact(max_volume)))
        else:
            price_width = next(iter(widths.values()), 0.0)
            for name in ("开", "高", "低", "收", "涨跌额", "涨跌幅", "振幅", "成交量"):
                widths[name] = price_width
        self._tooltip.set_value_width(max(widths.values(), default=0.0) + 2.0)

    def _ensure_right_axis_width(self) -> None:
        """确保右轴宽度足以容纳最新价/倒计时、光标双行价签与刻度文本。"""
        if self._plot is None or self._right_axis is None:
            return
        required = _RIGHT_AXIS_MIN_WIDTH
        if self._latest is not None:
            required = max(
                required,
                float(self._latest.label.boundingRect().width()) + 12.0,
            )
        if self._crosshair is not None:
            cursor_label = self._crosshair.hline.label
            if cursor_label.isVisible():
                required = max(
                    required,
                    float(cursor_label.boundingRect().width()) + 12.0,
                )
        samples: list[float] = []
        if self._data:
            samples.append(float(self._data[-1][4]))
        if self._latest_price is not None:
            samples.append(self._latest_price)
        low, high = self._plot.getViewBox().viewRange()[1]
        samples.extend((low, high))
        if samples:
            metrics = QFontMetrics(self._right_axis.font())
            tick_width = max(metrics.horizontalAdvance(_format_price(v)) for v in samples)
            required = max(required, float(tick_width) + 18.0)
        width = int(required + 0.999)
        if width != self._right_axis_width:
            self._right_axis_width = width
            self._right_axis.setWidth(width)

    def _on_view_resized(self, *_args: Any) -> None:
        """绘图区尺寸变化时同步右轴标签位置、轴宽与悬浮卡片边界。"""
        if self._latest is not None:
            self._latest.label.updatePosition()
        if self._crosshair is not None:
            self._crosshair.vline.label.updatePosition()
            self._crosshair.hline.label.updatePosition()
        self._ensure_right_axis_width()
        if self._tooltip is not None and self._tooltip.isVisible():
            self._position_tooltip()

    def _update_legend(self, index: int) -> None:
        """在主图左上角更新 MA5/MA10/MA20 与 ATR14 数值。"""
        if not 0 <= index < len(self._data):
            return
        parts = []
        for period, color in zip(_MA_PERIODS, _MA_COLORS, strict=True):
            values = self._ma_values.get(period)
            if values is None or index >= len(values) or values[index] is None:
                continue
            parts.append(
                f'<span style="color:{color};">MA{period}: {_format_price(values[index])}</span>'
            )
        if index < len(self._atr_values) and self._atr_values[index] is not None:
            atr_val = self._atr_values[index]
            assert atr_val is not None
            parts.append(
                f'<span style="color:{_ATR_COLOR};">ATR{_ATR_PERIOD}: {_format_price(atr_val)}</span>'
            )
        self._legend.setText("&nbsp;&nbsp;&nbsp;".join(parts))

    def _update_visible_extrema_markers(
        self,
        high_point: tuple[int, float] | None,
        low_point: tuple[int, float] | None,
        x_start: float,
        x_end: float,
    ) -> None:
        """更新主图上可视区间最高点与最低点文字标牌，并在靠近左右边界时自动对齐。"""
        self._visible_high = high_point
        self._visible_low = low_point
        span = max(x_end - x_start, 1.0)
        for label, point, prefix, y_anchor in (
            (self._visible_high_label, high_point, "高 ", 1.0),
            (self._visible_low_label, low_point, "低 ", 0.0),
        ):
            if label is None:
                continue
            if point is None:
                label.hide()
                continue
            idx, price = point
            rel = (idx - x_start) / span
            x_anchor = 0.0 if rel < 0.12 else (1.0 if rel > 0.88 else 0.5)
            label.setAnchor((x_anchor, y_anchor))
            label.setText(f"{prefix}{_format_price(price)}")
            label.setPos(float(idx), price)
            if not label.isVisible():
                label.show()

    def _sync_right_axis(self, *_args: Any) -> None:
        """右侧价格轴与主图 y 轴保持同步。"""
        if self._plot is None or self._right_axis is None:
            return
        low, high = self._plot.getViewBox().viewRange()[1]
        self._right_axis.setRange(low, high)

    def _on_x_range_changed(self, *_args: Any) -> None:
        """视窗横向变化：刷新跟随标记并重算纵向比例。"""
        self._refresh_follow_flag()
        self._fit_visible_y()

    def _refresh_follow_flag(self) -> None:
        """右端是否仍贴着最新 K 线；不贴则视为用户手动浏览，停止自动跟随。"""
        if self._plot is None or not self._data:
            self._manual_view = False
            return
        _, high = self._plot.getViewBox().viewRange()[0]
        self._manual_view = high < self._right_edge(len(self._data)) - 1.5

    @staticmethod
    def _right_edge(count: int) -> float:
        """视窗右端应停在哪里（含右侧留白）。"""
        return count - 0.5 + _RIGHT_OFFSET

    def _fit_visible_y(self, *_args: Any) -> None:
        """根据当前可见 K 线自动调整价格范围，并给成交量留出底部带宽。"""
        if self._plot is None or not self._data:
            return
        x_start, x_end = self._plot.getViewBox().viewRange()[0]
        self._update_hint()
        start = max(0, int(x_start) - 1)
        end = min(len(self._data), int(x_end) + 2)
        if end <= start:
            return
        # 可视区间极值按中心落在 [x_start, x_end] 内的 K 线精确计算。
        vis_start = max(0, math.ceil(x_start))
        vis_end = min(len(self._data) - 1, math.floor(x_end))
        if vis_end < vis_start:
            vis_start = start
            vis_end = end - 1
        high_idx = max(range(vis_start, vis_end + 1), key=lambda i: float(self._data[i][2]))
        low_idx = min(range(vis_start, vis_end + 1), key=lambda i: float(self._data[i][3]))
        high_val = float(self._data[high_idx][2])
        low_val = float(self._data[low_idx][3])
        self._update_visible_extrema_markers(
            (high_idx, high_val),
            (low_idx, low_val),
            x_start,
            x_end,
        )
        lows = min(float(item[3]) for item in self._data[start:end])
        highs = max(float(item[2]) for item in self._data[start:end])
        padding = (highs - lows) * 0.08
        if padding <= 0:
            padding = max(abs(highs) * 0.005, 1e-9)
        price_low = lows - padding
        price_high = highs + padding
        price_span = max(price_high - price_low, 1e-12)
        # 价格只占上部 (1 - _PRICE_BOTTOM)，剩余部分留给成交量带。
        total = price_span / (1.0 - _PRICE_BOTTOM)
        y_low = price_low - total * _PRICE_BOTTOM
        y_high = y_low + total
        self._plot.setYRange(y_low, y_high, padding=0)
        if self._volume_item is not None:
            top_volume = max(self._volumes[start:end], default=0.0)
            self._volume_item.set_band(y_low, total * _VOLUME_BAND, top_volume)

    def set_klines(
        self,
        items: list[dict[str, Any]],
        *,
        reset_view: bool = False,
    ) -> None:
        """更新 K 线与成交量。

        Args:
            items: K 线字典列表。
            reset_view: 是否重置缩放/平移视窗；自动定时刷新时应保留。
        """
        if self._plot is None or self._candles is None or self._volume_item is None:
            if items:
                self._placeholder.setText("未安装 pyqtgraph，无法绘制 K 线")
            return

        old_count = len(self._data)
        old_low = 0.0
        old_high = 0.0
        if old_count:
            old_low, old_high = self._plot.getViewBox().viewRange()[0]

        ordered = sorted(items, key=lambda item: _as_int(item.get("open_time_ms")))
        self._timestamps = [_as_int(item.get("open_time_ms")) for item in ordered]
        self._data = [
            (
                index,
                _as_decimal(item.get("open")),
                _as_decimal(item.get("high")),
                _as_decimal(item.get("low")),
                _as_decimal(item.get("close")),
            )
            for index, item in enumerate(ordered)
        ]
        self._volumes = [_as_float(item.get("volume")) for item in ordered]

        if not self._data:
            self._show_empty()
            return

        self._placeholder.hide()
        self._legend.setVisible(self._legend_enabled)
        self._plot.show()
        if self._time_axis is not None:
            self._time_axis.set_timestamps(self._timestamps)

        self._refresh_period()
        self._refresh_tooltip_widths()
        self._candles.set_data(self._data)
        self._volume_item.set_data(self._data, self._volumes)
        self._refresh_ma()
        self._refresh_atr()
        if reset_view or old_count == 0:
            self._apply_default_window()
        else:
            self._restore_view(old_low, old_high, old_count)
        self._clear_hover()
        self._set_latest_price(float(self._data[-1][4]))
        self._update_legend(len(self._data) - 1)
        self._ensure_right_axis_width()

    def update_last_bar(self, data: dict[str, Any]) -> None:
        """用实时推送增量更新（或追加）最后一根 K 线。

        Args:
            data: ``open_time_ms/open/high/low/close/volume`` 字典。
        """
        if (
            self._plot is None
            or self._candles is None
            or self._volume_item is None
            or not self._data
        ):
            return
        open_time = _as_int(data.get("open_time_ms"))
        if open_time <= 0:
            return
        old_count = len(self._data)
        old_low, old_high = self._plot.getViewBox().viewRange()[0]
        last_time = self._timestamps[-1]
        row = (
            _as_decimal(data.get("open")),
            _as_decimal(data.get("high")),
            _as_decimal(data.get("low")),
            _as_decimal(data.get("close")),
        )
        if open_time == last_time:
            index = old_count - 1
            self._data[index] = (index, *row)
            self._volumes[index] = _as_float(data.get("volume"))
        elif open_time > last_time:
            # 新 K 线开盘：追加一根。
            index = old_count
            self._timestamps.append(open_time)
            self._data.append((index, *row))
            self._volumes.append(_as_float(data.get("volume")))
        else:
            return
        self._candles.set_data(self._data)
        self._volume_item.set_data(self._data, self._volumes)
        self._refresh_ma()
        self._refresh_atr()
        if self._time_axis is not None:
            self._time_axis.set_timestamps(self._timestamps)
        self._refresh_period()
        if open_time > last_time:
            self._refresh_tooltip_widths()
        # 视窗贴着右端时跟随新 K 线；用户已左移浏览历史则保持不动。
        self._restore_view(old_low, old_high, old_count)
        self._set_latest_price(float(row[3]))
        self._update_legend(len(self._data) - 1)
        if self._hover_index is not None:
            self._update_tooltip(self._hover_index)

    def _refresh_ma(self) -> None:
        """重算并绘制 MA 均线。"""
        closes = [float(row[4]) for row in self._data]
        for period, item in zip(_MA_PERIODS, self._ma_items, strict=True):
            values = _moving_average(closes, period)
            self._ma_values[period] = values
            points_x = [index for index, value in enumerate(values) if value is not None]
            points_y = [value for value in values if value is not None]
            if points_x:
                item.setData(points_x, points_y)
            else:
                item.clear()

    def _refresh_atr(self) -> None:
        """重算 Wilder 平滑 ATR 序列。"""
        self._atr_values = _atr_series(self._data, _ATR_PERIOD)

    def _restore_view(self, low: float, high: float, old_count: int) -> None:
        """刷新数据时保留用户视窗；贴着右端时跟随新增 K 线。"""
        if self._plot is None:
            return
        delta = len(self._data) - old_count
        if delta and high >= self._right_edge(old_count) - 1.5:
            low += delta
            high += delta
        span = high - low
        max_end = self._right_edge(len(self._data))
        if high > max_end:
            high = max_end
            low = max(-_LEFT_MARGIN, high - span)
        if low < -_LEFT_MARGIN:
            low = -_LEFT_MARGIN
            high = min(max_end, low + span)
        self._set_x_range(low, high)
        self._fit_visible_y()

    def _set_x_range(self, low: float, high: float) -> None:
        """设置横向视窗。"""
        if self._plot is None:
            return
        self._plot.setXRange(low, high, padding=0)

    def _default_window(self, count: int) -> int:
        """按图表宽度选择舒适的可见 K 线数量。"""
        if self._plot is None:
            return count
        available = max(self._plot.width() - 112, 240)
        bars = int(available / _TARGET_SPACING)
        return max(20, min(count, bars))

    def _apply_default_window(self) -> None:
        """把视窗定位到最近一段，其余数据可拖动查看。"""
        count = len(self._data)
        if self._plot is None or count == 0:
            return
        window = self._default_window(count)
        start = max(-_LEFT_MARGIN, count - window - 0.5)
        self._set_x_range(start, self._right_edge(count))
        self._fit_visible_y()
        self._sync_hint_visibility()

    def _update_hint(self) -> None:
        """按当前视窗更新操作提示。"""
        if self._plot is None:
            return
        low, high = self._plot.getViewBox().viewRange()[0]
        self._hint.setText(
            "拖动查看更早行情 · 滚轮缩放 · 双击复位"
            if high - low < len(self._data) - 2
            else "滚轮缩放 · 双击复位"
        )

    def _sync_hint_visibility(self) -> None:
        """窄卡片下隐藏操作提示，避免撑宽布局。"""
        self._hint.setVisible(self.width() >= 700 and bool(self._data))

    def resizeEvent(self, event: QResizeEvent) -> None:
        """窗口尺寸变化时重新适配视窗、图例、提示与悬浮层边界。"""
        super().resizeEvent(event)
        self._sync_hint_visibility()
        if self._data:
            index = self._hover_index if self._hover_index is not None else len(self._data) - 1
            self._update_legend(index)
            if not self._manual_view:
                # 子控件宽度在本次事件后才更新，延后一帧再按新宽度适配。
                QTimer.singleShot(0, self._apply_default_window)
        if self._tooltip is not None and self._tooltip.isVisible():
            self._position_tooltip()
        self._ensure_right_axis_width()

    def _reset_view(self) -> None:
        """双击复位到默认视窗。"""
        if self._data:
            self._apply_default_window()

    def zoom(self, factor: float) -> None:
        """以当前视窗中心缩放；factor < 1 放大，> 1 缩小。"""
        if self._plot is None or not self._data:
            return
        low, high = self._plot.getViewBox().viewRange()[0]
        center = (low + high) / 2
        span = (high - low) * factor
        span = max(12.0, min(span, len(self._data) + _RIGHT_OFFSET + 1.2))
        max_start = self._right_edge(len(self._data)) - span
        start = max(-_LEFT_MARGIN, min(center - span / 2, max_start))
        self._set_x_range(start, start + span)

    def set_legend_visible(self, visible: bool) -> None:
        """控制图表左上角均线数值条是否显示。"""
        self._legend_enabled = visible
        self._legend.setVisible(visible and bool(self._data))

    def set_last_price(self, value: object) -> None:
        """用 ticker 最新价更新价格线。"""
        try:
            number = float(Decimal(str(value)))
        except (InvalidOperation, TypeError, ValueError):
            return
        if self._plot is None or not self._data:
            return
        self._set_latest_price(number)

    def _set_latest_price(self, value: float) -> None:
        """更新最新价虚线与价签，并确保倒计时每秒刷新。"""
        if self._latest is None:
            return
        self._latest_price = value
        if not self._latest.isVisible():
            self._latest.show()
        if not self._latest.label.isVisible():
            self._latest.label.show()
        self._latest.setPos(value)
        # ``setPos`` 会让标签按模板重写成单行纯文本，这里强制重绘 HTML。
        self._latest_html = ""
        self._refresh_latest_label()
        self._start_countdown()
        if self._hover_price is not None and self._hover_index is not None:
            self._crosshair.set_price_html(self._cursor_price_html(self._hover_price))

    def _start_countdown(self) -> None:
        """启动每秒倒计时刷新；超日线周期或图表不可见时不启动。"""
        if not supports_countdown(self._period_seconds):
            self._stop_countdown()
            return
        if (
            self.isVisible()
            and self._latest_price is not None
            and not self._countdown_timer.isActive()
        ):
            self._countdown_timer.start()

    def _stop_countdown(self) -> None:
        """停止倒计时刷新。"""
        self._countdown_timer.stop()

    def set_period(self, interval: str) -> None:
        """切换周期时立即更新倒计时，无需等待新的 K 线快照。"""
        raw = str(interval).strip()
        if raw not in PERIOD_SECONDS and raw.lower() not in PERIOD_SECONDS:
            return
        seconds = period_seconds(raw)
        self._period_seconds = seconds
        self._interval = raw
        self._latest_html = ""
        self._refresh_tooltip_widths()
        if supports_countdown(seconds):
            self._refresh_latest_label()
            self._start_countdown()
        else:
            self._stop_countdown()
            self._refresh_latest_label()

    def _refresh_period(self) -> None:
        """按当前 K 线时间戳重算周期秒数（切换周期/交易对时立即生效）。"""
        if self._interval is not None:
            self._period_seconds = period_seconds(self._interval)
        else:
            self._period_seconds = period_seconds_from_timestamps(self._timestamps)

    def _refresh_latest_label(self) -> None:
        """把价签重绘为最新价 + 收线倒计时；超日线周期只显示单行最新价。

        ``InfLineLabel`` 只接受单行模板文本，而且 ``setPos`` 会按模板重写
        标签，所以这里直接设 HTML；文本未变化时跳过，避免每秒重复排版。
        """
        if self._latest is None or self._latest_price is None:
            return
        price_span = f'<span style="font-size:10px;">{_format_price(self._latest_price)}</span>'
        if supports_countdown(self._period_seconds):
            html = (
                f"{price_span}"
                f'<br><span style="font-size:9pt;{_MONO_DIGITS_STYLE}">'
                f"{self._countdown_text()}</span>"
            )
        else:
            html = price_span
        if html == self._latest_html:
            return
        self._latest_html = html
        self._latest.label.setHtml(html)
        self._latest.label.updatePosition()
        self._ensure_right_axis_width()

    def _countdown_text(self) -> str:
        """价签第二行：距离当前 K 线收线的倒计时（超日线周期不显示）。"""
        if not supports_countdown(self._period_seconds):
            return ""
        return format_countdown(self._remaining_seconds(), self._period_seconds)

    def _remaining_seconds(self) -> int:
        """距离当前 K 线收线的剩余秒数。"""
        last_open = self._timestamps[-1] / 1000 if self._timestamps else None
        return remaining_seconds(self._period_seconds, last_open)

    def showEvent(self, event: QShowEvent) -> None:
        """图表重新可见时恢复倒计时刷新。"""
        super().showEvent(event)
        if self._latest_price is not None:
            self._start_countdown()

    def hideEvent(self, event: QHideEvent) -> None:
        """图表隐藏时停表并清理悬浮层，避免后台空转与残留。"""
        self._stop_countdown()
        self._clear_hover()
        super().hideEvent(event)

    def _show_empty(self) -> None:
        """没有数据时显示占位文字。"""
        self._plot.hide()
        self._legend.hide()
        self._hint.hide()
        self._stop_countdown()
        self._latest_price = None
        self._latest_html = ""
        if self._latest is not None:
            self._latest.hide()
            self._latest.label.hide()
        if self._crosshair is not None:
            self._crosshair.hide()
        if self._tooltip is not None:
            self._tooltip.hide()
        if self._visible_high_label is not None:
            self._visible_high_label.hide()
        if self._visible_low_label is not None:
            self._visible_low_label.hide()
        self._visible_high = None
        self._visible_low = None
        self._atr_values = []
        self._hover_index = None
        self._hover_viewport_pos = None
        self._hover_price = None
        self._placeholder.setText("暂无行情数据")
        self._placeholder.show()

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """主题切换时更新图表背景、坐标轴、悬浮卡片与自绘元素。"""
        self._tokens = tokens
        if self._plot is None or self._candles is None or self._volume_item is None:
            return
        import pyqtgraph as pg

        from astra_trade.desktop.components.charts.plot import style_plot

        style_plot(self._plot, tokens)
        self._plot.hideAxis("left")
        self._plot.showAxis("right")

        self._candles.set_tokens(tokens)
        self._volume_item.set_tokens(tokens)
        for index, item in enumerate(self._ma_items):
            item.setPen(pg.mkPen(_MA_COLORS[index], width=1.2))
        if self._visible_high_label is not None:
            self._visible_high_label.setColor(tokens.muted)
        if self._visible_low_label is not None:
            self._visible_low_label.setColor(tokens.muted)
        if self._crosshair is not None:
            self._crosshair.apply_theme(tokens)
        if self._tooltip is not None:
            self._tooltip.set_theme(tokens)
        if self._latest is not None:
            self._latest.setPen(pg.mkPen(tokens.accent, width=1, style=Qt.PenStyle.DashLine))
            latest_fill, latest_text = _latest_label_colors(tokens)
            self._latest.label.setColor(latest_text)
            self._latest.label.fill = pg.mkBrush(latest_fill)
            self._latest.label.border = pg.mkPen(tokens.border_strong)
            self._latest.label.update()
        self._placeholder.setStyleSheet(f"color: {tokens.muted};")
        if self._data:
            index = self._hover_index if self._hover_index is not None else len(self._data) - 1
            self._update_legend(index)
        if self._hover_index is not None and self._hover_price is not None:
            self._update_tooltip(self._hover_index)
            if self._crosshair is not None:
                self._crosshair.set_price_html(self._cursor_price_html(self._hover_price))
        self._ensure_right_axis_width()


def _latest_label_colors(tokens: ThemeTokens) -> tuple[str, str]:
    """实时价格卡片配色：浅色主题黑字白底，深色主题白字黑底。"""
    if tokens.name == "light":
        return "#FFFFFF", "#0F172A"
    return "#000000", "#FFFFFF"


def _format_price(value: float) -> str:
    """按价格量级格式化，位数与价格轴保持一致。"""
    from astra_trade.desktop.components.charts.plot import price_decimals

    return f"{value:,.{price_decimals([value], 0.0)}f}"


def _as_int(value: object) -> int:
    """安全转 int。"""
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return 0


def _moving_average(closes: list[float], period: int) -> list[float | None]:
    """计算简单移动平均线；不足周期时前段为 None。"""
    values: list[float | None] = [None] * len(closes)
    if len(closes) < period:
        return values
    window = sum(closes[:period])
    values[period - 1] = window / period
    for index in range(period, len(closes)):
        window += closes[index] - closes[index - period]
        values[index] = window / period
    return values


def _atr_series(
    data: list[tuple[int, Decimal, Decimal, Decimal, Decimal]],
    period: int = _ATR_PERIOD,
) -> list[float | None]:
    """按 Wilder 平滑计算每根 K 线对应的 ATR 序列；不足周期时前段为 None。"""
    values: list[float | None] = [None] * len(data)
    if period <= 0 or len(data) < period:
        return values
    ranges: list[Decimal] = []
    prev_close: Decimal | None = None
    for _, _, high, low, close in data:
        high_low = high - low
        if prev_close is None:
            ranges.append(high_low)
        else:
            ranges.append(
                max(
                    high_low,
                    abs(high - prev_close),
                    abs(low - prev_close),
                )
            )
        prev_close = close
    atr = sum(ranges[:period], Decimal("0")) / Decimal(period)
    values[period - 1] = float(atr)
    for index in range(period, len(data)):
        atr = (atr * Decimal(period - 1) + ranges[index]) / Decimal(period)
        values[index] = float(atr)
    return values


def _as_float(value: object) -> float:
    """安全转 float。"""
    try:
        return float(Decimal(str(value)))
    except (InvalidOperation, TypeError, ValueError):
        return 0.0


def _as_decimal(value: object) -> Decimal:
    """安全转 Decimal。"""
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0")


def _compact(value: float) -> str:
    """成交量紧凑显示。"""
    if value >= 1_000_000_000:
        return f"{value / 1_000_000_000:,.2f}B"
    if value >= 1_000_000:
        return f"{value / 1_000_000:,.2f}M"
    if value >= 1_000:
        return f"{value / 1_000:,.2f}K"
    return f"{value:,.2f}"


def _CandleItem(tokens: ThemeTokens) -> Any:
    """创建蜡烛图 GraphicsObject。"""
    import pyqtgraph as pg

    class Candles(pg.GraphicsObject):  # type: ignore[misc]
        """直接按数据坐标绘制，保证窄蜡烛也能保留间隙。"""

        def __init__(self) -> None:
            super().__init__()
            self._data: list[tuple[int, Decimal, Decimal, Decimal, Decimal]] = []
            self._tokens = tokens
            self._bounds = QRectF()

        def set_tokens(self, tokens: ThemeTokens) -> None:
            """更新主题颜色并重绘。"""
            self._tokens = tokens
            self.update()

        def set_data(self, data: list[tuple[int, Decimal, Decimal, Decimal, Decimal]]) -> None:
            """更新 K 线数据并重绘。"""
            self.prepareGeometryChange()
            self._data = data
            self._update_bounds()
            self.update()

        def _update_bounds(self) -> None:
            """更新绘制范围，供 pyqtgraph 裁剪与自动范围使用。"""
            if not self._data:
                self._bounds = QRectF()
                return
            lows = min(float(item[3]) for item in self._data)
            highs = max(float(item[2]) for item in self._data)
            span = highs - lows
            if span <= 0:
                span = max(abs(highs) * 0.01, 1e-9)
            pad = span * 0.02
            self._bounds = QRectF(
                -1.0,
                lows - pad,
                len(self._data) + 1.0,
                span + pad * 2,
            )

        def paint(self, painter: Any, *args: Any) -> None:
            """绘制影线与实体。"""
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            # 按当前画布纵轴缩放把 1 逻辑像素换算成价格跨度，
            # 避免硬编码数据坐标下限导致低价币种实体撑破画布。
            px_per_unit = abs(painter.worldTransform().m22())
            min_body = (1.0 / px_per_unit) if px_per_unit > 0 else 0.0
            half_width = _CANDLE_WIDTH / 2
            for x, open_, high, low, close in self._data:
                color = QColor(self._tokens.up if close >= open_ else self._tokens.down)
                pen = QPen(color)
                pen.setCosmetic(True)
                pen.setWidthF(1.0)
                painter.setPen(pen)
                painter.drawLine(
                    QPointF(x, float(low)),
                    QPointF(x, float(high)),
                )
                open_val = float(open_)
                close_val = float(close)
                body_height = abs(close_val - open_val)
                if body_height >= min_body and body_height > 0:
                    body = QRectF(
                        x - half_width,
                        min(open_val, close_val),
                        _CANDLE_WIDTH,
                        body_height,
                    )
                    painter.fillRect(body, color)
                else:
                    mid = (open_val + close_val) / 2.0
                    painter.drawLine(
                        QPointF(x - half_width, mid),
                        QPointF(x + half_width, mid),
                    )

        def boundingRect(self) -> Any:
            return self._bounds

    return Candles()


def _VolumeItem(tokens: ThemeTokens) -> Any:
    """创建成交量柱 GraphicsObject（与蜡烛共用同一坐标系）。"""
    import pyqtgraph as pg

    class VolumeBars(pg.GraphicsObject):  # type: ignore[misc]
        """把成交量映射到画布底部的固定带宽内。"""

        def __init__(self) -> None:
            super().__init__()
            self._tokens = tokens
            self._rows: list[tuple[int, float, bool]] = []
            self._base = 0.0
            self._band = 1.0
            self._top = 1.0
            self._bounds = QRectF()

        def set_tokens(self, tokens: ThemeTokens) -> None:
            """更新主题颜色并重绘。"""
            self._tokens = tokens
            self.update()

        def set_data(
            self,
            data: list[tuple[int, Decimal, Decimal, Decimal, Decimal]],
            volumes: list[float],
        ) -> None:
            """更新成交量数据并重绘。"""
            self.prepareGeometryChange()
            self._rows = [
                (row[0], volumes[index] if index < len(volumes) else 0.0, row[4] >= row[1])
                for index, row in enumerate(data)
            ]
            self._refresh_bounds()
            self.update()

        def set_band(self, base: float, band: float, top: float) -> None:
            """更新成交量带的基线、可用高度与可见最大量。"""
            if base == self._base and band == self._band and top == self._top:
                return
            self.prepareGeometryChange()
            self._base = base
            self._band = band
            self._top = top
            self._refresh_bounds()
            self.update()

        def _refresh_bounds(self) -> None:
            """更新绘制范围。"""
            if not self._rows:
                self._bounds = QRectF()
                return
            self._bounds = QRectF(-1.0, self._base, len(self._rows) + 1.0, max(self._band, 1e-12))

        def paint(self, painter: Any, *args: Any) -> None:
            """绘制成交量柱。"""
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            if not self._rows or self._top <= 0:
                return
            scale = self._band / self._top
            for x, volume, rising in self._rows:
                color = QColor(self._tokens.up if rising else self._tokens.down)
                # Java 版成交量用 0.25 透明度，避免抢走蜡烛的注意力。
                color.setAlpha(110)
                painter.fillRect(
                    QRectF(
                        x - _CANDLE_WIDTH / 2,
                        self._base,
                        _CANDLE_WIDTH,
                        max(volume * scale, 0.0),
                    ),
                    color,
                )

        def boundingRect(self) -> Any:
            return self._bounds

    return VolumeBars()


__all__ = ["MarketChart"]
