"""账户作用域联动：API 参数、上下文文案、页面与顶部栏。"""

from __future__ import annotations

import importlib.util
from typing import Any

import httpx
import pytest

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None,
    reason="未安装 PySide6（uv sync --extra ui）",
)


def _app() -> Any:
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _build_client(handler: Any) -> Any:
    """构造指向 MockTransport 的 API 客户端，用于断言真实请求参数。"""
    from astra_trade.apps.desktop.services.api_client import SupervisorApiClient

    client = SupervisorApiClient("http://astra.test", "token")
    client._client.close()
    client._client = httpx.Client(
        base_url="http://astra.test",
        transport=httpx.MockTransport(handler),
        trust_env=False,
    )
    return client


def test_client_omits_account_id_when_not_selected() -> None:
    """未选账户时不附带 account_id，保持与旧接口完全一致。"""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={})

    client = _build_client(handler)
    try:
        client.dashboard()
        assert "account_id" not in seen[-1].url.params
        client.dashboard(account_id=7)
        assert seen[-1].url.params["account_id"] == "7"
        client.market_tickers(["BTC-USDT"], account_id=7)
        assert seen[-1].url.params["account_id"] == "7"
    finally:
        client._client.close()


def test_client_passes_account_id_on_write_requests() -> None:
    """撤单、平仓与风控写操作同样按账户转发。"""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={})

    client = _build_client(handler)
    try:
        client.cancel_order("ord-1", account_id=3)
        assert seen[-1].url.params["account_id"] == "3"
        client.close_position({"symbol": "BTC-USDT"}, account_id=3)
        assert seen[-1].url.params["account_id"] == "3"
        client.update_risk_config({"max_leverage": 5}, account_id=3)
        assert seen[-1].url.params["account_id"] == "3"
        client.update_strategy("str_1", {"name": "新名称"}, account_id=3)
        assert seen[-1].method == "PUT"
        assert seen[-1].url.params["account_id"] == "3"
        client.kill_switch(False, "ui", account_id=3)
        assert seen[-1].url.params["account_id"] == "3"
        client.test_exchange(account_id=3)
        assert seen[-1].url.params["account_id"] == "3"
    finally:
        client._client.close()


def test_context_scope_text_tracks_account() -> None:
    """上下文把账户信息拼成交易所 · 类型 · 名称 的作用域文案。"""
    from astra_trade.apps.desktop.viewmodels.context import DesktopContext

    context = DesktopContext()
    assert context.account_scope() == "未配置账户"
    context.apply_account(
        {
            "account_id": 5,
            "exchange_name": "HTX 主",
            "exchange_no": "htx-1",
            "account_type": "futures",
            "account_name": "主力",
        }
    )
    assert context.exchange_scope() == "HTX 主"
    assert context.account_scope() == "HTX 主 · 合约账户 · 主力"
    context.apply_account({})
    assert context.account_scope() == "未配置账户"
    context.close()


def test_base_page_account_args_and_scope_text() -> None:
    """页面基类只在选中账户时生成参数，并把作用域追加到页头说明。"""
    from astra_trade.apps.desktop.viewmodels.context import DesktopContext
    from astra_trade.apps.desktop.views.base import BasePage

    app = _app()
    context = DesktopContext()
    page = BasePage("标题", "说明", context)
    assert page.account_args() == {}
    context.account_id = 9
    assert page.account_args() == {"account_id": 9}
    page.set_account_scope("HTX · 合约账户 · 主力")
    assert page.description_label.text() == "说明 · 当前账户：HTX · 合约账户 · 主力"
    page.deleteLater()
    context.close()
    app.processEvents()


def test_global_page_ignores_account_scope() -> None:
    """全局配置页（account_scoped = False）不跟随账户联动。"""
    from astra_trade.apps.desktop.viewmodels.context import DesktopContext
    from astra_trade.apps.desktop.views.base import BasePage

    class _GlobalPage(BasePage):
        account_scoped = False

    app = _app()
    context = DesktopContext()
    context.account_id = 1
    page = _GlobalPage("系统设置", "全局配置", context)
    page.set_account_scope("HTX · 合约账户 · 主力")
    assert page.description_label.text() == "全局配置"
    page.deleteLater()
    context.close()
    app.processEvents()


def test_business_pages_show_empty_state_without_account() -> None:
    """没有交易所账户时，业务页整页空态且不改后台取数。"""
    from astra_trade.apps.desktop.viewmodels.context import DesktopContext
    from astra_trade.apps.desktop.views.dashboard import DashboardPage
    from astra_trade.apps.desktop.views.exchange import ExchangePage
    from astra_trade.apps.desktop.views.strategy import StrategyPage

    app = _app()
    context = DesktopContext()
    for page_class in (DashboardPage, StrategyPage):
        context.account_id = 0
        page = page_class(context)
        assert page.requires_account is True
        assert page._blocked is True
        assert not page.trading_required.isHidden()
        assert page._scroll.isHidden()
        # 空态下页头操作隐藏，避免无账户时发起写入。
        for index in range(page.actions_layout.count()):
            widget = page.actions_layout.itemAt(index).widget()
            assert widget is None or widget.isHidden()

        # 选中账户后恢复内容区。
        context.account_id = 5
        assert page._apply_availability() is False
        assert page.trading_required.isHidden()
        assert not page._scroll.isHidden()
        page.deleteLater()

    # 交易所页是全局配置，不受账户作用域影响。
    context.account_id = 0
    exchange_page = ExchangePage(context)
    assert exchange_page.requires_account is False
    assert exchange_page._blocked is False
    assert exchange_page._scroll.isHidden() is False
    exchange_page.deleteLater()

    context.close()
    app.processEvents()


