"""盈亏分析主题感知图表组件。

全部基于 QPainter 自绘：不引入新依赖，颜色一律来自
:class:`ThemeTokens`，主题切换后调用 :meth:`apply_theme` 重绘。
盈亏语义沿用全站约定「红涨绿跌」，并通过盘口配色（``cn``/``intl``）
联动切换：盈亏分析页的「盈/亏」对应 A股习惯（盈红亏绿），
切换到交易所习惯时反转为「盈绿亏红」，与盘口、行情页保持一致。
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from astra_trade.desktop.theme.tokens import ThemeTokens

# 曲线/面积上的强调点与说明文字半径相关系数。
_HIGHLIGHT_RADIUS = 3.5
_BAR_GAP = 6.0
_BAR_MIN_WIDTH = 4.0


def pnl_color(tokens: ThemeTokens, positive: bool, *, scheme: str = "cn") -> str:
    """按盘口配色方案解析盈亏颜色。

    Args:
        tokens: 当前主题令牌。
        positive: 是否为盈利方向。
        scheme: 盘口配色，``cn``（盈红亏绿）/ ``intl``（盈绿亏红）。

    Returns:
        语义颜色十六进制串。
    """
    up, down = tokens.up, tokens.down
    if scheme == "intl":
        return down if positive else up
    return up if positive else down


def _to_float(value: object) -> float | None:
    """安全转 float；解析失败返回 None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(Decimal(str(value)))
    except (InvalidOperation, TypeError, ValueError):
        return None


