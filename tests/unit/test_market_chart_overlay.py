"""行情 K 线右轴价签、均线数值条、倒计时与动态流摘要的定向测试。"""

from __future__ import annotations

import importlib.util
from typing import Any

import pytest

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None or importlib.util.find_spec("pyqtgraph") is None,
    reason="未安装桌面图表依赖（uv sync --extra ui）",
)


def _app() -> Any:
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _bars(count: int = 40) -> list[dict[str, Any]]:
    return [
        {
            "open_time_ms": 1_765_000_000_000 + index * 900_000,
            "open": "48000",
            "high": f"{48100 + index}",
            "low": "47900",
            "close": f"{48050 + index}",
            "volume": "12",
        }
        for index in range(count)
    ]


def test_latest_label_lives_in_right_axis_and_candles_have_padding() -> None:
    """价签完整落在右轴内，最新蜡烛与右轴之间保留至少四根间隔。"""
    import pyqtgraph as pg

    from astra_trade.desktop.components.charts.market_chart import MarketChart
    from astra_trade.desktop.styles.tokens import DARK_TOKENS

    app = _app()
    chart = MarketChart(DARK_TOKENS)
    chart.resize(900, 520)
    chart.set_klines(_bars(), reset_view=True)
    chart.show()
    app.processEvents()

    plot = chart._plot
    view = plot.getViewBox()
    axis = chart._right_axis
    label = chart._latest.label
    axis_rect = axis.mapRectToScene(axis.rect())
    label_rect = label.mapRectToScene(label.boundingRect())
    assert label_rect.left() >= axis_rect.left() + 3
    assert label_rect.right() <= axis_rect.right() - 2
    low, high = view.viewRange()[0]
    bar_spacing = (axis_rect.left() - view.mapViewToScene(pg.Point(0, 0)).x()) / (high - low)
    candle_right = view.mapViewToScene(pg.Point(len(chart._data) - 1, 0)).x()
    assert axis_rect.left() - candle_right >= 4 * bar_spacing

    chart.deleteLater()
    app.processEvents()


def test_ma_legend_tracks_crosshair_and_returns_to_latest() -> None:
    """左上角均线条只展示 MA5/MA10/MA20，并跟随十字光标。"""
    from astra_trade.desktop.components.charts.market_chart import MarketChart
    from astra_trade.desktop.styles.tokens import DARK_TOKENS

    app = _app()
    chart = MarketChart(DARK_TOKENS)
    chart.set_klines(_bars(), reset_view=True)
    latest = chart._legend.text()
    assert all(f"MA{period}" in latest for period in (5, 10, 20))
    assert "MA30" not in latest and "MA60" not in latest

    chart._on_mouse_moved(chart._plot.getViewBox().mapViewToScene(pg_point(30, 48000)))
    hovered = chart._legend.text()
    assert hovered != latest
    chart._clear_hover()
    assert chart._legend.text() == latest
    chart.deleteLater()
    app.processEvents()


def test_atr14_and_visible_extrema_update_with_range_and_match_domain_formula() -> None:
    """图例应显示 Wilder ATR14（与后端公式一致）及可视区间高低点，并在平移/缩放时实时更新。"""
    from decimal import Decimal
    from types import SimpleNamespace

    from astra_trade.common.domain.atr import calculate_atr
    from astra_trade.desktop.components.charts.market_chart import MarketChart
    from astra_trade.desktop.styles.tokens import DARK_TOKENS

    app = _app()
    chart = MarketChart(DARK_TOKENS)
    chart.resize(900, 520)
    bars = _bars(50)
    # 前段放一个更高点、后段放一个更低点，验证缩放/平移时只取当前可视区间极值。
    bars[5]["high"] = "49500"
    bars[45]["low"] = "47100"
    chart.set_klines(bars, reset_view=True)
    chart.show()
    app.processEvents()

    # 校验 ATR14 数值与 common.domain.atr.calculate_atr 完全一致。
    kline_objs = [
        SimpleNamespace(
            closed=True,
            open_time_ms=b["open_time_ms"],
            high=Decimal(b["high"]),
            low=Decimal(b["low"]),
            close=Decimal(b["close"]),
        )
        for b in bars
    ]
    expected_atr = float(calculate_atr(kline_objs, period=14))
    assert chart._atr_values[-1] is not None
    assert chart._atr_values[-1] == pytest.approx(expected_atr, rel=1e-9)
    legend = chart._legend.text()
    assert "ATR14:" in legend
    assert "可视高:" not in legend
    assert "可视低:" not in legend

    # 缩小视窗只看前 20 根（包含 index=5 的 49500，不包含 index=45 的 47100）。
    chart._set_x_range(0, 20)
    app.processEvents()
    assert chart._visible_high == (5, 49500.0)
    assert chart._visible_low is not None and chart._visible_low[1] == 47900.0
    assert "49,500" in chart._visible_high_label.toPlainText()
    assert chart._visible_high_label.isVisible()
    assert chart._visible_low_label.isVisible()

    # 平移到后 20 根（包含 index=45 的 47100，不包含 index=5 的 49500）。
    chart._set_x_range(30, 50)
    app.processEvents()
    assert chart._visible_low == (45, 47100.0)
    assert chart._visible_high is not None and chart._visible_high[1] < 49500.0
    assert "47,100" in chart._visible_low_label.toPlainText()

    # 悬停再离开后，ATR14 与可视高低点标牌仍保持可见且未丢失。
    chart._on_mouse_moved(chart._plot.getViewBox().mapViewToScene(pg_point(40, 48000)))
    chart._clear_hover()
    assert "ATR14:" in chart._legend.text()
    assert chart._visible_high_label.isVisible()
    assert chart._visible_low_label.isVisible()

    chart.deleteLater()
    app.processEvents()


