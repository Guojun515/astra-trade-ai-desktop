"""行情中心三栏紧凑布局的无头冒烟测试。"""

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


def _show_page(width: int) -> tuple[Any, Any, Any]:
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.styles.styles import build_stylesheet
    from astra_trade.desktop.views.overview.market.market import MarketPage

    app = _app()
    context = DesktopContext()
    # 业务页在未选择账户时会展示空态并隐藏内容区；布局验收需要显式进入已配置账户状态。
    context.account_id = 1
    context.token = ""
    context.client = None
    app.setStyleSheet(build_stylesheet(context.theme.tokens))
    page = MarketPage(context)
    page._fallback_timer.stop()
    page.resize(width, 800)
    page.show()
    page.apply_data(
        {
            "tickers": {
                "BTC-USDT": {
                    "last_price": "49437.90",
                    "change_percent_24h": "6.68",
                    "volume_24h": "123456789",
                }
            }
        }
    )
    app.processEvents()
    return app, context, page


@pytest.mark.parametrize("width", [1280, 1920])
def test_market_list_keeps_price_and_change_fully_visible(width: int) -> None:
    """两种窗口宽度下价格与涨跌胶囊都不被压缩或裁切。"""
    from astra_trade.desktop.components.trading.market_row import CoinBadge

    app, context, page = _show_page(width)
    assert page.market_panel.width() == 270
    assert not page.side_panel.isHidden()
    row = page._rows["BTC-USDT"]
    assert row.height() == 48
    assert row.focusPolicy() == row.focusPolicy().NoFocus
    badge = row.findChild(CoinBadge)
    assert badge is not None and badge.size().width() == 24

    layout = row.layout()
    assert layout is not None
    assert layout.contentsMargins().left() == 8
    assert layout.contentsMargins().right() == 8
    for label in (row.price_label, row.change_label):
        assert label.width() >= label.sizeHint().width()
        assert label.mapTo(row, label.rect().topLeft()).x() >= 0
        assert label.mapTo(row, label.rect().topRight()).x() <= row.width()
    assert row.price_label.text() == "49,437.90"
    assert row.change_label.text() == "+6.68%"
    assert row.change_label.height() == 18
    assert row.minimumSizeHint().width() <= row.width()

    page.deleteLater()
    context.close()
    app.processEvents()


@pytest.mark.parametrize("width", [1280, 1920])
def test_chart_header_rows_do_not_overlap(width: int) -> None:
    """标题摘要、操作按钮、24H 统计与周期按钮分区显示且不重叠。"""
    app, context, page = _show_page(width)
    assert page.exchange_badge.isHidden()
    header_width = page.header.width()
    change_right = page.change.mapTo(page.header, page.change.rect().topRight()).x()
    refresh_left = page.refresh_button.mapTo(page.header, page.refresh_button.rect().topLeft()).x()
    assert change_right < refresh_left
    assert (
        page.side_toggle_button.mapTo(page.header, page.side_toggle_button.rect().topRight()).x()
        <= header_width
    )

    for interval in ("1m", "5m", "15m", "30m", "1h", "4h", "1d"):
        button = page.timeframe_control.button(interval)
        assert button is not None
        assert button.minimumWidth() >= 30
        assert button.width() >= button.sizeHint().width()
        assert button.mapTo(page.header, button.rect().bottomRight()).x() <= header_width
    stats_right = page.stats.mapTo(page.header, page.stats.rect().topRight()).x()
    periods_left = page.timeframe_control.mapTo(
        page.header, page.timeframe_control.rect().topLeft()
    ).x()
    assert stats_right <= periods_left
    assert page.stats.font().pixelSize() <= 11
    assert page.price.font().pixelSize() == 19

    page.deleteLater()
    context.close()
    app.processEvents()


def test_side_tabs_share_header_with_collapse_and_have_no_duplicate_title() -> None:
    """右侧分段 Tab 与收起按钮同排，表头紧接 Tab 下方且无冗余标题。"""
    from PySide6.QtWidgets import QLabel

    app, context, page = _show_page(1280)
    assert page.side_tabs.parentWidget() is page.side_header
    assert page.side_collapse_button.parentWidget() is page.side_header
    assert page.side_tabs.geometry().right() < page.side_collapse_button.geometry().left()
    assert page.side_panel.title_label.isHidden()
    assert page.side_panel.subtitle_label.isHidden()

    header = page.depth_panel.findChild(QLabel, "DepthHeader")
    assert header is not None
    tabs_bottom = page.side_tabs.mapTo(page.side_panel, page.side_tabs.rect().bottomLeft()).y()
    table_top = page.side_stack.mapTo(page.side_panel, page.side_stack.rect().topLeft()).y()
    assert table_top > tabs_bottom
    page.side_tabs.set_current("实时成交", emit=True)
    assert page.side_stack.currentWidget() is page.trade_panel

    page.deleteLater()
    context.close()
    app.processEvents()