class Sparkline(QWidget):
    """KPI 卡内的迷你走势线：只画形状，不带坐标轴。"""

    def __init__(
        self,
        tokens: ThemeTokens,
        parent: QWidget | None = None,
        *,
        height: int = 30,
    ) -> None:
        """创建空走势线，等待 :meth:`set_series` 填充。"""
        super().__init__(parent)
        self._tokens = tokens
        self._values: list[float] = []
        self._color = tokens.accent
        self.setFixedHeight(height)
        self.setMinimumWidth(60)

    def set_series(self, values: list[float], color: str | None = None) -> None:
        """更新走势数据与颜色，空序列按占位处理。"""
        self._values = [float(v) for v in values if _to_float(v) is not None]
        if color:
            self._color = color
        self.update()

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """主题切换后由宿主重设颜色并重绘。"""
        self._tokens = tokens
        self.update()

    def paintEvent(self, event: object) -> None:
        """画折线与浅色渐变面积。"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if len(self._values) < 2:
            return
        width, height = self.width(), self.height()
        pad = 2.0
        low, high = min(self._values), max(self._values)
        span = (high - low) or 1.0
        count = len(self._values)
        step = width / max(1, count - 1)
        points = [
            QPointF(
                i * step,
                pad + (height - 2 * pad) * (1 - (value - low) / span),
            )
            for i, value in enumerate(self._values)
        ]
        line = QPainterPath(points[0])
        for point in points[1:]:
            line.lineTo(point)
        area = QPainterPath(line)
        area.lineTo(points[-1].x(), height)
        area.lineTo(points[0].x(), height)
        area.closeSubpath()
        fill = QColor(self._color)
        fill.setAlpha(26)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.fillPath(area, fill)
        painter.setPen(QPen(QColor(self._color), 1.6))
        painter.drawPath(line)


class PnlAreaChart(QWidget):
    """累计盈亏趋势：面积图 + 悬停提示 + 末端高亮点。

    悬停信息通过 :attr:`hover_changed` 广播，由宿主卡片顶部的
    说明文字展示（终端风格，不画气泡）。
    """

    def __init__(
        self,
        tokens: ThemeTokens,
        parent: QWidget | None = None,
        *,
        min_height: int = 190,
    ) -> None:
        """创建空趋势图。"""
        super().__init__(parent)
        self._tokens = tokens
        self._scheme = "cn"
        self._labels: list[str] = []
        self._values: list[float] = []
        self._hover_index = -1
        self.setMinimumHeight(min_height)
        self.setMouseTracking(True)

    def set_series(self, labels: list[str], values: list[float]) -> None:
        """更新日期标签与累计值序列。"""
        self._labels = list(labels)
        self._values = [float(v) for v in values if _to_float(v) is not None]
        self._hover_index = -1
        self.update()

    def set_color_scheme(self, scheme: str) -> None:
        """跟随盘口配色切换盈亏语义色。"""
        self._scheme = scheme if scheme in {"cn", "intl"} else "cn"
        self.update()

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """主题切换后重绘。"""
        self._tokens = tokens
        self.update()

    def leaveEvent(self, event: object) -> None:
        """鼠标移出时清除悬停态。"""
        self._hover_index = -1
        self.update()

    def mouseMoveEvent(self, event: object) -> None:
        """按横轴位置吸附最近的数据点。"""
        if not isinstance(event, QMouseEvent) or len(self._values) < 1:
            return
        step = self._plot_step()
        index = round((event.position().x() - self._left_pad()) / step) if step else -1
        index = max(0, min(index, len(self._values) - 1))
        if index != self._hover_index:
            self._hover_index = index
            self.update()

    def hover_text(self) -> str:
        """当前悬停点文案；未悬停时返回末端汇总文案。"""
        if not self._values:
            return "区间内暂无成交"
        index = self._hover_index if self._hover_index >= 0 else len(self._values) - 1
        label = self._labels[index] if 0 <= index < len(self._labels) else ""
        value = self._values[index]
        sign = "+" if value >= 0 else ""
        return f"{label} 累计盈亏: {sign}{value:.4f} USDT".strip()

    def _left_pad(self) -> float:
        """横轴留白。"""
        return 8.0

    def _plot_step(self) -> float:
        """相邻两点的横轴间距。"""
        if len(self._values) < 2:
            return 0.0
        return (self.width() - 2 * self._left_pad()) / (len(self._values) - 1)

    def paintEvent(self, event: object) -> None:
        """画零轴、面积与曲线，高亮悬停点或末端点。"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if len(self._values) < 2:
            painter.setPen(QColor(self._tokens.muted))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "暂无走势数据")
            return
        width, height = float(self.width()), float(self.height())
        top, bottom = 10.0, 22.0
        low, high = min(self._values), max(self._values)
        if low > 0:
            low = 0.0
        if high < 0:
            high = 0.0
        span = (high - low) or 1.0
        left = self._left_pad()
        step = (width - 2 * left) / (len(self._values) - 1)

        def y_of(value: float) -> float:
            return top + (height - top - bottom) * (1 - (value - low) / span)

        line_color = QColor(pnl_color(self._tokens, self._values[-1] >= 0, scheme=self._scheme))
        # 零轴：虚线提示盈亏分界。
        zero_y = y_of(0.0)
        pen = QPen(QColor(self._tokens.border_strong))
        pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.drawLine(QPointF(left, zero_y), QPointF(width - left, zero_y))

        points = [QPointF(left + i * step, y_of(v)) for i, v in enumerate(self._values)]
        path = QPainterPath(points[0])
        for point in points[1:]:
            path.lineTo(point)
        area = QPainterPath(path)
        area.lineTo(points[-1].x(), zero_y)
        area.lineTo(points[0].x(), zero_y)
        area.closeSubpath()
        fill = QColor(line_color)
        fill.setAlpha(30)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.fillPath(area, fill)
        painter.setPen(QPen(line_color, 2.0))
        painter.drawPath(path)

        # 末端高亮点（悬停时改为悬停点）。
        index = self._hover_index if self._hover_index >= 0 else len(points) - 1
        point = points[index]
        painter.setBrush(QColor(line_color))
        painter.setPen(QPen(QColor(self._tokens.surface), 2.0))
        painter.drawEllipse(point, _HIGHLIGHT_RADIUS, _HIGHLIGHT_RADIUS)

        # 横轴首尾日期。
        painter.setPen(QColor(self._tokens.muted))
        first = self._labels[0] if self._labels else ""
        last = self._labels[-1] if self._labels else ""
        painter.drawText(QRectF(left, height - 18, 80, 16), Qt.AlignmentFlag.AlignLeft, first)
        painter.drawText(
            QRectF(width - left - 80, height - 18, 80, 16),
            Qt.AlignmentFlag.AlignRight,
            last,
        )