def pg_point(x: float, y: float) -> Any:
    """构造图表坐标点。"""
    import pyqtgraph as pg

    return pg.Point(x, y)


def test_period_switch_recalculates_countdown_and_timer_pauses_when_hidden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """切换周期立即重算倒计时，页面隐藏时停表。"""
    from astra_trade.desktop.components.charts import countdown as countdown_module
    from astra_trade.desktop.components.charts.market_chart import MarketChart
    from astra_trade.desktop.styles.tokens import DARK_TOKENS

    app = _app()
    chart = MarketChart(DARK_TOKENS)
    chart.set_klines(_bars(), reset_view=True)
    chart.show()
    app.processEvents()
    assert chart._countdown_timer.isActive()
    assert chart._countdown_timer.interval() == 1_000

    now = chart._timestamps[-1] / 1000 + 100
    # 通过时间源推进验证每秒递减，不依赖真实等待造成测试抖动。
    clock = [now]
    monkeypatch.setattr(countdown_module.time, "time", lambda: clock[0])
    chart.set_period("15m")
    first = chart._countdown_text()
    clock[0] += 1
    chart._refresh_latest_label()
    second = chart._countdown_text()
    assert first == "13:20"
    assert second == "13:19"
    chart._timestamps = chart._timestamps[-1:]
    chart._refresh_period()
    assert chart._period_seconds == 900

    chart.hide()
    app.processEvents()
    assert not chart._countdown_timer.isActive()
    chart.deleteLater()
    app.processEvents()


def test_event_log_defaults_to_latest_summary_and_expands_on_demand() -> None:
    """动态流默认只占单行摘要，展开后保留完整 100 条日志。"""
    from astra_trade.desktop.components.common.event_log import (
        _COLLAPSED_HEIGHT,
        _EXPANDED_HEIGHT,
        EventLogPanel,
    )
    from astra_trade.desktop.styles.tokens import DARK_TOKENS

    app = _app()
    panel = EventLogPanel(DARK_TOKENS)
    assert panel.height() == _COLLAPSED_HEIGHT
    assert panel.view.isHidden()
    assert panel.fold_button.text() == "展开"
    for index in range(101):
        panel.push("FEED", "info", "系统", f"消息 {index}")
    assert panel.view.document().blockCount() == 100
    assert "消息 100" in panel.summary.text()

    panel.fold_button.click()
    assert panel.height() == _EXPANDED_HEIGHT
    assert not panel.view.isHidden()
    panel.fold_button.click()
    assert panel.height() == _COLLAPSED_HEIGHT
    panel.clear()
    assert panel.summary.text() == "等待行情推送…"
    panel.deleteLater()
    app.processEvents()