def test_top_status_bar_exposes_current_account() -> None:
    """顶部栏保留账户明细，支持按 ID 回选并广播切换信号。"""
    from astra_trade.apps.desktop.theme.tokens import LIGHT_TOKENS
    from astra_trade.apps.desktop.widgets.top_status_bar import TopStatusBar

    app = _app()
    bar = TopStatusBar(LIGHT_TOKENS)
    bar.set_accounts(
        [
            {
                "account_id": 1,
                "exchange_name": "HTX",
                "exchange_no": "htx-1",
                "account_type": "futures",
                "account_name": "主力",
                "is_default": False,
                "exchange_is_default": False,
            },
            {
                "account_id": 2,
                "exchange_name": "HTX",
                "exchange_no": "htx-1",
                "account_type": "spot",
                "account_name": "现货",
                "is_default": True,
                "exchange_is_default": True,
            },
        ]
    )
    assert bar.current_account_id() == 2
    assert bar.current_account()["account_name"] == "现货"

    bar.set_scope("HTX · 合约账户 · 主力")
    assert bar.scope_label.text() == "HTX · 合约账户 · 主力"
    assert not bar.scope_label.isHidden()

    bar.select_account(1)
    assert bar.current_account_id() == 1
    assert bar.current_account()["account_name"] == "主力"

    switched: list[int] = []
    bar.account_switched.connect(switched.append)
    bar.account_combo.setCurrentIndex(2)
    assert switched == [2]
    bar.deleteLater()
    app.processEvents()


def test_context_scope_marks_demo_and_hides_duplicated_name() -> None:
    """模拟账户加「模拟」前缀；名称与编码相同时只展示类型。"""
    from astra_trade.apps.desktop.viewmodels.context import DesktopContext

    context = DesktopContext()
    context.apply_account(
        {
            "account_id": 6,
            "exchange_name": "HTX 模拟",
            "exchange_no": "htx-2",
            "account_type": "futures",
            "account_code": "htx-2-futures",
            "account_name": "htx-2-futures",
            "demo": True,
        }
    )
    assert context.account_demo is True
    assert context.account_scope() == "HTX 模拟 · 模拟合约账户"

    # 自定义名称仍然展示在末尾，且不带多余的「模拟」前缀。
    context.apply_account(
        {
            "account_id": 7,
            "exchange_name": "HTX",
            "account_type": "futures",
            "account_code": "htx-1-futures",
            "account_name": "主力",
        }
    )
    assert context.account_demo is False
    assert context.account_scope() == "HTX · 合约账户 · 主力"
    context.close()


def test_top_status_bar_demo_account_label() -> None:
    """下拉项只显示类型，完整编码放进悬浮提示。"""
    from PySide6.QtCore import Qt

    from astra_trade.apps.desktop.theme.tokens import LIGHT_TOKENS
    from astra_trade.apps.desktop.widgets.top_status_bar import TopStatusBar

    app = _app()
    bar = TopStatusBar(LIGHT_TOKENS)
    bar.set_accounts(
        [
            {
                "account_id": 11,
                "exchange_name": "HTX 模拟",
                "exchange_no": "htx-2",
                "account_type": "futures",
                "account_code": "htx-2-futures",
                "account_name": "htx-2-futures",
                "demo": True,
                "is_default": True,
                "exchange_is_default": True,
            }
        ]
    )

    # 第 0 项是交易所分组标题，账户项紧跟其后且不加破折号前缀。
    assert bar.account_combo.itemText(1) == "模拟合约账户"
    assert (
        bar.account_combo.itemData(1, Qt.ItemDataRole.ToolTipRole) == "htx-2-futures · 模拟合约账户"
    )
    assert bar.current_account_id() == 11
    assert bar.current_account()["demo"] is True
    bar.deleteLater()
    app.processEvents()


def test_account_label_prefers_custom_name() -> None:
    """自定义名称参与展示，编码永远保留在悬浮提示中。"""
    from astra_trade.apps.desktop.widgets.top_status_bar import TopStatusBar

    label, tip = TopStatusBar._account_label(
        {
            "account_type": "futures",
            "account_code": "htx-1-futures",
            "account_name": "主力",
        }
    )
    assert label == "主力 · 合约账户"
    assert tip == "htx-1-futures · 合约账户"

    label, tip = TopStatusBar._account_label({"account_type": "spot", "account_code": "htx-1-spot"})
    assert label == "现货账户"
    assert tip == "htx-1-spot · 现货账户"


@pytest.mark.skipif(
    importlib.util.find_spec("pyqtgraph") is None,
    reason="未安装 pyqtgraph（uv sync --extra ui）",
)
def test_market_page_resets_cache_on_account_scope_change() -> None:
    """切换账户后行情页清空缓存、重置 K 线键并更新交易所徽章。"""
    from astra_trade.apps.desktop.viewmodels.context import DesktopContext
    from astra_trade.apps.desktop.views.market import MarketPage

    app = _app()
    context = DesktopContext()
    page = MarketPage(context)
    page._ticker_cache["BTC-USDT"] = {"last_price": "1"}
    page._applied_key = ("BTC-USDT", "15m")
    page._kline_key = ("BTC-USDT", "15m")

    context.apply_account({"account_id": 4, "exchange_name": "HTX", "exchange_no": "htx-1"})
    page.on_account_scope_changed()
    assert page._ticker_cache == {}
    assert page._applied_key is None
    assert page._kline_key is None
    assert page._force_klines is True
    assert page.exchange_badge.text() == "HTX"
    page.deleteLater()
    context.close()
    app.processEvents()