class SymbolDonutChart(QWidget):
    """交易对成交占比环图：最多前 6 个交易对，其余并入「其他」。"""

    def __init__(
        self,
        tokens: ThemeTokens,
        parent: QWidget | None = None,
        *,
        min_height: int = 190,
    ) -> None:
        """创建空环图。"""
        super().__init__(parent)
        self._tokens = tokens
        self._items: list[tuple[str, float]] = []
        self.setMinimumHeight(min_height)

    def set_items(self, items: list[tuple[str, float]]) -> None:
        """更新 ``[(交易对, 成交笔数)]`` 数据。"""
        self._items = [(name, float(count)) for name, count in items if _to_float(count)]
        self.update()

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """主题切换后重绘。"""
        self._tokens = tokens
        self.update()

    def paintEvent(self, event: object) -> None:
        """画环形占比与中心总笔数。"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self._items:
            painter.setPen(QColor(self._tokens.muted))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "暂无成交")
            return
        size = min(self.width(), self.height()) - 16
        rect = QRectF(
            (self.width() - size) / 2,
            (self.height() - size) / 2,
            size,
            size,
        )
        total = sum(count for _, count in self._items) or 1.0
        palette = [
            self._tokens.accent,
            self._tokens.up,
            self._tokens.down,
            self._tokens.warning,
            self._tokens.muted,
            self._tokens.border_strong,
        ]
        start = 90 * 16
        gap = 2 * 16 if len(self._items) > 1 else 0
        for index, (_, count) in enumerate(self._items):
            span = int(360 * 16 * (count / total)) - gap
            if span <= 0:
                span = 1
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(palette[index % len(palette)]))
            painter.drawPie(rect, start, -span)
            start -= span + gap
        inner = size * 0.42
        hole = QRectF(
            rect.center().x() - inner / 2,
            rect.center().y() - inner / 2,
            inner,
            inner,
        )
        painter.setBrush(QColor(self._tokens.surface))
        painter.drawEllipse(hole)
        painter.setPen(QColor(self._tokens.text))
        font = painter.font()
        font.setPointSizeF(font.pointSizeF() + 3)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(hole, Qt.AlignmentFlag.AlignCenter, str(int(total)))
        small = painter.font()
        small.setPointSizeF(max(7.0, small.pointSizeF() - 3))
        small.setBold(False)
        painter.setFont(small)
        painter.drawText(
            QRectF(hole.x(), hole.center().y() + 2, hole.width(), hole.height() / 2),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
            "总成交笔数",
        )


class BidirectionalBarChart(QWidget):
    """每日盈亏双向柱状图：盈利向上、亏损向下，柱端标注数值。"""

    def __init__(
        self,
        tokens: ThemeTokens,
        parent: QWidget | None = None,
        *,
        min_height: int = 190,
    ) -> None:
        """创建空柱状图。"""
        super().__init__(parent)
        self._tokens = tokens
        self._scheme = "cn"
        self._labels: list[str] = []
        self._values: list[float] = []
        self.setMinimumHeight(min_height)

    def set_series(self, labels: list[str], values: list[float]) -> None:
        """更新日期标签与当日盈亏序列。"""
        self._labels = list(labels)
        self._values = [float(v) for v in values if _to_float(v) is not None]
        self.update()

    def set_color_scheme(self, scheme: str) -> None:
        """跟随盘口配色切换盈亏语义色。"""
        self._scheme = scheme if scheme in {"cn", "intl"} else "cn"
        self.update()

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """主题切换后重绘。"""
        self._tokens = tokens
        self.update()

    def paintEvent(self, event: object) -> None:
        """画零轴、双向柱与柱端数值。"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self._values:
            painter.setPen(QColor(self._tokens.muted))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "暂无成交")
            return
        width, height = float(self.width()), float(self.height())
        # 上下留出数值标注空间；零轴按正负极值比例摆放。
        pad_top, pad_bottom = 26.0, 26.0
        high = max(self._values, default=0.0)
        low = min(self._values, default=0.0)
        if high <= 0:
            high = 1.0
        if low >= 0:
            low = -1.0
        plot_h = height - pad_top - pad_bottom
        zero_y = pad_top + plot_h * (high / (high - low))
        painter.setPen(QColor(self._tokens.border))
        painter.drawLine(QPointF(0, zero_y), QPointF(width, zero_y))

        count = len(self._values)
        slot = width / count
        bar_w = max(_BAR_MIN_WIDTH, min(26.0, slot - _BAR_GAP))
        small = painter.font()
        small.setPointSizeF(max(7.0, small.pointSizeF() - 2))
        painter.setFont(small)
        for i, value in enumerate(self._values):
            x = i * slot + (slot - bar_w) / 2
            color = QColor(
                pnl_color(self._tokens, value >= 0, scheme=self._scheme)
            )
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            if value >= 0:
                bar_h = plot_h * (value / high) if high > 0 else 0.0
                bar_h = max(bar_h, 2.0) if value > 0 else 0.0
                painter.drawRect(QRectF(x, zero_y - bar_h, bar_w, bar_h))
                text_y = zero_y - bar_h - 16
                painter.setPen(QColor(self._tokens.muted))
                painter.drawText(
                    QRectF(x - 14, text_y, bar_w + 28, 14),
                    Qt.AlignmentFlag.AlignCenter,
                    f"{value:+.2f}",
                )
            else:
                bar_h = plot_h * (value / low) if low < 0 else 0.0
                bar_h = max(bar_h, 2.0)
                painter.drawRect(QRectF(x, zero_y, bar_w, bar_h))
                painter.setPen(QColor(self._tokens.muted))
                painter.drawText(
                    QRectF(x - 14, zero_y + bar_h + 2, bar_w + 28, 14),
                    Qt.AlignmentFlag.AlignCenter,
                    f"{value:+.2f}",
                )
        # 横轴首尾日期。
        painter.setPen(QColor(self._tokens.muted))
        if self._labels:
            painter.drawText(
                QRectF(0, height - 14, 70, 14), Qt.AlignmentFlag.AlignLeft, self._labels[0]
            )
            painter.drawText(
                QRectF(width - 70, height - 14, 70, 14),
                Qt.AlignmentFlag.AlignRight,
                self._labels[-1],
            )