def test_low_price_candles_stay_within_price_range_and_render_doji() -> None:
    """低价币种蜡烛实体不得硬编码拉高撑破画布，十字星应渲染水平横线。"""
    import pyqtgraph as pg
    from PySide6.QtGui import QColor

    from astra_trade.desktop.components.charts.market_chart import MarketChart
    from astra_trade.desktop.styles.tokens import DARK_TOKENS

    app = _app()
    chart = MarketChart(DARK_TOKENS)
    chart.resize(900, 520)

    bars: list[dict[str, Any]] = []
    for index in range(40):
        ts = 1_765_000_000_000 + index * 900_000
        if index == 20:
            # 十字星抬高于均线带，避免与 MA 线重叠。
            bars.append(
                {
                    "open_time_ms": ts,
                    "open": "0.047650",
                    "high": "0.047750",
                    "low": "0.047550",
                    "close": "0.047650",
                    "volume": "120",
                }
            )
        elif index % 2 == 0:
            bars.append(
                {
                    "open_time_ms": ts,
                    "open": "0.046900",
                    "high": "0.047400",
                    "low": "0.046800",
                    "close": "0.047250",
                    "volume": "120",
                }
            )
        else:
            bars.append(
                {
                    "open_time_ms": ts,
                    "open": "0.047250",
                    "high": "0.047400",
                    "low": "0.046800",
                    "close": "0.046900",
                    "volume": "100",
                }
            )

    chart.set_klines(bars, reset_view=True)
    chart.show()
    app.processEvents()

    assert chart._candles.boundingRect().height() < 0.005

    view = chart._plot.getViewBox()
    _, y_high = view.viewRange()[1]
    max_high = 0.047750
    assert y_high > max_high

    viewport = chart._plot.viewport()
    pixmap = viewport.grab()
    image = pixmap.toImage()
    dpr = pixmap.devicePixelRatio()

    def to_pixel(x_val: float, y_val: float) -> tuple[int, int]:
        pt = chart._plot.mapFromScene(view.mapViewToScene(pg.Point(x_val, y_val)))
        return round(pt.x() * dpr), round(pt.y() * dpr)

    up_rgb = QColor(DARK_TOKENS.up).rgb()
    down_rgb = QColor(DARK_TOKENS.down).rgb()

    # 最高价以上的顶部留白区域不得出现红绿蜡烛实体像素。
    _, py_top = to_pixel(20.0, y_high - (y_high - max_high) * 0.1)
    _, py_above_high = to_pixel(20.0, max_high + (y_high - max_high) * 0.4)
    y_min = max(0, min(py_top, py_above_high))
    y_max = min(image.height() - 1, max(py_top, py_above_high))
    px_left, _ = to_pixel(10.0, max_high)
    px_right, _ = to_pixel(30.0, max_high)
    for px in range(max(0, px_left), min(image.width(), px_right + 1)):
        for py in range(y_min, y_max + 1):
            rgb = image.pixelColor(px, py).rgb()
            assert rgb not in (up_rgb, down_rgb)

    def _close_rgb(c1: QColor, c2: QColor, tol: int = 4) -> bool:
        return (
            abs(c1.red() - c2.red()) <= tol
            and abs(c1.green() - c2.green()) <= tol
            and abs(c1.blue() - c2.blue()) <= tol
        )

    up_color = QColor(DARK_TOKENS.up)
    # 实体区（避开均线中值 0.047075）与十字星处必须真实画出蜡烛颜色（允许 Qt 抗锯齿微小色差）。
    bx, by = to_pixel(18.0, 0.047180)
    assert _close_rgb(image.pixelColor(bx, by), up_color)

    dx, dy = to_pixel(20.15, 0.047650)
    doji_hits = [
        _close_rgb(image.pixelColor(dx, py), up_color)
        for py in range(max(0, dy - 2), min(image.height(), dy + 3))
    ]
    assert any(doji_hits)

    chart.deleteLater()
    app.processEvents()


