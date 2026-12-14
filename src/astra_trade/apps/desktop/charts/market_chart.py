"""pyqtgraph K 线图。

pyqtgraph 属于可选 UI 依赖；未安装时显示占位提示，不影响其余页面。

布局对齐 Java 版 ``MarketView.vue``（lightweight-charts）的做法：

- 蜡烛与成交量共用同一个画布与同一条时间轴，成交量按 ``scaleMargins``
  固定占据底部 18%，因此两者逐根对齐，不会因为两个独立视口宽度不同而错位；
- 视窗贴着右端时自动跟随新增 K 线，用户左移浏览历史后停止跟随，双击复位；
- 容器尺寸变化时重新适配可见根数（等价 ResizeObserver + fitContent）。
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QHideEvent,
    QPainter,
    QPen,
    QResizeEvent,
    QShowEvent,
)
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from astra_trade.apps.desktop.charts.countdown import (
    PERIOD_SECONDS,
    format_countdown,
    period_seconds_from_timestamps,
    remaining_seconds,
)
from astra_trade.apps.desktop.theme.tokens import ThemeTokens

_CHART_MIN_HEIGHT = 320
# 单根 K 线占用的目标像素宽度，用于按容器宽度换算可见根数。
_TARGET_SPACING = 10.0
_CANDLE_WIDTH = 0.55
# 主图均线周期与配色（MA5/MA10/MA20）。
_MA_PERIODS = (5, 10, 20)
_MA_COLORS = ("#F5A623", "#4A90E2", "#E0439C")
# Java 版 volumeSeries.priceScale().applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } })：
# 成交量固定占据画布底部 18%，价格区从 20% 起，两个系列互不遮挡。
_VOLUME_BAND = 0.18
_PRICE_BOTTOM = 0.20
# 右侧预留 5 根 K 线宽度（等价 lightweight-charts 的 rightOffset）。
_RIGHT_OFFSET = 5.0
_LEFT_MARGIN = 0.6
# 价签倒计时每秒刷新一次：即使期间没有新的 K 线推送也持续递减。
_COUNTDOWN_INTERVAL_MS = 1_000
# 最新价价签的最小宽度（像素）：防止倒计时跳字时胶囊宽度抖动。
_LATEST_LABEL_MIN_WIDTH_PX = 100.0
# 倒计时数字用等宽字体，保证 ``04:33`` 这类文本宽度恒定。
# 字体名用单引号：style 属性本身是双引号包裹，内层再写双引号会被 HTML 解析截断。
_MONO_DIGITS_STYLE = "font-family:'Consolas','DejaVu Sans Mono','Courier New',monospace;"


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
        self._data: list[tuple[int, Decimal, Decimal, Decimal, Decimal]] = []
        self._timestamps: list[int] = []
        self._volumes: list[float] = []
        self._hover_index: int | None = None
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

            from astra_trade.apps.desktop.charts.plot import (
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
        self._crosshair = Crosshair(self._plot, self._tokens)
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
        self._latest.label = RoundedInfLineLabel(
            self._latest,
            text=" ",
            # 价签覆盖右侧价格轴，不再占用蜡烛图绘图区。
            position=0.98,
            anchors=[(0, 0.5)],
            axis=self._right_axis,
            color=self._tokens.on_accent,
            fill=self._tokens.accent,
            border=pg.mkPen(self._tokens.accent),
            radius_px=7.0,
            min_width_px=_LATEST_LABEL_MIN_WIDTH_PX,
        )
        self._plot.addItem(self._latest, ignoreBounds=True)
        self._latest.hide()

        for color in _MA_COLORS:
            item = pg.PlotDataItem(pen=pg.mkPen(color, width=1.2))
            self._plot.addItem(item)
            self._ma_items.append(item)

        self._plot.scene().sigMouseMoved.connect(self._on_mouse_moved)
        self._plot.getViewBox().sigResized.connect(self._latest.label.updatePosition)
        self._plot.viewport().installEventFilter(self)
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
        """把鼠标位置映射为 K 线索引并更新十字光标。"""
        if self._plot is None or self._crosshair is None or not self._data:
            return
        view_pos = self._plot.getViewBox().mapSceneToView(scene_pos)
        index = round(view_pos.x())
        if not 0 <= index < len(self._data):
            self._clear_hover()
            return
        self._hover_index = index
        self._crosshair.show()
        self._crosshair.set_position(index, view_pos.y())
        self._crosshair.set_time_text(self._time_text(index))
        self._crosshair.set_price_text(_format_price(view_pos.y()))
        self._update_legend(index)

    def _clear_hover(self) -> None:
        """隐藏十字光标并恢复最新一根 K 线的读数。"""
        if self._crosshair is not None:
            self._crosshair.hide()
        self._hover_index = None
        if self._data:
            self._update_legend(len(self._data) - 1)

    def _time_text(self, index: int) -> str:
        """索引对应的时间文本。"""
        if 0 <= index < len(self._timestamps) and self._timestamps[index] > 0:
            moment = datetime.fromtimestamp(self._timestamps[index] / 1000)
            return moment.strftime("%Y-%m-%d %H:%M")
        return f"#{index}"

    def _update_legend(self, index: int) -> None:
        """在主图左上角更新当前光标的 MA5 / MA10 / MA20 数值。"""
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
        self._legend.setText("&nbsp;&nbsp;&nbsp;".join(parts))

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
        self._candles.set_data(self._data)
        self._volume_item.set_data(self._data, self._volumes)
        self._refresh_ma()
        if reset_view or old_count == 0:
            self._apply_default_window()
        else:
            self._restore_view(old_low, old_high, old_count)
        self._hover_index = None
        self._set_latest_price(float(self._data[-1][4]))
        self._update_legend(len(self._data) - 1)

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
        if self._time_axis is not None:
            self._time_axis.set_timestamps(self._timestamps)
        self._refresh_period()
        # 视窗贴着右端时跟随新 K 线；用户已左移浏览历史则保持不动。
        self._restore_view(old_low, old_high, old_count)
        self._set_latest_price(float(row[3]))
        self._update_legend(len(self._data) - 1)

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
        """窗口尺寸变化时重新适配视窗、图例与提示。"""
        super().resizeEvent(event)
        self._sync_hint_visibility()
        if self._data:
            index = self._hover_index if self._hover_index is not None else len(self._data) - 1
            self._update_legend(index)
            if not self._manual_view:
                # 子控件宽度在本次事件后才更新，延后一帧再按新宽度适配。
                QTimer.singleShot(0, self._apply_default_window)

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
        self._latest.setPos(value)
        # ``setPos`` 会让标签按模板重写成单行纯文本，这里强制重绘两行 HTML。
        self._latest_html = ""
        self._refresh_latest_label()
        self._start_countdown()

    def _start_countdown(self) -> None:
        """启动每秒倒计时刷新；图表不可见时不启动，避免后台空转。"""
        if self.isVisible() and not self._countdown_timer.isActive():
            self._countdown_timer.start()

    def _stop_countdown(self) -> None:
        """停止倒计时刷新。"""
        self._countdown_timer.stop()

    def set_period(self, interval: str) -> None:
        """切换周期时立即更新倒计时，无需等待新的 K 线快照。"""
        seconds = PERIOD_SECONDS.get(interval)
        if seconds is None:
            return
        self._period_seconds = seconds
        self._interval = interval
        self._latest_html = ""
        self._refresh_latest_label()

    def _refresh_period(self) -> None:
        """按当前 K 线时间戳重算周期秒数（切换周期/交易对时立即生效）。"""
        self._period_seconds = (
            PERIOD_SECONDS[self._interval]
            if self._interval in PERIOD_SECONDS
            else period_seconds_from_timestamps(self._timestamps)
        )

    def _refresh_latest_label(self) -> None:
        """把价签重绘为两行：最新价 + 当前 K 线的收线倒计时。

        ``InfLineLabel`` 只接受单行模板文本，而且 ``setPos`` 会按模板重写
        标签，所以这里直接设 HTML；文本未变化时跳过，避免每秒重复排版。
        """
        if self._latest is None or self._latest_price is None:
            return
        html = (
            f'<span style="font-size:10px;">{_format_price(self._latest_price)}</span>'
            f'<br><span style="font-size:9pt;{_MONO_DIGITS_STYLE}">'
            f"{self._countdown_text()}</span>"
        )
        if html == self._latest_html:
            return
        self._latest_html = html
        self._latest.label.setHtml(html)

    def _countdown_text(self) -> str:
        """价签第二行：距离当前 K 线收线的倒计时（对齐 HTX / TradingView）。"""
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
        """图表隐藏时停表，避免后台每秒空转。"""
        self._stop_countdown()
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
        if self._crosshair is not None:
            self._crosshair.hide()
        self._placeholder.setText("暂无行情数据")
        self._placeholder.show()

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """主题切换时更新图表背景、坐标轴与自绘元素。"""
        self._tokens = tokens
        if self._plot is None or self._candles is None or self._volume_item is None:
            return
        import pyqtgraph as pg

        from astra_trade.apps.desktop.charts.plot import style_plot

        style_plot(self._plot, tokens)
        self._plot.hideAxis("left")
        self._plot.showAxis("right")

        self._candles.set_tokens(tokens)
        self._volume_item.set_tokens(tokens)
        for index, item in enumerate(self._ma_items):
            item.setPen(pg.mkPen(_MA_COLORS[index], width=1.2))
        if self._crosshair is not None:
            self._crosshair.apply_theme(tokens)
        if self._latest is not None:
            self._latest.setPen(pg.mkPen(tokens.accent, width=1, style=Qt.PenStyle.DashLine))
            self._latest.label.setColor(tokens.on_accent)
            self._latest.label.fill = pg.mkBrush(tokens.accent)
            self._latest.label.border = pg.mkPen(tokens.accent)
            self._latest.label.update()
        self._placeholder.setStyleSheet(f"color: {tokens.muted};")
        if self._data:
            index = self._hover_index if self._hover_index is not None else len(self._data) - 1
            self._update_legend(index)


def _format_price(value: float) -> str:
    """按价格量级格式化，位数与价格轴保持一致。"""
    from astra_trade.apps.desktop.charts.plot import price_decimals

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