class RatioBar(QWidget):
    """表格「盈亏占比」单元格：文字后带按比例着色的背景进度条。"""

    def __init__(
        self,
        tokens: ThemeTokens,
        parent: QWidget | None = None,
    ) -> None:
        """创建占比条单元。"""
        super().__init__(parent)
        self._tokens = tokens
        self._ratio = 0.0
        self._positive = True
        self._text = ""
        self._color = tokens.up

    def set_ratio(
        self,
        ratio: float,
        *,
        positive: bool,
        color: str,
        text: str,
    ) -> None:
        """更新比例、颜色与展示文本。"""
        self._ratio = max(0.0, min(1.0, ratio))
        self._positive = positive
        self._color = color
        self._text = text
        self.update()

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """主题切换后重绘。"""
        self._tokens = tokens
        self.update()

    def paintEvent(self, event: object) -> None:
        """仿深度条：单元格底色按占比填充，文字叠在其上。"""
        painter = QPainter(self)
        rect = self.rect().adjusted(2, 4, -2, -4)
        bar = QColor(self._color)
        bar.setAlpha(34)
        fill_w = int(rect.width() * self._ratio)
        if fill_w > 0:
            painter.fillRect(
                rect.x(),
                rect.y(),
                fill_w,
                rect.height(),
                bar,
            )
        painter.setPen(QColor(self._color))
        painter.drawText(
            self.rect(),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            self._text,
        )


class MiniBar(QWidget):
    """迷你水平比例条：轨道 + 填充，用于卡片内的占比对比行。"""

    def __init__(
        self,
        tokens: ThemeTokens,
        parent: QWidget | None = None,
        *,
        height: int = 6,
    ) -> None:
        """创建空比例条。"""
        super().__init__(parent)
        self._tokens = tokens
        self._ratio = 0.0
        self._color = tokens.accent
        self.setFixedHeight(height)

    def set_ratio(self, ratio: float, color: str) -> None:
        """更新比例与填充颜色。"""
        self._ratio = max(0.0, min(1.0, ratio))
        self._color = color
        self.update()

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """主题切换后重绘。"""
        self._tokens = tokens
        self.update()

    def paintEvent(self, event: object) -> None:
        """画圆角轨道与按比例填充。"""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(0.0, (self.height() - 6) / 2, self.width(), 6)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self._tokens.surface_alt))
        painter.drawRoundedRect(rect, 3, 3)
        if self._ratio <= 0:
            return
        fill = QRectF(0.0, rect.y(), rect.width() * self._ratio, rect.height())
        painter.setBrush(QColor(self._color))
        painter.drawRoundedRect(fill, 3, 3)


__all__ = [
    "BidirectionalBarChart",
    "MiniBar",
    "PnlAreaChart",
    "RatioBar",
    "Sparkline",
    "SymbolDonutChart",
    "pnl_color",
]