def test_kline_tooltip_fields_formatting_and_auto_avoidance() -> None:
    """悬浮卡片展示完整 OHLC/涨跌/振幅/成交量，并在左半区自动避让到右上角。"""
    import pyqtgraph as pg
    from PySide6.QtCore import QPointF, Qt

    from astra_trade.desktop.components.charts.market_chart import MarketChart
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS

    app = _app()
    chart = MarketChart(LIGHT_TOKENS)
    chart.resize(900, 520)
    chart.set_klines(_bars(), reset_view=True)
    chart.set_period("15m")
    chart.show()
    app.processEvents()

    view = chart._plot.getViewBox()
    chart._on_mouse_moved(view.mapViewToScene(pg.Point(30, 48070)))
    app.processEvents()

    tooltip = chart._tooltip
    assert tooltip is not None and tooltip.isVisible()
    assert tooltip.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    values = tooltip.value_texts()
    assert values["开"] == "48,000.00"
    assert values["高"] == "48,130.00"
    assert values["低"] == "47,900.00"
    assert values["收"] == "48,080.00"
    assert values["涨跌额"] == "+80.00"
    assert values["涨跌幅"] == "+0.17%"
    assert values["振幅"] == "0.48%"
    assert values["成交量"] == "12.00"
    # 日内周期时间显示 MM-DD HH:mm。
    assert len(values["时间"]) == 11 and values["时间"][2] == "-" and values["时间"][5] == " "

    plot_rect = chart._plot_viewport_rect()
    geometry = tooltip.geometry()
    assert plot_rect.contains(geometry.topLeft())
    assert plot_rect.contains(geometry.bottomRight())

    # 光标进入左上角卡片附近时，卡片自动避让到右上角。
    chart._hover_viewport_pos = QPointF(plot_rect.left() + 20, plot_rect.top() + 20)
    chart._position_tooltip()
    moved = tooltip.geometry()
    assert moved.left() > geometry.left()
    assert moved.top() == geometry.top()
    assert plot_rect.contains(moved.topLeft())
    assert plot_rect.contains(moved.bottomRight())

    # 鼠标离开 K 线区域（如移到坐标轴外侧）时自动隐藏。
    chart._on_mouse_moved(view.mapViewToScene(pg.Point(30, 999999)))
    assert not tooltip.isVisible()
    chart.deleteLater()
    app.processEvents()


def test_cursor_price_label_two_lines_clamped_and_higher_z() -> None:
    """光标价格标签双行显示精确价格与偏离，钳制在右轴内且层级高于最新价。"""
    import pyqtgraph as pg

    from astra_trade.desktop.components.charts.market_chart import MarketChart
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS

    app = _app()
    chart = MarketChart(LIGHT_TOKENS)
    chart.resize(900, 520)
    chart.set_klines(_bars(), reset_view=True)
    chart.set_period("15m")
    chart.show()
    app.processEvents()

    view = chart._plot.getViewBox()
    low, high = view.viewRange()[1]
    cursor_label = chart._crosshair.hline.label
    assert cursor_label.zValue() > chart._latest.label.zValue()

    for y in (low + (high - low) * 0.01, high - (high - low) * 0.01):
        chart._on_mouse_moved(view.mapViewToScene(pg.Point(30, y)))
        app.processEvents()
        html = cursor_label.toHtml()
        assert "<br" in html.lower()
        assert "%" in html
        axis_rect = chart._right_axis.mapRectToScene(chart._right_axis.rect())
        label_rect = cursor_label.mapRectToScene(cursor_label.boundingRect())
        assert label_rect.top() >= axis_rect.top() - 1
        assert label_rect.bottom() <= axis_rect.bottom() + 1
        assert label_rect.left() >= axis_rect.left() + 3
        assert label_rect.right() <= axis_rect.right() - 2
        assert chart._right_axis.width() >= label_rect.width() + 8

    chart._clear_hover()
    assert not chart._crosshair.hline.isVisible()
    chart.deleteLater()
    app.processEvents()


def test_weekly_period_hides_countdown_and_daily_tooltip_uses_date() -> None:
    """周线隐藏倒计时仅显示最新价；日线悬浮时间显示完整日期。"""
    import pyqtgraph as pg

    from astra_trade.desktop.components.charts.market_chart import MarketChart
    from astra_trade.desktop.styles.tokens import DARK_TOKENS

    app = _app()
    chart = MarketChart(DARK_TOKENS)
    chart.resize(900, 520)
    chart.set_klines(_bars(), reset_view=True)
    chart.show()
    app.processEvents()
    chart.set_period("1w")
    app.processEvents()
    assert chart._countdown_text() == ""
    assert not chart._countdown_timer.isActive()
    assert "<br" not in chart._latest.label.toHtml().lower()

    chart.set_period("1h")
    app.processEvents()
    assert chart._countdown_timer.isActive()
    assert chart._countdown_text().count(":") == 2
    assert "<br" in chart._latest.label.toHtml().lower()

    chart.set_period("1d")
    view = chart._plot.getViewBox()
    chart._on_mouse_moved(view.mapViewToScene(pg.Point(30, 48070)))
    app.processEvents()
    time_text = chart._tooltip.value_texts()["时间"]
    assert len(time_text) == 10 and time_text.count("-") == 2

    chart.deleteLater()
    app.processEvents()


