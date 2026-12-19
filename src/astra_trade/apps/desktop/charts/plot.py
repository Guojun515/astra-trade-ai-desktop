"""图表共用样式：主题化坐标轴、网格与十字光标。

行情图、权益曲线等图表共用这里的视觉语言，切换主题时由页面统一调用
``apply_theme`` 刷新，避免各图表各自维护颜色。

坐标轴的两条硬性约定（对应 Java 版 lightweight-charts 的默认行为）：

- 刻度文字永不被丢弃。pyqtgraph 默认会把超出轴几何的标签整条跳过，
  表现就是“数字莫名消失”，这里统一关闭该行为并让轴宽只增不减。
- 时间轴按真实时间边界（整点/整日）取刻度，而不是按 K 线索引等距取整。
"""

from __future__ import annotations

import itertools
import math
from bisect import bisect_left
from datetime import datetime
from typing import Any

import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter

from astra_trade.apps.desktop.theme.tokens import ThemeTokens

# 时间轴候选步长（毫秒）：优先落在人类可读的边界上。
_TIME_STEPS_MS: tuple[int, ...] = (
    60_000,
    300_000,
    900_000,
    1_800_000,
    3_600_000,
    7_200_000,
    14_400_000,
    21_600_000,
    43_200_000,
    86_400_000,
    172_800_000,
    604_800_000,
    1_209_600_000,
    2_592_000_000,
)
# 相邻时间标签的目标像素间距：太小会挤，太大会浪费横向空间。
_TIME_LABEL_SPACING_PX = 72.0
# 一次最多生成多少个时间刻度，避免极端缩放下循环失控。
_MAX_TIME_TICKS = 400
# 标签背景的圆角半径（设备像素）：按当前场景缩放反算，缩放时视觉尺寸不变。
_LABEL_RADIUS_PX = 5.0
# 文字与背景边缘的留白（像素），避免数字贴着圆角。
_LABEL_PADDING_PX = 6
# 右轴标签相对坐标轴左边缘的内缩：比刻度文字略靠左一点，既不完全贴住 K 线
# 绘图区边框，也不显得离价格轴太远。
_AXIS_LABEL_INSET = 6.0
# 光标价格标签固定采用高对比深色底白字，避免与红绿蜡烛/持仓线混在一起。
_CURSOR_LABEL_FILL = "#0F172A"
_CURSOR_LABEL_BORDER = "#475569"
_CURSOR_LABEL_TEXT = "#FFFFFF"


def price_decimals(values: list[float], spacing: float) -> int:
    """按刻度间距推断价格小数位（等价 Java 版 priceFormat 的 precision）。

    Args:
        values: 本次要绘制的刻度值。
        spacing: 相邻刻度的间距。

    Returns:
        小数位数，限制在 2~8 之间，保证相邻刻度可区分。
    """
    step = abs(spacing)
    if step <= 0:
        reference = max((abs(value) for value in values), default=0.0)
        step = reference * 0.01 or 0.01
    decimals = 0 if step >= 1 else math.ceil(-math.log10(step))
    return max(2, min(8, decimals))


def _nice_time_step(target_ms: float) -> int:
    """把目标间距向上取整到候选步长。"""
    for step in _TIME_STEPS_MS:
        if step >= target_ms:
            return step
    return _TIME_STEPS_MS[-1]


def _time_template(step_ms: float) -> str:
    """按刻度步长选择统一的时间格式。"""
    if step_ms < 86_400_000:
        return "%H:%M"
    if step_ms < 7 * 86_400_000:
        return "%m-%d %H:%M"
    if step_ms < 90 * 86_400_000:
        return "%m-%d"
    return "%Y-%m"


