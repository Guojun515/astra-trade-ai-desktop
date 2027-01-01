"""桌面主题与 UI 冒烟测试。"""

from __future__ import annotations

import importlib.util

import pytest

from astra_trade.desktop.styles.styles import build_stylesheet
from astra_trade.desktop.styles.theme_manager import ThemeManager, ThemeName
from astra_trade.desktop.styles.tokens import DARK_TOKENS, LIGHT_TOKENS


def test_theme_tokens_are_red_up_green_down() -> None:
    """验证红涨绿跌语义（参考百度股市通明亮红绿，保留 Stripe/Linear 其余令牌）。"""
    assert DARK_TOKENS.up == "#F54645"
    assert DARK_TOKENS.down == "#1AC470"
    assert LIGHT_TOKENS.up == "#EC3434"
    assert LIGHT_TOKENS.down == "#00A854"


def test_stylesheet_uses_tokens() -> None:
    """验证 QSS 由语义 token 生成。"""
    stylesheet = build_stylesheet(DARK_TOKENS)
    assert DARK_TOKENS.bg in stylesheet
    assert DARK_TOKENS.accent in stylesheet


def test_theme_defaults_to_light() -> None:
    """验证默认主题为浅色。"""
    manager = ThemeManager()
    assert manager.theme is ThemeName.LIGHT
    assert manager.tokens.bg == LIGHT_TOKENS.bg


def test_theme_can_switch_in_memory() -> None:
    """验证 ThemeManager 进程内切换。"""
    manager = ThemeManager()
    manager.set_theme(ThemeName.DARK)
    assert manager.theme is ThemeName.DARK
    assert manager.tokens.bg == DARK_TOKENS.bg


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None,
    reason="未安装 PySide6（uv sync --extra ui）",
)
def test_theme_switch_applies_qss_before_listeners() -> None:
    """传入 app 时先发布新主题 QSS 再通知监听器，避免标题栏与页面错位切换。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.styles.theme_manager import current_stylesheet

    app = QApplication.instance() or QApplication([])
    app.setStyleSheet("")
    manager = ThemeManager()
    observed: list[str] = []
    manager.add_listener(lambda _tokens: observed.append(current_stylesheet()))
    manager.set_theme(ThemeName.DARK, app=app)
    assert observed
    assert DARK_TOKENS.bg in observed[0]
    assert DARK_TOKENS.accent in observed[0]
    # 局部 QSS 作用域下不再对 QApplication 全量设置样式表。
    assert app.styleSheet() == ""


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None,
    reason="未安装 PySide6（uv sync --extra ui）",
)
def test_theme_qss_is_scoped_to_visible_page() -> None:
    """主题切换只刷新可见页面，隐藏页保留旧样式并在切回时补刷新。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.layouts.main_window import create_main_window
    from astra_trade.desktop.stores.context import DesktopContext

    app = QApplication.instance() or QApplication([])
    context = DesktopContext()
    context.token = ""
    context.client = None
    window = create_main_window(context)
    window.show()
    context.theme.apply(app)
    app.processEvents()

    window._sidebar.select("market")
    app.processEvents()
    app.processEvents()
    window._sidebar.select("settings")
    app.processEvents()
    app.processEvents()
    market_page = window._pages["market"]
    settings_page = window._pages["settings"]
    assert LIGHT_TOKENS.bg in settings_page.styleSheet()
    assert LIGHT_TOKENS.bg in market_page.styleSheet()

    context.theme.set_theme(ThemeName.DARK, app=app)
    app.processEvents()
    # 可见的设置页与侧栏/顶栏立即换肤，隐藏的行情页保留旧样式。
    assert DARK_TOKENS.bg in settings_page.styleSheet()
    assert DARK_TOKENS.bg in window._sidebar.styleSheet()
    assert DARK_TOKENS.bg in window._topbar.styleSheet()
    assert LIGHT_TOKENS.bg in market_page.styleSheet()

    # 切回隐藏页时补应用当前主题样式。
    window._sidebar.select("market")
    app.processEvents()
    assert DARK_TOKENS.bg in market_page.styleSheet()

    if getattr(window, "_ws_thread", None) is not None:
        window._ws_thread.stop()
    window._context.close()
    window._quitting = True
    window.close()
    window.deleteLater()
    from PySide6.QtCore import QCoreApplication, QEvent

    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None,
    reason="未安装 PySide6（uv sync --extra ui）",
)
def test_main_window_smoke() -> None:
    """安装了 PySide6 时创建主窗口并切换页面。"""
    from PySide6.QtWidgets import QApplication, QLabel

    from astra_trade.desktop.layouts.main_window import create_main_window

    app = QApplication.instance() or QApplication([])
    window = create_main_window()
    window.show()
    assert window.windowTitle() == "AstraTrade AI"
    assert "dashboard" in window._pages
    # 页面按需创建：未访问的页面不提前加入控件树，避免拖慢主题切换。
    assert "market" not in window._pages
    assert window.findChild(QLabel, "Footer") is None
    window._pages["dashboard"].navigation_requested.emit("strategy")
    app.processEvents()
    assert window._stack.currentWidget() is window._pages["strategy"]
    window._sidebar.select("risk")
    app.processEvents()
    assert window._stack.currentWidget() is window._pages["risk"]
    if getattr(window, "_ws_thread", None) is not None:
        window._ws_thread.stop()
    window._context.close()
    window._quitting = True
    window.close()
    app.processEvents()


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None,
    reason="未安装 PySide6（uv sync --extra ui）",
)
def test_sidebar_supports_collapse() -> None:
    """导航栏可收起为图标栏，点击品牌区切换，选中与状态灯不受影响。"""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.components.layout.sidebar import Sidebar

    app = QApplication.instance() or QApplication([])
    sidebar = Sidebar([("dashboard", "仪表盘"), ("market", "行情中心")], LIGHT_TOKENS)
    assert sidebar.is_collapsed() is False
    assert sidebar.width() == 236

    emitted: list[bool] = []
    sidebar.collapsed_changed.connect(emitted.append)
    sidebar.toggle_collapsed()

    assert sidebar.is_collapsed() is True
    assert emitted == [True]
    assert sidebar.width() == 64
    # 收起后按钮只留图标，可读性由 tooltip 兑现。
    button = sidebar._buttons["dashboard"]
    assert button.text() == ""
    assert button.toolTip() == "仪表盘"
    assert sidebar._brand_text.isHidden()
    assert sidebar.status_label.isHidden()
    assert sidebar.version_label.isHidden()

    # 页面切换不受收起影响。
    selected: list[str] = []
    sidebar.page_selected.connect(selected.append)
    sidebar.select("market")
    assert selected == ["market"]

    sidebar.toggle_collapsed()
    assert sidebar.is_collapsed() is False
    assert emitted == [True, False]
    assert button.text() == "仪表盘"
    assert not sidebar.status_label.isHidden()

    # 启动时回填持久化设置不回写，避免重复发信号。
    sidebar.set_collapsed(True)
    assert sidebar.is_collapsed() is True
    assert emitted == [True, False]

    # 点击品牌区切换收起/展开：收起按钮已移除，只剩 Logo 可点。
    assert not hasattr(sidebar, "_toggle")
    QTest.mouseClick(sidebar._logo, Qt.MouseButton.LeftButton)
    assert sidebar.is_collapsed() is False
    assert emitted == [True, False, False]
    assert sidebar._brand.toolTip() == "收起导航栏"
    QTest.mouseClick(sidebar._brand, Qt.MouseButton.LeftButton)
    assert sidebar.is_collapsed() is True
    assert emitted == [True, False, False, True]
    assert sidebar._brand.toolTip() == "展开导航栏"

    sidebar.deleteLater()
    app.processEvents()