def test_latest_price_card_uses_theme_colors_and_compact_width() -> None:
    """实时价卡片浅色主题黑字白底、深色主题白字黑底，并缩短最小宽度。"""
    from astra_trade.desktop.components.charts.market_chart import (
        _LATEST_LABEL_MIN_WIDTH_PX,
        MarketChart,
    )
    from astra_trade.desktop.styles.tokens import DARK_TOKENS, LIGHT_TOKENS

    app = _app()
    chart = MarketChart(LIGHT_TOKENS)
    chart.resize(900, 520)
    chart.set_klines(_bars(), reset_view=True)
    chart.set_period("15m")
    chart.show()
    app.processEvents()
    label = chart._latest.label
    assert label.color.name().lower() == "#0f172a"
    assert label.fill.color().name().lower() == "#ffffff"
    assert _LATEST_LABEL_MIN_WIDTH_PX <= 80
    assert label.boundingRect().width() < 120

    chart.apply_theme(DARK_TOKENS)
    app.processEvents()
    assert label.color.name().lower() == "#ffffff"
    assert label.fill.color().name().lower() == "#000000"

    chart.deleteLater()
    app.processEvents()


def test_right_axis_labels_are_painted_not_clipped_by_viewbox() -> None:
    """最新价与光标价签必须真正绘制在右轴区域，不能被 ViewBox 裁掉。"""
    import pyqtgraph as pg
    from PySide6.QtGui import QColor

    from astra_trade.desktop.components.charts.market_chart import MarketChart
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS

    app = _app()
    chart = MarketChart(LIGHT_TOKENS)
    chart.resize(900, 520)
    chart.set_klines(_bars(), reset_view=True)
    chart.set_period("15m")
    chart.show()
    app.processEvents()
    view = chart._plot.getViewBox()
    chart._on_mouse_moved(view.mapViewToScene(pg.Point(30, 48070)))
    app.processEvents()

    viewport = chart._plot.viewport()
    pixmap = viewport.grab()
    image = pixmap.toImage()
    dpr = pixmap.devicePixelRatio()
    axis = chart._right_axis
    axis_rect = axis.mapRectToScene(axis.rect())
    top_left = chart._plot.mapFromScene(axis_rect.topLeft())
    bottom_right = chart._plot.mapFromScene(axis_rect.bottomRight())
    border = QColor(LIGHT_TOKENS.border_strong)
    dark = QColor("#0F172A")
    border_hits = 0
    dark_hits = 0
    x0 = max(0, int(top_left.x() * dpr))
    x1 = min(image.width(), int(bottom_right.x() * dpr))
    y0 = max(0, int(top_left.y() * dpr))
    y1 = min(image.height(), int(bottom_right.y() * dpr))
    for y in range(y0, y1):
        for x in range(x0, x1):
            color = image.pixelColor(x, y)
            if (
                abs(color.red() - border.red()) < 15
                and abs(color.green() - border.green()) < 15
                and abs(color.blue() - border.blue()) < 15
            ):
                border_hits += 1
            if (
                abs(color.red() - dark.red()) < 15
                and abs(color.green() - dark.green()) < 15
                and abs(color.blue() - dark.blue()) < 15
            ):
                dark_hits += 1
    # 最新价卡片的白底边框与光标价签的深色底都必须真实绘制在右轴区域。
    assert border_hits > 0
    assert dark_hits > 0

    chart._clear_hover()
    app.processEvents()
    chart.deleteLater()
    app.processEvents()


def test_low_price_flat_klines_use_proportional_y_range() -> None:
    """低价币种全平盘时纵轴留白应与价格同量级，不被固定下限撑大。"""
    from astra_trade.desktop.components.charts.market_chart import MarketChart
    from astra_trade.desktop.styles.tokens import DARK_TOKENS

    app = _app()
    for price_str, max_span in (("0.046881", 0.002), ("0.00000812", 1e-6)):
        chart = MarketChart(DARK_TOKENS)
        chart.resize(900, 520)
        bars = [
            {
                "open_time_ms": 1_765_000_000_000 + index * 900_000,
                "open": price_str,
                "high": price_str,
                "low": price_str,
                "close": price_str,
                "volume": "10",
            }
            for index in range(30)
        ]
        chart.set_klines(bars, reset_view=True)
        chart.show()
        app.processEvents()

        y_low, y_high = chart._plot.getViewBox().viewRange()[1]
        assert 0 < (y_high - y_low) < max_span
        assert chart._candles.boundingRect().height() < max_span

        chart.deleteLater()
        app.processEvents()