def _median_step_ms(timestamps: list[int]) -> float:
    """估算相邻 K 线的时间间隔。"""
    if len(timestamps) < 2:
        return 3_600_000.0
    diffs = sorted(
        later - earlier for earlier, later in itertools.pairwise(timestamps) if later > earlier
    )
    if not diffs:
        return 3_600_000.0
    return float(diffs[len(diffs) // 2])


class PriceAxis(pg.AxisItem):  # type: ignore[misc]
    """带千分位与自适应小数的价格轴。"""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """创建价格轴。"""
        super().__init__(*args, **kwargs)
        # autoReduceTextSpace=False：轴宽只增不减。价格位数变化时若允许回缩，
        # pyqtgraph 会把放不下的刻度文字整条跳过（数字“消失”）。
        self.setStyle(autoExpandTextSpace=True, autoReduceTextSpace=False)
        # 默认密度在 300px 以上只给 3~4 个刻度，偏少；提高后更接近交易终端。
        self.setTickDensity(1.8)
        if kwargs.get("orientation") == "right":
            # 固定宽度容纳两行最新价标签，避免价签挤进绘图区。
            self.setWidth(112)

    def tickStrings(
        self,
        values: list[float],
        scale: float,
        spacing: float,
    ) -> list[str]:
        """格式化价格刻度。"""
        decimals = price_decimals(values, spacing)
        return [f"{value:,.{decimals}f}" for value in values]


class TimeAxis(pg.AxisItem):  # type: ignore[misc]
    """把 K 线索引映射为真实时间的横轴。"""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """创建时间轴。"""
        super().__init__(*args, **kwargs)
        self._timestamps: list[int] = []
        self._step_ms = 3_600_000.0
        # 只画一层刻度：多层级会在拥挤时被 textFillLimits 随机丢弃，
        # 造成“有的时间有字、有的没有”的不规则观感。
        self.setStyle(
            autoExpandTextSpace=True,
            autoReduceTextSpace=False,
            hideOverlappingLabels=False,
            maxTickLevel=0,
            maxTextLevel=0,
        )

    def set_timestamps(self, timestamps: list[int]) -> None:
        """更新索引到毫秒时间戳的映射。"""
        self._timestamps = timestamps
        self._step_ms = _median_step_ms(timestamps)
        self.picture = None
        self.update()

    def tickValues(self, minVal: float, maxVal: float, size: float) -> list[Any]:
        """只保留落在整点/整日边界上的 K 线索引作为刻度。

        历史数据可能存在缺口，或首根 K 线并未对齐到周期边界，
        因此按“边界时刻之后的第一根 K 线”取索引，而不是要求精确相等。
        """
        if not self._timestamps:
            return super().tickValues(minVal, maxVal, size)
        low, high = sorted((minVal, maxVal))
        first = max(0, math.floor(low))
        last = min(len(self._timestamps) - 1, math.ceil(high))
        if last < first:
            return []
        bars_per_px = (high - low) / max(size, 1.0)
        target = max(self._step_ms, bars_per_px * _TIME_LABEL_SPACING_PX * self._step_ms)
        step = _nice_time_step(target)
        first_ts = self._timestamps[first]
        last_ts = self._timestamps[last]
        values: list[float] = []
        boundary = (first_ts // step) * step
        while boundary <= last_ts and len(values) < _MAX_TIME_TICKS:
            if boundary >= first_ts:
                index = bisect_left(self._timestamps, boundary)
                if first <= index <= last and (not values or values[-1] != index):
                    values.append(float(index))
            boundary += step
        if not values:
            return super().tickValues(minVal, maxVal, size)
        return [(step / self._step_ms, values)]

    def tickStrings(
        self,
        values: list[float],
        scale: float,
        spacing: float,
    ) -> list[str]:
        """按刻度步长统一选择时间格式。"""
        if not self._timestamps:
            return super().tickStrings(values, scale, spacing)
        template = _time_template(spacing * self._step_ms)
        labels: list[str] = []
        for value in values:
            index = round(value)
            if 0 <= index < len(self._timestamps):
                moment = datetime.fromtimestamp(self._timestamps[index] / 1000)
                labels.append(moment.strftime(template))
            else:
                labels.append("")
        return labels


def style_plot(plot: pg.PlotWidget, tokens: ThemeTokens) -> None:
    """统一图表背景、坐标轴与网格。"""
    plot.setBackground(tokens.surface)
    plot.hideButtons()
    plot.setMenuEnabled(False)
    plot.setMouseEnabled(x=True, y=False)
    plot.getViewBox().setBorder(None)
    for name in ("left", "right", "bottom"):
        axis = plot.getAxis(name)
        if axis is None:
            continue
        axis.setPen(pg.mkPen(tokens.border))
        axis.setTextPen(pg.mkPen(tokens.muted))
        axis.setStyle(
            tickLength=0,
            tickTextOffset=8,
            # 关闭“超出轴几何就丢弃标签”，否则首尾刻度数字会凭空消失。
            hideOverlappingLabels=False,
            autoExpandTextSpace=True,
            autoReduceTextSpace=False,
        )
    plot.showGrid(x=True, y=True, alpha=0.07)


def dash_pen(tokens: ThemeTokens) -> Any:
    """十字光标使用的虚线。"""
    return pg.mkPen(tokens.muted, width=1, style=Qt.PenStyle.DashLine)


class RoundedInfLineLabel(pg.InfLineLabel):  # type: ignore[misc]
    """圆角背景的线标签。

    pyqtgraph 自带的 ``InfLineLabel`` 只会画直角矩形（``drawPolygon``），
    十字光标的时间/价格框与最新价价签都基于它。这里覆写 ``paint``，
    把背景换成圆角矩形，并加宽文字留白，视觉上更接近交易终端。
    """

    def __init__(self, line: Any, text: str = "", **kwargs: Any) -> None:
        """创建圆角标签。

        Args:
            line: 依附的 ``pg.InfiniteLine``。
            text: 初始文本，可含 ``{value}`` 占位。
            kwargs: 透传给 ``InfLineLabel``（如 ``position`` / ``fill`` /
                ``border``）；额外支持 ``radius_px`` 与 ``padding``
                用于覆盖默认圆角半径与文字留白，以及 ``min_width_px``
                用于固定最小宽度。传入 ``axis`` 时标签锚定在该价格轴内，
                默认宽度不足时向左撑宽以保持右边缘不动，锚定轴时向右撑宽。
        """
        self._axis: Any | None = kwargs.pop("axis", None)
        self._detached = False
        self.radius_px = float(kwargs.pop("radius_px", _LABEL_RADIUS_PX))
        self.min_width_px = float(kwargs.pop("min_width_px", 0.0))
        padding = int(kwargs.pop("padding", _LABEL_PADDING_PX))
        super().__init__(line, text=text, **kwargs)
        self.textItem.document().setDocumentMargin(padding)

    def detach_to_scene(self) -> None:
        """挂到价格轴时改为场景顶层项，避免被 ViewBox 裁剪掉轴区域标签。"""
        if self._axis is None or self._detached:
            return
        scene = self.scene()
        if scene is None:
            parent = self.parentItem()
            if parent is not None:
                scene = parent.scene()
        if scene is None:
            return
        self.setParentItem(None)
        scene.addItem(self)
        self._detached = True
        self.updatePosition()

    def _label_rect(self) -> Any:
        """标签背景矩形；宽度不足 ``min_width_px`` 时向左撑宽。"""
        rect = self.textItem.mapRectToParent(self.textItem.boundingRect())
        extra = self.min_width_px - rect.width()
        if extra > 0:
            # 默认价签右对齐，向左撑宽可保持右边缘不动，宽度不随文字抖动。
            if self.anchor.x() == 0:
                rect.setRight(rect.right() + extra)
            else:
                rect.setLeft(rect.left() - extra)
        return rect

    def updatePosition(self) -> None:
        """价签跟随价格线；指定价格轴时完整落在轴刻度区内。"""
        if self._axis is None:
            super().updatePosition()
            return
        view = self.line.getViewBox()
        if not isinstance(view, pg.ViewBox) or self._axis.scene() is None:
            return
        self._endpoints = (None, None)
        axis_rect = self._axis.mapRectToScene(self._axis.rect())
        x_range = view.viewRange()[0]
        price_y = view.mapViewToScene(pg.Point(x_range[0], self.line.value())).y()
        # 轴内上下各留半个标签高度，避免价格贴近视窗边缘时标签越出坐标轴。
        label_height = max(
            self.boundingRect().height(),
            self.textItem.boundingRect().height(),
            24.0,
        )
        half_height = label_height / 2
        y = min(max(price_y, axis_rect.top() + half_height), axis_rect.bottom() - half_height)
        if self._detached:
            self.setPos(axis_rect.left() + _AXIS_LABEL_INSET, y)
        else:
            point = self.line.mapFromScene(
                pg.Point(axis_rect.left() + _AXIS_LABEL_INSET, y)
            )
            self.setPos(point)
        self.setAnchor((0, 0.5))

    def boundingRect(self) -> Any:
        """向外撑 1 像素，避免圆角描边被裁掉一半。"""
        return self._label_rect().adjusted(-1.0, -1.0, 1.0, 1.0)

    def paint(self, painter: Any, *args: Any) -> None:
        """绘制圆角背景；其余流程与 ``pg.TextItem.paint`` 保持一致。"""
        scene = self.scene()
        previous = self._lastScene
        if scene is not previous:
            if previous is not None:
                previous.sigPrepareForPaint.disconnect(self.updateTransform)
            self._lastScene = scene
            if scene is not None:
                scene.sigPrepareForPaint.connect(self.updateTransform)
            self.updateTransform()
            painter.setTransform(self.sceneTransform())

        if self.border.style() == Qt.PenStyle.NoPen and self.fill.style() == Qt.BrushStyle.NoBrush:
            return
        rect = self._label_rect()
        # 背景改在设备坐标系里画：ViewBox 横纵缩放不一致，直接画在场景坐标
        # 会把圆角拉成椭圆（看着仍是直角），这样半径始终是 1:1 的像素。
        device_rect = painter.worldTransform().mapRect(rect)
        painter.save()
        painter.resetTransform()
        painter.setPen(self.border)
        painter.setBrush(self.fill)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.drawRoundedRect(device_rect, self.radius_px, self.radius_px)
        painter.restore()


class Crosshair:
    """主图上的十字光标与时间/价格标签。"""

    def __init__(
        self,
        plot: pg.PlotWidget,
        tokens: ThemeTokens,
        *,
        right_axis: Any | None = None,
    ) -> None:
        """创建十字光标。"""
        self._plot = plot
        self._tokens = tokens
        label_opts = {
            "position": 0.02,
            "color": tokens.text,
            "fill": tokens.surface_alt,
            "border": pg.mkPen(tokens.border),
        }
        self.vline = pg.InfiniteLine(angle=90, movable=False, pen=dash_pen(tokens))
        self.hline = pg.InfiniteLine(angle=0, movable=False, pen=dash_pen(tokens))
        # 坐标轴上的时间/价格框改用圆角标签；构造 InfiniteLine 时不传 label，
        # 避免默认的直角标签作为子项重复绘制。
        self.vline.label = RoundedInfLineLabel(self.vline, text=" ", **label_opts)
        price_opts: dict[str, Any] = {
            "position": 0.97,
            "color": _CURSOR_LABEL_TEXT,
            "fill": pg.mkBrush(_CURSOR_LABEL_FILL),
            "border": pg.mkPen(_CURSOR_LABEL_BORDER),
            "radius_px": 5.0,
            "anchors": [(0, 0.5)],
        }
        if right_axis is not None:
            price_opts["axis"] = right_axis
        self.hline.label = RoundedInfLineLabel(self.hline, text=" ", **price_opts)
        plot.addItem(self.vline, ignoreBounds=True)
        plot.addItem(self.hline, ignoreBounds=True)
        self.hline.label.detach_to_scene()
        # 光标价格标签需要压在最新价价签及持仓/挂单价标签之上。
        self.vline.label.setZValue(900)
        self.hline.label.setZValue(1_000)
        self.hide()

    def set_position(self, x: float, y: float) -> None:
        """移动十字光标。"""
        self.vline.setPos(x)
        self.hline.setPos(y)

    def set_time_text(self, text: str) -> None:
        """更新纵线底部的时间标签。"""
        self.vline.label.setFormat(text)

    def set_price_text(self, text: str) -> None:
        """更新横线右侧的价格标签。"""
        self.hline.label.setFormat(text)

    def set_price_html(self, html: str) -> None:
        """用两行 HTML（精确价格 + 相对最新价偏离）更新光标价格标签。"""
        self.hline.label.setHtml(html)
        self.hline.label.updatePosition()

    def show(self) -> None:
        """显示十字光标。"""
        self.vline.show()
        self.hline.show()
        self.vline.label.show()
        self.hline.label.show()

    def hide(self) -> None:
        """隐藏十字光标。"""
        self.vline.hide()
        self.hline.hide()
        self.vline.label.hide()
        self.hline.label.hide()

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """主题切换后刷新线色与标签底色。"""
        self._tokens = tokens
        pen = dash_pen(tokens)
        for line in (self.vline, self.hline):
            line.setPen(pen)
        self.vline.label.setColor(tokens.text)
        self.vline.label.fill = pg.mkBrush(tokens.surface_alt)
        self.vline.label.border = pg.mkPen(tokens.border)
        self.vline.label.update()
        # 光标价格标签始终保持深底白字的高对比样式，不随主题变浅。
        self.hline.label.setColor(_CURSOR_LABEL_TEXT)
        self.hline.label.fill = pg.mkBrush(_CURSOR_LABEL_FILL)
        self.hline.label.border = pg.mkPen(_CURSOR_LABEL_BORDER)
        self.hline.label.update()


__all__ = [
    "Crosshair",
    "PriceAxis",
    "RoundedInfLineLabel",
    "TimeAxis",
    "dash_pen",
    "price_decimals",
    "style_plot",
]