def test_close_dialog_defaults_to_saved_action() -> None:
    """验证关闭对话框预选上次选择。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.components.layout.close_dialog import CloseDialog

    app = QApplication.instance() or QApplication([])
    dialog = CloseDialog(None, can_background=True, default_action="exit")
    assert dialog.exit_radio.isChecked()
    assert dialog.decision().action == "exit"
    dialog.deleteLater()
    app.processEvents()


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None,
    reason="未安装 PySide6（uv sync --extra ui）",
)
def test_combo_popup_uses_rounded_delegate() -> None:
    """验证统一下拉框组件使用圆角 delegate。"""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.components.common.combo import ComboBox, ComboItemDelegate

    app = QApplication.instance() or QApplication([])
    combo = ComboBox()
    combo.addItems(["BTC-USDT", "ETH-USDT"])
    combo.show()
    app.processEvents()
    assert isinstance(combo.itemDelegate(), ComboItemDelegate)

    combo.showPopup()
    app.processEvents()
    popup = combo.view().window()
    assert popup.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    assert popup.windowFlags() & Qt.WindowType.NoDropShadowWindowHint
    anchor = combo.mapToGlobal(combo.rect().topLeft())
    assert popup.y() >= anchor.y() + combo.height()
    combo.hidePopup()
    combo.deleteLater()
    app.processEvents()


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None,
    reason="未安装 PySide6（uv sync --extra ui）",
)
def test_risk_form_switches_with_take_profit_mode() -> None:
    """验证风控表单默认值、交易开关与止盈模式联动。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.risk.risk import RiskPage

    app = QApplication.instance() or QApplication([])
    context = DesktopContext()
    page = RiskPage(context)
    page.apply_data(
        {
            "config": {
                "max_leverage": 10,
                "max_position_amount": "1000",
                "max_total_position_amount": "5000",
                "stop_loss_enabled": True,
                "atr_timeframe": "1h",
                "atr_period": 14,
                "atr_multiplier": "2",
                "take_profit_mode": "NONE",
                "take_profit": "0",
                "enable_trading": True,
                "global_stop": False,
            },
            "records": [],
        }
    )
    assert page.enable_trading.isChecked()
    assert page.stop_loss_enabled.isChecked()
    assert not page.stop_loss_enabled.isEnabled()
    assert not page.take_profit.isEnabled()
    index = page.take_profit_mode.findData("MANUAL")
    page.take_profit_mode.setCurrentIndex(max(index, 0))
    assert page.take_profit.isEnabled()
    page.deleteLater()
    context.close()
    app.processEvents()


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None,
    reason="未安装 PySide6（uv sync --extra ui）",
)
def test_risk_form_keeps_unsaved_edits_on_auto_refresh() -> None:
    """自动刷新不得覆盖未保存的编辑，只有重置才放弃修改。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.risk.risk import RiskPage

    app = QApplication.instance() or QApplication([])
    context = DesktopContext()
    page = RiskPage(context)
    config = {
        "max_leverage": 10,
        "max_position_amount": "1000",
        "max_total_position_amount": "5000",
        "atr_timeframe": "1h",
        "atr_period": 14,
        "atr_multiplier": "2",
        "take_profit_mode": "AGENT",
        "enable_trading": True,
        "global_stop": False,
    }
    page.apply_data({"config": config, "records": [], "fetched_at_ms": 1_000})

    # 用户改了单笔上限并切换系统交易开关，但还没保存。
    page.max_position_amount.setValue(400)
    page.enable_trading.setChecked(False)
    assert page._dirty is True

    # 10 秒定时刷新带着后台配置回来：表单必须保持用户的编辑。
    page.apply_data({"config": config, "records": [], "fetched_at_ms": 2_000})
    assert page.max_position_amount.value() == pytest.approx(400)
    assert page.enable_trading.isChecked() is False
    assert "未保存" in page.status.text()

    # 全局停止属于只读展示，未保存时也要跟随后台更新。
    page.apply_data(
        {"config": {**config, "global_stop": True}, "records": [], "fetched_at_ms": 3_000}
    )
    assert page._global_stop is True

    # 重置才放弃未保存的修改。
    page.reset_form()
    assert page._dirty is False
    assert page.max_position_amount.value() == pytest.approx(1000)
    assert page.enable_trading.isChecked() is True

    page.deleteLater()
    context.close()
    app.processEvents()


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None,
    reason="未安装 PySide6（uv sync --extra ui）",
)
def test_risk_form_drops_response_started_before_save() -> None:
    """保存前发起的迟到响应不得把刚保存的内容改回旧值。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.risk.risk import RiskPage

    app = QApplication.instance() or QApplication([])
    context = DesktopContext()
    page = RiskPage(context)
    base = {
        "max_leverage": 10,
        "max_total_position_amount": "5000",
        "atr_timeframe": "1h",
        "atr_period": 14,
        "atr_multiplier": "2",
        "take_profit_mode": "AGENT",
        "enable_trading": True,
        "global_stop": False,
    }
    page.apply_data(
        {"config": {**base, "max_position_amount": "1000"}, "records": [], "fetched_at_ms": 1_000}
    )
    # 模拟保存成功：清掉未保存标记并记录保存时刻。
    page._dirty = False
    page._saved_at_ms = 2_000

    # 保存之后发起的响应带回新值，正常回填。
    page.apply_data(
        {"config": {**base, "max_position_amount": "400"}, "records": [], "fetched_at_ms": 3_000}
    )
    assert page.max_position_amount.value() == pytest.approx(400)

    # 保存之前发起的响应迟到：必须丢弃。
    page.apply_data(
        {"config": {**base, "max_position_amount": "1000"}, "records": [], "fetched_at_ms": 1_500}
    )
    assert page.max_position_amount.value() == pytest.approx(400)

    page.deleteLater()
    context.close()
    app.processEvents()


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None or importlib.util.find_spec("pyqtgraph") is None,
    reason="未安装 PySide6 / pyqtgraph（uv sync --extra ui）",
)
def test_market_page_formats_quote_and_klines() -> None:
    """验证行情摘要与 K 线写入图表。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.overview.market.market import MarketPage

    app = QApplication.instance() or QApplication([])
    context = DesktopContext()
    page = MarketPage(context)
    klines = [
        {
            "open_time_ms": 1765000000000 + index * 3_600_000,
            "open": "47000",
            "high": "47600",
            "low": "46900",
            "close": "47500",
            "volume": "12.5",
        }
        for index in range(40)
    ]
    page.apply_data(
        {
            "tickers": {
                "BTC-USDT": {
                    "last_price": "47559.30",
                    "change_percent_24h": "-0.07",
                    "volume_24h": "128934.55",
                }
            },
            "market": {
                "ticker": {
                    "last_price": "47559.30",
                    "change_percent_24h": "-0.07",
                    "volume_24h": "128934.55",
                },
                "klines": klines,
            },
        }
    )
    assert page.price.text() == "47,559.30"
    assert page.change.property("trend") == "down"
    assert len(page.chart._data) == 40
    row = page._rows["BTC-USDT"]
    assert row.price_label.text() == "47,559.30"
    assert row.change_label.property("trend") == "down"

    page.chart.zoom(0.7)
    before = page.chart._plot.getViewBox().viewRange()[0]
    page.chart.set_klines(klines, reset_view=False)
    after = page.chart._plot.getViewBox().viewRange()[0]
    assert after[0] == pytest.approx(before[0])
    assert after[1] == pytest.approx(before[1])

    page.deleteLater()
    context.close()
    app.processEvents()


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None or importlib.util.find_spec("pyqtgraph") is None,
    reason="未安装 PySide6 / pyqtgraph（uv sync --extra ui）",
)
def test_market_page_header_follows_kline_push() -> None:
    """页头 OHLC 与 24H 高低必须跟随形成中的 K 线更新。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.overview.market.market import _HTX_PERIODS, MarketPage

    app = QApplication.instance() or QApplication([])
    context = DesktopContext()
    page = MarketPage(context)
    base = 1765000000000
    step = 900_000
    klines = [
        {
            "open_time_ms": base + index * step,
            "open": "47000",
            "high": "47600",
            "low": "46900",
            "close": "47500",
            "volume": "12.5",
        }
        for index in range(15)
    ]
    page.apply_data(
        {
            "market": {
                "ticker": {
                    "last_price": "47500",
                    "change_percent_24h": "0.5",
                    "volume_24h": "128934.55",
                },
                "klines": klines,
            },
        }
    )
    assert "收 47,500.00" in page.ohlc_label.text()
    assert "24H 高 47,600.00" in page.stats.text()
    assert "量 12.89万" in page.stats.text()

    # 同一根 K 线持续更新：覆盖末尾，不追加。
    page._on_kline_event(
        {
            "symbol": page._selected,
            "timeframe": _HTX_PERIODS[page._timeframe],
            "open_time_ms": base + 14 * step,
            "open": "47000",
            "high": "48000",
            "low": "46500",
            "close": "47999",
            "volume": "30",
        }
    )
    assert "收 47,999.00" in page.ohlc_label.text()
    assert "24H 高 48,000.00" in page.stats.text()
    assert "低 46,500.00" in page.stats.text()
    assert len(page._klines) == 15

    # 新周期开盘：追加一根并接管页头。
    page._on_kline_event(
        {
            "symbol": page._selected,
            "timeframe": _HTX_PERIODS[page._timeframe],
            "open_time_ms": base + 15 * step,
            "open": "47999",
            "high": "49000",
            "low": "47800",
            "close": "48900",
            "volume": "8",
        }
    )
    assert "收 48,900.00" in page.ohlc_label.text()
    assert "24H 高 49,000.00" in page.stats.text()
    assert len(page._klines) == 16

    # 24H 成交量只能来自 ticker，K 线推送不携带该字段。
    page._on_ticker_event({"symbol": page._selected, "last_price": "48900", "volume_24h": "200000"})
    assert "量 20.00万" in page.stats.text()

    page.deleteLater()
    context.close()
    app.processEvents()


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None or importlib.util.find_spec("pyqtgraph") is None,
    reason="未安装 PySide6 / pyqtgraph（uv sync --extra ui）",
)
def test_market_page_rest_poll_resumes_when_klines_stale(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """实时流健康但 K 线缓存过期时，仍必须回到 REST 轮询。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.base import BasePage
    from astra_trade.desktop.views.overview.market.market import _KLINE_REFRESH_MS, MarketPage

    app = QApplication.instance() or QApplication([])
    context = DesktopContext()
    page = MarketPage(context)
    calls: list[str] = []

    def fake_refresh(self: BasePage) -> None:
        calls.append("rest")

    monkeypatch.setattr(BasePage, "refresh", fake_refresh)
    # 首次加载会强制走 REST，这里先归一化为“实时流已接管”的稳定态。
    page._force_klines = False
    page._ws_connected = True
    page._loading = False
    page._applied_key = (page._selected, page._timeframe)
    page._kline_key = (page._selected, page._timeframe)
    page._kline_loaded_at_ms = page._now_ms()

    # 缓存新鲜：WS 接管增量，不触发 REST。
    page.refresh()
    assert calls == []

    # 缓存过期：必须重新拉取历史 K 线，否则页头读数永久停在旧值。
    page._kline_loaded_at_ms = page._now_ms() - _KLINE_REFRESH_MS - 1
    page.refresh()
    assert len(calls) == 1

    # 手动点刷新同样必须绕过实时流的短路。
    page._kline_loaded_at_ms = page._now_ms()
    page.force_refresh()
    assert len(calls) == 2

    page.deleteLater()
    context.close()
    app.processEvents()


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None or importlib.util.find_spec("pyqtgraph") is None,
    reason="未安装 PySide6 / pyqtgraph（uv sync --extra ui）",
)
def test_market_page_demo_account_uses_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    """模拟账户的行情仍走实时流，不退化成慢速轮询。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.overview.market.market import MarketPage

    app = QApplication.instance() or QApplication([])
    context = DesktopContext()
    context.account_id = 1
    context.account_demo = True
    started: list[str] = []
    monkeypatch.setattr(MarketPage, "_ensure_market_stream", lambda self: started.append("ws"))

    page = MarketPage(context)
    # 模拟账户不能因为 demo 就停掉实时流：盘口与 K 线共用这条通道。
    assert started == ["ws"]
    # 实时流尚未连上（单测不建线程），此时才启用兜底轮询。
    assert page._fallback_timer.isActive()

    # 推送接管后必须停表，避免与实时流重复取数。
    page._ws_connected = True
    page._poll_fallback()
    assert not page._fallback_timer.isActive()

    page.deleteLater()
    context.close()
    app.processEvents()


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None or importlib.util.find_spec("pyqtgraph") is None,
    reason="未安装 PySide6 / pyqtgraph（uv sync --extra ui）",
)
def test_market_page_account_scope_starts_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    """账户在页面构造之后才可用时，必须真正启动实时流。

    真实启动顺序是：页面先以空账户构造（``_blocked = True``），
    随后 ``apply_account`` 写入账户、``set_account_scope`` 广播作用域。
    若作用域回调早于空态刷新，行情页会把「无账户」的旧结论套在新账户上
    并停掉实时流，此后盘口永久为空、K 线只剩 60 秒一次的 REST。
    """
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.overview.market.market import MarketPage

    app = QApplication.instance() or QApplication([])
    context = DesktopContext()
    context.account_id = 0
    started: list[str] = []
    monkeypatch.setattr(MarketPage, "_ensure_market_stream", lambda self: started.append("ws"))

    page = MarketPage(context)
    # 空账户不得建流。
    assert page._blocked is True
    assert started == []

    # main_window.py 的真实顺序：先写账户，再广播作用域。
    context.account_id = 1
    page.set_account_scope("HTX · 合约账户 · 主力")
    assert page._blocked is False
    assert started == ["ws"]

    page.deleteLater()
    context.close()
    app.processEvents()


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None or importlib.util.find_spec("pyqtgraph") is None,
    reason="未安装 PySide6 / pyqtgraph（uv sync --extra ui）",
)
def test_market_page_depth_push_fills_panel() -> None:
    """盘口推送必须落到档位标签；否则 WS 通了界面仍全是占位。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.overview.market.market import MarketPage

    app = QApplication.instance() or QApplication([])
    context = DesktopContext()
    page = MarketPage(context)

    page._on_market_event(
        {
            "channel": "depth",
            "data": {
                "symbol": "BTC-USDT",
                "bids": [["48043.4", "927"], ["48041.7", "5"]],
                "asks": [["48043.5", "2956"], ["48045.7", "260"]],
            },
        }
    )
    # 推送按 150ms 合并；无事件循环时手动冲洗。
    page._apply_pending_panels()

    bids = [row.price.text() for row in page.depth_panel._bid_rows]
    asks = [row.price.text() for row in page.depth_panel._ask_rows]
    assert any(text != "--" for text in bids)
    assert any(text != "--" for text in asks)
    assert any("48,043" in text for text in bids + asks)
    # 卖盘反序顶行是最深档，最优卖价必须贴在中间（最后一行）；买盘相反。
    assert asks[-1] == "48,043.50"
    assert bids[0] == "48,043.40"
    # 深度条按本侧最深档归一：只有最深一行铺满，空档位不画条。
    assert page.depth_panel._bid_rows[0]._ratio < 1.0
    assert page.depth_panel._bid_rows[1]._ratio == 1.0
    assert page.depth_panel._bid_rows[2]._ratio == 0.0
    # 配色按 A股 盘口习惯：买盘红（up）、卖盘绿（down）；
    # 与币安/HTX 网页的「卖红买绿」相反，改错方向应该在这里被抓到。
    tokens = context.theme.tokens
    assert page.depth_panel._bid_rows[0]._bar == tokens.up
    assert page.depth_panel._ask_rows[0]._bar == tokens.down
    # 系统设置里切到「交易所习惯」后，上下文广播应把买卖盘颜色翻过来。
    context.set_depth_color("intl")
    assert page.depth_panel._bid_rows[0]._bar == tokens.down
    assert page.depth_panel._ask_rows[0]._bar == tokens.up
    assert "盘口配色切换" in page.event_log.view.toPlainText()
    context.set_depth_color("cn")
    assert page.depth_panel._bid_rows[0]._bar == tokens.up
    # 推送必须同时落到动态流，否则无法判断行情到底有没有进来。
    assert "盘口刷新" in page.event_log.view.toPlainText()

    page.deleteLater()
    context.close()
    app.processEvents()


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None or importlib.util.find_spec("pyqtgraph") is None,
    reason="未安装 PySide6 / pyqtgraph（uv sync --extra ui）",
)
def test_market_page_side_panel_collapsible_and_adaptive() -> None:
    """盘口面板可收起/展开：按钮状态同步、窄屏自动收起且尊重手动偏好。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.overview.market.market import (
        _CHART_MIN_WIDTH,
        _MARKET_LIST_WIDTH,
        _PAGE_HORIZONTAL_MARGINS,
        _SIDE_AUTO_COLLAPSE_WIDTH,
        _SIDE_PANEL_WIDTH,
        MarketPage,
    )

    app = QApplication.instance() or QApplication([])
    context = DesktopContext()
    page = MarketPage(context)
    # 以宽屏尺寸显示，保证 showEvent 校准时保持展开态。
    page.resize(_SIDE_AUTO_COLLAPSE_WIDTH + _PAGE_HORIZONTAL_MARGINS + 120, 900)
    page.show()
    app.processEvents()

    # 三栏宽度约束：左列表固定、中图保住最小宽、右盘口固定宽展开。
    assert page.market_panel.minimumWidth() == _MARKET_LIST_WIDTH
    assert page.panel.minimumWidth() == _CHART_MIN_WIDTH
    assert page.side_panel.minimumWidth() == _SIDE_PANEL_WIDTH
    assert page.side_panel.maximumWidth() == _SIDE_PANEL_WIDTH
    assert not page.side_panel.isHidden()
    assert page.side_toggle_button.isChecked()

    # 手动收起：面板隐藏、切换按钮回退普通态，并广播偏好供主窗口持久化。
    saved: list[bool] = []
    page.side_collapsed_changed.connect(saved.append)
    page._collapse_side_panel()
    assert page.side_panel.isHidden()
    assert not page.side_toggle_button.isChecked()
    assert saved == [True]

    # 程序化恢复（如启动时读回持久化设置）不触发回写广播。
    page.set_side_collapsed(False)
    assert not page.side_panel.isHidden()
    assert saved == [True]

    # 工具栏切换按钮随时可展开/收起，选中态同步。
    page._on_side_toggle_clicked(False)
    assert page.side_panel.isHidden()
    assert saved == [True, True]
    page._on_side_toggle_clicked(True)
    assert not page.side_panel.isHidden()
    assert saved == [True, True, False]

    # 用户手动展开过后：窗口再窄也不被强行收起（手动偏好优先于自动收起）。
    page.resize(_SIDE_AUTO_COLLAPSE_WIDTH - 100, 900)
    app.processEvents()
    assert not page.side_panel.isHidden()

    # 用户手动收起过后：宽度恢复也不自动展开，仍尊重手动偏好。
    page._collapse_side_panel()
    assert page.side_panel.isHidden()
    page.resize(_SIDE_AUTO_COLLAPSE_WIDTH + _PAGE_HORIZONTAL_MARGINS + 120, 900)
    app.processEvents()
    assert page.side_panel.isHidden()
    page.deleteLater()

    # 无手动偏好时：窄屏自动收起，宽度恢复后自动还原展开，K 线图占满剩余空间。
    page2 = MarketPage(context)
    wide = _SIDE_AUTO_COLLAPSE_WIDTH + _PAGE_HORIZONTAL_MARGINS + 120
    page2.resize(wide, 900)
    page2.show()
    app.processEvents()
    page2.resize(_SIDE_AUTO_COLLAPSE_WIDTH - 100, 900)
    app.processEvents()
    assert page2.side_panel.isHidden()
    page2.resize(wide, 900)
    app.processEvents()
    assert not page2.side_panel.isHidden()
    assert page2.side_toggle_button.isChecked()

    page2.deleteLater()
    context.close()
    app.processEvents()


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None or importlib.util.find_spec("pyqtgraph") is None,
    reason="未安装 PySide6 / pyqtgraph（uv sync --extra ui）",
)
def test_market_page_header_wraps_actions_when_narrow() -> None:
    """页头变窄时操作按钮换行到独立一行，避免「盘口/UTC」等文字被压缩裁切。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.overview.market.market import MarketPage

    app = QApplication.instance() or QApplication([])
    context = DesktopContext()
    context.account_id = 1
    page = MarketPage(context)
    page.resize(1100, 900)
    page.show()
    app.processEvents()
    page.symbol_label.setText("BTC-USDT")
    page.price.setText("47,025.0")
    page.change.setText("▲ 2.90%")

    # 窄宽度：操作按钮整体换行，全部保持可见且按钮宽度不小于完整文案宽度。
    page.header.setFixedWidth(430)
    page._sync_header_badges()
    app.processEvents()
    assert page._header_compact is True
    assert not page._actions_row.isHidden()
    actions = (page.session_button, page.refresh_button, page.side_toggle_button)
    for button in actions:
        assert button.isVisible()
        assert button.width() >= button.sizeHint().width()

    # 宽宽度：按钮收回第一行右侧并隐藏换行行。
    page.header.setMinimumWidth(0)
    page.header.setMaximumWidth(16777215)
    page.header.resize(900, page.header.height())
    page._sync_header_badges()
    app.processEvents()
    assert page._header_compact is False
    assert page._actions_row.isHidden()
    for button in actions:
        assert button.isVisible()

    page.deleteLater()
    context.close()
    app.processEvents()


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None or importlib.util.find_spec("pyqtgraph") is None,
    reason="未安装 PySide6 / pyqtgraph（uv sync --extra ui）",
)
def test_market_page_side_tabs_switch_between_depth_and_trades() -> None:
    """盘口/实时成交 Tab 必须把文本信号映射为页面索引，并正常渲染成交数据。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.overview.market.market import MarketPage

    app = QApplication.instance() or QApplication([])
    context = DesktopContext()
    page = MarketPage(context)

    assert page.side_stack.currentIndex() == 0
    # ``changed`` 发出的是 str，不能直连只接受 int 的 ``setCurrentIndex``。
    trade_button = page.side_tabs.button("实时成交")
    assert trade_button is not None
    trade_button.click()
    assert page.side_stack.currentIndex() == 1
    assert page.side_stack.currentWidget() is page.trade_panel

    page.trade_panel.append_trades(
        [
            {
                "ts_ms": 1_765_000_000_000,
                "price": "48050.1",
                "volume": "1.25",
                "direction": "buy",
            }
        ]
    )
    assert page.trade_panel._rows[0][1].text() == "48,050.10"

    # 切回盘口：索引恢复 0，盘口页面仍完整保留。
    depth_button = page.side_tabs.button("盘口")
    assert depth_button is not None
    depth_button.click()
    assert page.side_stack.currentIndex() == 0
    assert page.side_stack.currentWidget() is page.depth_panel

    page.deleteLater()
    context.close()
    app.processEvents()


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None or importlib.util.find_spec("pyqtgraph") is None,
    reason="未安装 PySide6 / pyqtgraph（uv sync --extra ui）",
)
def test_event_log_panel_keeps_recent_lines() -> None:
    """动态流只保留最近 100 条，并跟随行情通道状态与折叠状态。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.components.common.event_log import EventLogPanel
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS

    app = QApplication.instance() or QApplication([])
    panel = EventLogPanel(LIGHT_TOKENS)
    # 默认折叠为单行摘要；折叠下 push 仍写入完整日志，供展开后查看。
    assert panel.view.isHidden()
    for index in range(120):
        panel.push("FEED", "info", "系统", f"第 {index} 条动态")
    text = panel.view.toPlainText()
    assert panel.view.document().blockCount() <= 100
    assert "第 119 条动态" in text
    assert "第 0 条动态" not in text

    panel.set_feed_state("实时流", "success")
    assert "实时流" in panel.feed_badge.text()

    # 展开后完整日志可见，再收起恢复单行摘要。
    panel.toggle_collapsed()
    assert not panel.view.isHidden()
    panel.toggle_collapsed()
    assert panel.view.isHidden()
    assert panel.fold_button.text() == "展开"

    panel.clear()
    assert panel.view.toPlainText() == ""

    panel.deleteLater()
    app.processEvents()


def test_event_log_collapsed_height_fits_filter_tabs() -> None:
    """收起态高度要容得下分段页签，否则 tab 文字会被裁掉一半。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.components.common.event_log import EventLogPanel
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS

    app = QApplication.instance() or QApplication([])
    panel = EventLogPanel(LIGHT_TOKENS)
    panel.show()
    app.processEvents()
    margins = panel.layout().contentsMargins()
    # 分段页签（按钮 22 + 内边距 + 控件边距）共 34px，头部必须留够。
    assert panel.height() - margins.top() - margins.bottom() >= 34
    # 页签完整落在卡片可视区域内，没有被上下边缘切到。
    assert panel.filter_control.geometry().bottom() <= panel.height() - margins.bottom()
    assert panel.filter_control.geometry().top() >= margins.top()
    panel.deleteLater()
    app.processEvents()


