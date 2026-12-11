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

    from astra_trade.desktop.charts.market_chart import MarketChart
    from astra_trade.desktop.theme.tokens import DARK_TOKENS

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
    assert label_rect.left() >= axis_rect.left() - 1
    assert label_rect.right() <= axis_rect.right() + 1
    low, high = view.viewRange()[0]
    bar_spacing = (axis_rect.left() - view.mapViewToScene(pg.Point(0, 0)).x()) / (high - low)
    candle_right = view.mapViewToScene(pg.Point(len(chart._data) - 1, 0)).x()
    assert axis_rect.left() - candle_right >= 4 * bar_spacing

    chart.deleteLater()
    app.processEvents()


def test_ma_legend_tracks_crosshair_and_returns_to_latest() -> None:
    """左上角均线条只展示 MA5/MA10/MA20，并跟随十字光标。"""
    from astra_trade.desktop.charts.market_chart import MarketChart
    from astra_trade.desktop.theme.tokens import DARK_TOKENS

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


def pg_point(x: float, y: float) -> Any:
    """构造图表坐标点。"""
    import pyqtgraph as pg

    return pg.Point(x, y)


def test_period_switch_recalculates_countdown_and_timer_pauses_when_hidden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """切换周期立即重算倒计时，页面隐藏时停表。"""
    from astra_trade.desktop.charts import countdown as countdown_module
    from astra_trade.desktop.charts.market_chart import MarketChart
    from astra_trade.desktop.theme.tokens import DARK_TOKENS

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
    from astra_trade.desktop.theme.tokens import DARK_TOKENS
    from astra_trade.desktop.widgets.event_log import (
        _COLLAPSED_HEIGHT,
        _EXPANDED_HEIGHT,
        EventLogPanel,
    )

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