def test_event_log_summary_stays_single_line() -> None:
    """含换行的长错误在摘要里折叠成单行，并按宽度省略，不撑破卡片。"""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.components.common.event_log import ElidedSummaryLabel, EventLogPanel
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS

    app = QApplication.instance() or QApplication([])
    panel = EventLogPanel(LIGHT_TOKENS)
    panel.resize(620, 52)
    panel.show()
    app.processEvents()

    message = (
        "运行结束 failed · AI 决策失败: 1 validation error for AgentDecision\n"
        "amount\n  Input should be greater than 0 " + "x" * 200
    )
    panel.push("AI", "danger", "AI", message)
    app.processEvents()

    summary = panel.summary
    assert isinstance(summary, ElidedSummaryLabel)
    # 完整内容仍保留（便于悬停与断言），但绘制时强制单行。
    assert "\n" not in summary.text()
    assert "Input should be greater than 0" in summary.text()
    elided = summary.fontMetrics().elidedText(
        summary.text(), Qt.TextElideMode.ElideRight, summary.width()
    )
    assert elided.endswith("…")
    assert summary.height() <= panel.height()
    assert panel.height() == 52
    assert summary.toolTip() == summary.text()

    panel.deleteLater()
    app.processEvents()


def test_event_log_filter_tabs() -> None:
    """动态流按「全部 / 行情 / AI / 系统」筛选，切页签只影响展示。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.components.common.event_log import EventLogPanel
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS

    app = QApplication.instance() or QApplication([])
    panel = EventLogPanel(LIGHT_TOKENS)
    panel.push("TICKER", "info", "BTC-USDT", "最新价 100")
    panel.push("AI", "info", "AI", "模型调用 入参={}")
    panel.push("FEED", "info", "系统", "实时流已连接")
    assert panel.filter_control.current == "全部"
    assert "最新价 100" in panel.view.toPlainText()

    # 切到 AI：只剩 AI 行，摘要同步为最近一条可见动态。
    panel.filter_control.set_current("AI", emit=True)
    text = panel.view.toPlainText()
    assert "模型调用" in text
    assert "最新价 100" not in text
    assert "实时流已连接" not in text
    # 摘要可能因宽度被省略，全文以 Tooltip 为准。
    assert "模型调用" in panel.summary.toolTip()

    # 切回全部：缓存里的历史行全部回来。
    panel.filter_control.set_current("全部", emit=True)
    text = panel.view.toPlainText()
    assert "最新价 100" in text
    assert "模型调用" in text
    assert "实时流已连接" in text

    # 「行情」页签包含行情/K 线/盘口/成交等行情类标签。
    panel.filter_control.set_current("行情", emit=True)
    text = panel.view.toPlainText()
    assert "最新价 100" in text
    assert "模型调用" not in text

    # 清空后切到没有内容的页签，给出占位摘要。
    panel.clear()
    assert panel.view.toPlainText() == ""
    panel.filter_control.set_current("系统", emit=True)
    assert panel.summary.text() == "暂无记录"

    panel.deleteLater()
    app.processEvents()


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None or importlib.util.find_spec("pyqtgraph") is None,
    reason="未安装 PySide6 / pyqtgraph（uv sync --extra ui）",
)
def test_market_chart_latest_label_shows_close_countdown() -> None:
    """价签第二行是当前 K 线的收线倒计时，并由每秒定时器持续刷新。"""
    import re
    import time

    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.components.charts.market_chart import MarketChart
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS

    app = QApplication.instance() or QApplication([])
    chart = MarketChart(LIGHT_TOKENS)
    chart.show()
    app.processEvents()
    step = 900_000  # 15 分钟
    # 最后一根 K 线对齐到当前 15 分钟边界，保证倒计时落在周期内。
    base = (int(time.time()) // 900) * 900 * 1000
    klines = [
        {
            "open_time_ms": base - (39 - index) * step,
            "open": "48000",
            "high": "48100",
            "low": "47900",
            "close": "48050",
            "volume": "1.5",
        }
        for index in range(40)
    ]
    chart.set_klines(klines)

    assert chart._period_seconds == 900
    assert 0 < chart._remaining_seconds() <= 900
    text = chart._countdown_text()
    # 15 分钟周期（< 1h）只到「分:秒」。
    assert re.fullmatch(r"\d{2}:\d{2}", text)

    label = chart._latest.label.toHtml()
    assert "48,050" in label
    assert text in label
    # 倒计时数字用等宽字体，标签有最小宽度，跳字时胶囊不会抖动。
    assert "monospace" in label
    assert chart._latest.label.min_width_px > 0
    assert chart._latest.label.boundingRect().width() >= chart._latest.label.min_width_px

    # 没有新 K 线推送时也每秒递减：定时器在跑，手动触发同样重绘。
    assert chart._countdown_timer.isActive()
    chart._refresh_latest_label()
    assert re.search(r"\d{2}:\d{2}", chart._latest.label.toHtml())

    # 切到 1 小时周期：立即按新周期重算，格式变为 HH:MM:SS。
    hourly_base = (int(time.time()) // 3_600) * 3_600_000
    hourly = [
        {**row, "open_time_ms": hourly_base - (39 - index) * 3_600_000}
        for index, row in enumerate(klines)
    ]
    chart.set_klines(hourly)
    assert chart._period_seconds == 3_600
    assert re.fullmatch(r"\d{2}:\d{2}:\d{2}", chart._countdown_text())

    # 页面隐藏后停表，重新可见时恢复。
    chart.show()
    app.processEvents()
    chart.hide()
    app.processEvents()
    assert not chart._countdown_timer.isActive()

    chart.deleteLater()
    app.processEvents()


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None or importlib.util.find_spec("pyqtgraph") is None,
    reason="未安装 PySide6 / pyqtgraph（uv sync --extra ui）",
)
def test_market_chart_labels_use_rounded_background() -> None:
    """十字光标与最新价价签都改用圆角背景。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.components.charts.market_chart import MarketChart
    from astra_trade.desktop.components.charts.plot import RoundedInfLineLabel
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS

    app = QApplication.instance() or QApplication([])
    chart = MarketChart(LIGHT_TOKENS)

    assert isinstance(chart._latest.label, RoundedInfLineLabel)
    assert isinstance(chart._crosshair.vline.label, RoundedInfLineLabel)
    assert isinstance(chart._crosshair.hline.label, RoundedInfLineLabel)
    # 最新价是两行价签，圆角比十字线标签大一号。
    assert chart._latest.label.radius_px > chart._crosshair.vline.label.radius_px
    # 文字留白保证数字不贴着圆角边缘。
    assert chart._latest.label.textItem.document().documentMargin() >= 4
    # boundingRect 向外撑 1 像素，避免圆角描边被裁掉一半。
    label = chart._crosshair.vline.label
    text_rect = label.textItem.mapRectToParent(label.textItem.boundingRect())
    assert label.boundingRect().width() == pytest.approx(text_rect.width() + 2)

    chart.deleteLater()
    app.processEvents()


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None or importlib.util.find_spec("pyqtgraph") is None,
    reason="未安装 PySide6 / pyqtgraph（uv sync --extra ui）",
)
def test_market_page_defers_theme_apply_until_visible() -> None:
    """隐藏页面的图表主题刷新应延后到重新显示，避免切主题时阻塞界面。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.styles.theme_manager import ThemeName
    from astra_trade.desktop.views.overview.market.market import MarketPage

    app = QApplication.instance() or QApplication([])
    context = DesktopContext()
    context.account_id = 1
    context.token = ""
    context.client = None
    page = MarketPage(context)
    assert page.chart._tokens.name == "light"

    context.theme.set_theme(ThemeName.DARK)
    app.processEvents()
    # 页面不可见时不立即刷新图表；切到行情页显示时再补做。
    assert page.chart._tokens.name == "light"

    page.resize(1000, 800)
    page.show()
    app.processEvents()
    assert page.chart._tokens.name == "dark"

    page.deleteLater()
    context.close()
    app.processEvents()


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None or importlib.util.find_spec("pyqtgraph") is None,
    reason="未安装 PySide6 / pyqtgraph（uv sync --extra ui）",
)
def test_base_page_scope_callback_sees_fresh_availability() -> None:
    """作用域回调必须读到刷新后的 ``_blocked``，而不是上一个账户的旧值。"""
    from PySide6.QtWidgets import QApplication

    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.base import BasePage

    app = QApplication.instance() or QApplication([])
    context = DesktopContext()
    context.account_id = 0
    seen: list[bool] = []

    class _Page(BasePage):
        """记录回调时看到的空态标记。"""

        requires_account = True

        def on_account_scope_changed(self) -> None:
            seen.append(self._blocked)

    page = _Page("标题", "说明", context)
    assert page._blocked is True

    context.account_id = 4
    page.set_account_scope("HTX · 合约账户 · 主力")
    assert seen == [False]

    page.deleteLater()
    context.close()
    app.processEvents()


def test_stylesheet_styles_date_and_time_edits() -> None:
    """时间/日期输入控件必须纳入 QSS，避免深色主题下出现白底浅字。"""
    for tokens in (DARK_TOKENS, LIGHT_TOKENS):
        qss = build_stylesheet(tokens)
        for widget in ("QTimeEdit", "QDateEdit", "QDateTimeEdit"):
            assert widget in qss
            assert f"{widget}:hover" in qss
            assert f"{widget}:focus" in qss
            assert f"{widget}:disabled" in qss
            assert f"{widget}::up-button" in qss
            assert f"{widget}::down-button" in qss
            assert f"{widget}::up-arrow" in qss
            assert f"{widget}::down-arrow" in qss


@pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None,
    reason="未安装 PySide6（uv sync --extra ui）",
)
def test_dialog_syncs_dark_title_bar_on_show_and_theme_switch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """顶层对话框在显示时和主题切换时都应同步原生标题栏明暗。"""
    from PySide6.QtWidgets import QApplication, QDialog

    from astra_trade.desktop.layouts.main_window import create_main_window
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.styles import app_icon

    calls: list[tuple[object, bool]] = []
    monkeypatch.setattr(
        app_icon,
        "set_title_bar_dark",
        lambda win, dark: calls.append((win, dark)) or True,
    )

    app = QApplication.instance() or QApplication([])
    context = DesktopContext()
    context.token = ""
    context.client = None
    window = create_main_window(context)
    window.show()
    context.theme.apply(app)
    app.processEvents()

    # 切到深色后打开挂在已样式主窗口下的对话框。
    context.theme.set_theme(ThemeName.DARK, app=app)
    app.processEvents()
    calls.clear()

    dialog = QDialog(window)
    dialog.show()
    app.processEvents()
    assert (dialog, True) in calls

    # 对话框保持打开时切回浅色，标题栏也应同步恢复浅色。
    calls.clear()
    context.theme.set_theme(ThemeName.LIGHT, app=app)
    app.processEvents()
    assert (dialog, False) in calls

    dialog.close()
    dialog.deleteLater()
    if getattr(window, "_ws_thread", None) is not None:
        window._ws_thread.stop()
    window._context.close()
    window._quitting = True
    window.close()
    window.deleteLater()
    from PySide6.QtCore import QCoreApplication, QEvent

    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
