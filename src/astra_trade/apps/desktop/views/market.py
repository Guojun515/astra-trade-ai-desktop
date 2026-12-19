"""行情中心页面：左侧市场列表 + 中间 K 线 + 右侧盘口/实时成交。"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, InvalidOperation
from math import ceil
from typing import Any

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from astra_trade.apps.desktop.charts.market_chart import MarketChart
from astra_trade.apps.desktop.services.api_client import SupervisorApiClient
from astra_trade.apps.desktop.services.market_ws import MarketWebSocketThread
from astra_trade.apps.desktop.theme.icons import make_icon
from astra_trade.apps.desktop.viewmodels.context import DesktopContext
from astra_trade.apps.desktop.viewmodels.event_format import agent_result_text
from astra_trade.apps.desktop.viewmodels.formatting import (
    compact_number,
    decimal_text,
    is_positive,
    price_text,
)
from astra_trade.apps.desktop.views.base import BasePage
from astra_trade.apps.desktop.views.market_sentiment_panel import MarketSentimentPanel
from astra_trade.apps.desktop.widgets.depth_panel import DepthPanel
from astra_trade.apps.desktop.widgets.market_row import MarketRow
from astra_trade.apps.desktop.widgets.panel import Panel
from astra_trade.apps.desktop.widgets.segmented_control import SegmentedControl
from astra_trade.apps.desktop.widgets.status_badge import StatusBadge
from astra_trade.apps.desktop.widgets.toast import show_toast
from astra_trade.apps.desktop.widgets.trade_panel import TradePanel
from astra_trade.libs.common.symbols import DEFAULT_EXCHANGE_SYMBOLS
from astra_trade.libs.domain.ai_tasks import AI_TASK_LABELS
from astra_trade.libs.market.kline_session import (
    KLINE_SESSION_OPTIONS,
    compute_session_change_pct,
    normalize_kline_session_mode,
)

_TIMEFRAME_HOURS: dict[str, float] = {
    "1m": 1 / 60,
    "5m": 5 / 60,
    "15m": 0.25,
    "30m": 0.5,
    "1h": 1.0,
    "4h": 4.0,
    "1d": 24.0,
}
# UI 周期别名 -> HTX WS/REST 官方周期。
_HTX_PERIODS: dict[str, str] = {
    "1m": "1min",
    "5m": "5min",
    "15m": "15min",
    "30m": "30min",
    "1h": "60min",
    "4h": "4hour",
    "1d": "1day",
}
_MAX_BARS = 1000
_HISTORY_HOURS = 30 * 24
# 列表行情与历史 K 线由后端向交易所拉取，超时需覆盖 Supervisor -> Worker 的转发耗时。
_TICKERS_TIMEOUT = 6.0
_KLINE_TIMEOUT = 20.0
# K 线历史变化慢，不必每次定时刷新都重拉；超过该间隔才重新请求。
_KLINE_REFRESH_MS = 60_000
# 盘口/逐笔面板的合并刷新间隔：推送频率高，按窗口批量重绘。
_PANEL_APPLY_MS = 150
# 实时流断开时的兜底轮询间隔：只补价格与量，K 线仍按 _KLINE_REFRESH_MS 降频。
_FALLBACK_REFRESH_MS = 3_000
# 动态流限频：行情推送可达 10Hz，全量落盘会把日志冲干净。
_TICKER_LOG_MS = 3_500  # 对齐 Java 版的 3.5s
_KLINE_LOG_MS = 1_000
_DEPTH_LOG_MS = 2_000
# 三栏宽度约束：左列表固定、中图弹性伸缩并保住最小宽、右盘口固定且可收起。
_MARKET_LIST_WIDTH = 270
_CHART_MIN_WIDTH = 520
_SIDE_PANEL_WIDTH = 270
# 三栏内容区最小高度：窗口缩小时保底高度，超出后由滚动区兜底；正常窗口下按比例伸缩。
_MARKET_ROW_MIN_HEIGHT = 320
# 页面左右内边距合计（页布局 24px × 2），用于把页面宽度换算成内容区可用宽度。
_PAGE_HORIZONTAL_MARGINS = 48
# 三栏最小宽度加间距（5px × 2）；低于该值时自动收起盘口，避免压缩列表或 K 线头部。
_SIDE_AUTO_COLLAPSE_WIDTH = (
    _PAGE_HORIZONTAL_MARGINS + _MARKET_LIST_WIDTH + _CHART_MIN_WIDTH + _SIDE_PANEL_WIDTH + 10
)
# K 线页头第一行的横向间距，与 top 布局一致，用于计算是否需要隐藏标签。
_HEADER_SPACING = 8
# 页头换行阈值预留的呼吸空间，避免刚好贴边时按钮被压窄导致文字裁切。
_HEADER_COMPACT_GAP = 16
_SYMBOL_COLORS: dict[str, str] = {
    "BTC-USDT": "#F7931A",
    "ETH-USDT": "#627EEA",
    "SOL-USDT": "#14B8A6",
    "DOGE-USDT": "#C2A633",
    "XRP-USDT": "#334155",
    "XMR-USDT": "#FF6B00",
    "LINK-USDT": "#2A5ADA",
}


class KlineSessionDialog(QDialog):
    """涨跌幅与 K 线开盘时间三选一卡片弹窗（24 小时制 / UTC 00:00 / UTC+8 00:00）。"""

    def __init__(self, current_mode: str, parent: QWidget | None = None) -> None:
        """构建基准模式选择弹窗。"""
        super().__init__(parent)
        self.setWindowTitle("涨跌幅与 K 线开盘时间")
        self.setFixedWidth(440)
        self._selected_mode = normalize_kline_session_mode(current_mode).value

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)

        header = QLabel("涨跌幅与 K 线开盘时间", self)
        header.setObjectName("SectionTitle")
        layout.addWidget(header)

        for value, title, _short, desc in KLINE_SESSION_OPTIONS:
            card = QPushButton(self)
            card.setCheckable(True)
            card.setChecked(value == self._selected_mode)
            card.setCursor(Qt.CursorShape.PointingHandCursor)
            card.setObjectName("OptionCard" if value == self._selected_mode else "Ghost")
            card.setStyleSheet(
                "QPushButton { text-align: left; padding: 12px 14px; border-radius: 10px; "
                "border: 1.5px solid %s; }"
                % ("#2563EB" if value == self._selected_mode else "rgba(148, 163, 184, 0.35)")
            )
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(4, 2, 4, 2)
            card_layout.setSpacing(4)
            t_lbl = QLabel(title, card)
            t_lbl.setStyleSheet("font-size: 14px; font-weight: 600;")
            t_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            d_lbl = QLabel(desc, card)
            d_lbl.setObjectName("Muted")
            d_lbl.setWordWrap(True)
            d_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            card_layout.addWidget(t_lbl)
            card_layout.addWidget(d_lbl)
            card.clicked.connect(lambda _=False, v=value: self._choose(v))
            layout.addWidget(card)

    def _choose(self, value: str) -> None:
        self._selected_mode = value
        self.accept()

    def selected_mode(self) -> str:
        """返回用户选择的基准模式。"""
        return self._selected_mode


class MarketPage(BasePage):
    """左侧市场搜索与列表、右侧行情摘要与 K 线。"""

    requires_account = True

    # 用户手动切换盘口面板展开/收起时发出，由主窗口写回持久化设置。
    side_collapsed_changed = Signal(bool)

    def __init__(self, context: DesktopContext, parent: QWidget | None = None) -> None:
        """创建行情中心页面。"""
        super().__init__(
            "行情中心",
            "左侧选择交易对，右侧查看 K 线与行情摘要。",
            context,
            parent,
        )
        tokens = context.theme.tokens
        self._symbols = list(context.symbols or DEFAULT_EXCHANGE_SYMBOLS)
        self._selected = self._symbols[0]
        self._timeframe = "15m"
        self._pending_symbol: str | None = None
        self._request = (self._selected, self._timeframe, self._bar_limit(self._timeframe), True)
        self._applied_key: tuple[str, str] | None = None
        self._kline_key: tuple[str, str] | None = None
        self._kline_loaded_at_ms = 0
        self._force_klines = True
        self._ws_connected = False
        self._market_ws: MarketWebSocketThread | None = None
        self._depth_pending: dict[str, Any] | None = None
        self._trades_pending: list[dict[str, Any]] = []
        # 页头 OHLC 与 24H 高低读数的数据源：REST 快照整体替换，WS 增量在其上合并。
        # 图表的执行上下文（context）关闭后仍可能需要刷新读数，故独立于 MarketChart 缓存。
        self._klines: list[dict[str, Any]] = []
        self._volume_24h = ""
        # 动态流状态：按标签记上次输出时间做限频，``_feed_state`` 用于避免重复状态。
        self._log_at: dict[str, int] = {}
        self._feed_state = ""
        # 盘口面板收起状态：``_side_preferred`` 记录用户手动选择的展开/收起偏好
        # （``None`` 表示尚未手动选择），``_side_auto_collapsed`` 标记当前收起
        # 是否因窗口过窄自动触发；宽度恢复后只有自动收起会还原展开。
        self._side_collapsed = False
        self._side_preferred: bool | None = None
        self._side_auto_collapsed = False
        # 页头响应式状态：窄屏时操作按钮换行到独立一行，避免按钮文字被压缩裁切。
        self._header_compact = False
        self._syncing_header = False

        self._rows: dict[str, MarketRow] = {}
        self._ticker_cache: dict[str, dict[str, Any]] = {}
        self.market_panel = Panel("市场", "USDT 永续 · 24H", self)
        self.market_panel.setFixedWidth(_MARKET_LIST_WIDTH)
        self.search = QLineEdit(self.market_panel)
        self.search.setObjectName("MarketSearch")
        self.search.setPlaceholderText("搜索交易对")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedHeight(32)
        self.search.addAction(
            make_icon("search", tokens.muted, size=14),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self.search.textChanged.connect(self._filter_rows)
        self.market_panel.add_widget(self.search)
        scroll = QScrollArea(self.market_panel)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        list_content = QWidget(scroll)
        list_content.setObjectName("MarketListContent")
        list_layout = QVBoxLayout(list_content)
        list_layout.setContentsMargins(4, 2, 4, 2)
        list_layout.setSpacing(2)
        self._list_layout = list_layout
        for symbol in self._symbols:
            row = MarketRow(
                symbol,
                _SYMBOL_COLORS.get(symbol, "#2563EB"),
                list_content,
            )
            row.clicked.connect(self._select_symbol)
            list_layout.addWidget(row)
            self._rows[symbol] = row
        list_layout.addStretch(1)
        scroll.setWidget(list_content)
        self.market_panel.add_widget(scroll, 1)
        self._rows[self._selected].set_selected(True)

        self.panel = Panel("", "", self)
        # K 线主图吃掉所有剩余宽度，同时保住最小宽度避免被两侧挤压变形。
        self.panel.setMinimumWidth(_CHART_MIN_WIDTH)
        self.header = QWidget(self.panel)
        self.header.installEventFilter(self)
        header_layout = QVBoxLayout(self.header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(6)

        # 第一行只放交易对摘要与视图操作，周期按钮下移，避免两组内容互相挤压。
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)
        self._top_layout = top
        self.symbol_label = QLabel(self._selected, self.header)
        self.symbol_label.setObjectName("MarketTitle")
        self.symbol_label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.perp_badge = StatusBadge("永续", "info", self.header)
        # 交易所已在工作台顶部展示，页内只保留更新逻辑，不再占据标题行。
        self.exchange_badge = StatusBadge("未配置交易所", "neutral", self.header)
        self.exchange_badge.hide()
        self.price = QLabel("--", self.header)
        self.price.setObjectName("HeaderPrice")
        self.price.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.change = QLabel("--", self.header)
        self.change.setObjectName("HeaderChange")
        self.change.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        top.addWidget(self.symbol_label, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.perp_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.price, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.change, 0, Qt.AlignmentFlag.AlignVCenter)
        self.funding_badge = StatusBadge("费率 --", "neutral", self.header)
        self.ls_badge = StatusBadge("多空 --", "neutral", self.header)
        self.sentiment_badge = StatusBadge("情绪 中性", "neutral", self.header)
        top.addWidget(self.funding_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.ls_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.sentiment_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addStretch(1)

        self.refresh_button = QPushButton(self.header)
        self.refresh_button.setObjectName("IconButton")
        self.refresh_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh_button.setIcon(make_icon("refresh", tokens.muted, size=15))
        self.refresh_button.setIconSize(QSize(15, 15))
        self.refresh_button.setToolTip("刷新")
        self.refresh_button.clicked.connect(self.force_refresh)
        # 盘口面板切换：展开时高亮，收起时呈普通次级按钮；点击随时展开/收起右侧面板。
        self.side_toggle_button = QPushButton("« 盘口", self.header)
        self.side_toggle_button.setObjectName("ChipToggle")
        self.side_toggle_button.setCheckable(True)
        self.side_toggle_button.setChecked(True)
        self.side_toggle_button.setMinimumWidth(76)
        self.side_toggle_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.side_toggle_button.setToolTip("展开/收起右侧盘口面板")
        self.side_toggle_button.clicked.connect(self._on_side_toggle_clicked)
        self.session_button = QPushButton(self._session_short_label(), self.header)
        self.session_button.setObjectName("ChipToggle")
        self.session_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.session_button.setToolTip("切换涨跌幅与 K 线开盘时间（24 小时制 / UTC 00:00 / UTC+8 00:00）")
        self.session_button.clicked.connect(self._open_session_dialog)
        top.addWidget(self.session_button)
        top.addWidget(self.refresh_button)
        top.addWidget(self.side_toggle_button)
        header_layout.addLayout(top)

        # 窄屏专用操作行：宽度不足时把会话基准/刷新/盘口按钮整体换行，保证文字完整。
        self._actions_row = QWidget(self.header)
        self._actions_layout = QHBoxLayout(self._actions_row)
        self._actions_layout.setContentsMargins(0, 0, 0, 0)
        self._actions_layout.setSpacing(8)
        self._actions_layout.addStretch(1)
        self._actions_row.hide()
        header_layout.addWidget(self._actions_row)

        # 第二行左侧为 24H 摘要，右侧为等宽周期分段，禁止压缩按钮文字。
        summary_row = QHBoxLayout()
        summary_row.setContentsMargins(0, 0, 0, 0)
        summary_row.setSpacing(8)
        self.stats = QLabel("24H 高 --   低 --   量 --", self.header)
        self.stats.setObjectName("MarketStats")
        self.stats.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        summary_row.addWidget(self.stats, 1)
        self.timeframe_control = SegmentedControl(
            ["1m", "5m", "15m", "30m", "1h", "4h", "1d"],
            self.header,
            current="15m",
        )
        self.timeframe_control.changed.connect(self._change_timeframe)
        for interval in ("1m", "5m", "15m", "30m", "1h", "4h", "1d"):
            button = self.timeframe_control.button(interval)
            if button is not None:
                button.setMinimumWidth(32)
                button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        summary_row.addWidget(self.timeframe_control)
        header_layout.addLayout(summary_row)

        # 保留 OHLC 数据缓存与更新接口，头部默认展示更紧凑的 24H 摘要。
        self.ohlc_label = QLabel("开 --   高 --   低 --   收 --", self.header)
        self.ohlc_label.setObjectName("Muted")
        self.ohlc_label.hide()
        self.panel.add_widget(self.header)

        self.chart = MarketChart(tokens, self)
        self.chart.set_period(self._timeframe)
        self.panel.add_widget(self.chart, 1)

        # 右侧盘口 / 实时成交：分段 Tab 与收起按钮同排，下方直接显示列表表头。
        self.side_panel = Panel("", "", self, spacing=8)
        self.side_panel.setFixedWidth(_SIDE_PANEL_WIDTH)
        for panel_widget in (self.market_panel, self.panel, self.side_panel):
            panel_widget.setMinimumHeight(_MARKET_ROW_MIN_HEIGHT)
        self.side_header = QWidget(self.side_panel)
        side_header_layout = QHBoxLayout(self.side_header)
        side_header_layout.setContentsMargins(0, 0, 0, 0)
        side_header_layout.setSpacing(6)
        self.side_tabs = SegmentedControl(["盘口", "实时成交"], self.side_header, current="盘口")
        side_header_layout.addWidget(self.side_tabs)
        side_header_layout.addStretch(1)
        # 面板收起按钮：隐藏后 K 线图自动占满释放出来的横向空间。
        self.side_collapse_button = QPushButton("收起 »", self.side_header)
        self.side_collapse_button.setObjectName("CollapseToggle")
        self.side_collapse_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.side_collapse_button.setToolTip("收起盘口面板，K 线图占满剩余宽度")
        self.side_collapse_button.clicked.connect(self._collapse_side_panel)
        side_header_layout.addWidget(self.side_collapse_button)
        self.side_panel.add_widget(self.side_header)

        side_scroll = QScrollArea(self.side_panel)
        side_scroll.setWidgetResizable(True)
        side_scroll.setFrameShape(QFrame.Shape.NoFrame)
        side_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.side_stack = QStackedWidget(side_scroll)
        self.depth_panel = DepthPanel(tokens, self.side_stack)
        self.depth_panel.set_color_scheme(context.depth_color)
        self.trade_panel = TradePanel(tokens, self.side_stack)
        self.side_stack.addWidget(self.depth_panel)
        self.side_stack.addWidget(self.trade_panel)
        side_scroll.setWidget(self.side_stack)
        self.side_panel.add_widget(side_scroll, 1)
        # ``changed`` 发出的是 Tab 文本（str），不能直连只接受 int 的 setCurrentIndex。
        self.side_tabs.changed.connect(self._switch_side_tab)

        # 行情流断线横幅：连接中断时提示数据可能过期。
        self.stale_banner = QLabel("行情实时连接中断，数据可能已过期，正在自动重连…", self)
        self.stale_banner.setObjectName("ErrorBanner")
        self.stale_banner.setWordWrap(True)
        self.stale_banner.hide()

        # 底部通栏三页签联动板块（舆情简报 / 衍生品情绪 / 实时动态流）。
        self.sentiment_panel = MarketSentimentPanel(context, self)
        self.sentiment_panel.navigation_requested.connect(self.navigation_requested.emit)
        self.sentiment_panel.summary_updated.connect(self._update_sentiment_badges)
        self.event_log = self.sentiment_panel.event_log

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(5)
        body.addWidget(self.market_panel, 0)
        body.addWidget(self.panel, 1)
        body.addWidget(self.side_panel, 0)
        self.content.setSpacing(8)
        self.content.addWidget(self.stale_banner)
        self.content.addLayout(body, 67)
        self.content.addWidget(self.sentiment_panel, 33)

        context.theme.add_listener(self._on_theme_changed)
        # 盘口配色是独立于主题的偏好，切换后由上下文广播到这里重绘。
        context.add_depth_color_listener(self._on_depth_color_changed)
        context.add_kline_session_listener(self._on_kline_session_changed)

        self._panel_timer = QTimer(self)
        self._panel_timer.setInterval(_PANEL_APPLY_MS)
        self._panel_timer.timeout.connect(self._apply_pending_panels)
        self._fallback_timer = QTimer(self)
        self._fallback_timer.setInterval(_FALLBACK_REFRESH_MS)
        self._fallback_timer.timeout.connect(self._poll_fallback)
        self._apply_market_mode()

    def _on_theme_changed(self, tokens: Any) -> None:
        """主题切换时刷新行情子组件；页面隐藏时延后到重新显示再刷新。"""
        self._run_theme_update(tokens, self._apply_theme_to_children)

    def _apply_theme_to_children(self, tokens: Any) -> None:
        """把主题令牌应用到 K 线图、盘口、成交与舆情面板。"""
        self.chart.apply_theme(tokens)
        self.depth_panel.apply_theme(tokens)
        self.trade_panel.apply_theme(tokens)
        self.sentiment_panel.apply_theme(tokens)

    def _bar_limit(self, timeframe: str) -> int:
        """按周期请求约 30 天历史，供缩放与平移使用。"""
        hours = _TIMEFRAME_HOURS.get(timeframe, 1.0)
        return max(30, min(_MAX_BARS, ceil(_HISTORY_HOURS / hours) + 1))

    def _session_short_label(self) -> str:
        mode = normalize_kline_session_mode(self.context.kline_session_mode).value
        for value, _title, short, _desc in KLINE_SESSION_OPTIONS:
            if value == mode:
                return short
        return "UTC+8"

    def _open_session_dialog(self) -> None:
        """弹出三选一卡片弹窗切换 K 线与涨跌幅基准。"""
        dialog = KlineSessionDialog(self.context.kline_session_mode, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        mode = dialog.selected_mode()
        if mode == self.context.kline_session_mode:
            return
        self.context.set_kline_session_mode(mode)
        self.context.fetch_async(
            lambda client: client.update_ui_settings({"kline_session_mode": mode}),
            lambda _res: self.force_refresh(),
            lambda msg: show_toast(
                self, f"保存 K 线基准失败: {msg}", self.context.theme.tokens, level="warning"
            ),
        )

    def _on_kline_session_changed(self, _mode: str) -> None:
        """K 线与涨跌幅基准变更后更新标签并立即刷新图表与左侧涨跌幅。"""
        self.session_button.setText(self._session_short_label())
        self.force_refresh()

    def _change_timeframe(self, value: str) -> None:
        """切换 K 线周期。"""
        if value not in _TIMEFRAME_HOURS or value == self._timeframe:
            return
        old_period = _HTX_PERIODS.get(self._timeframe)
        self._timeframe = value
        self.chart.set_period(value)
        self._log("FEED", "info", f"周期切换为 {value}，重新订阅 K线/盘口/成交")
        self._resubscribe_selection(self._selected, old_period)
        self.refresh()

    def _switch_side_tab(self, value: str) -> None:
        """按分段按钮文本切换盘口与实时成交页面。"""
        self.side_stack.setCurrentIndex(0 if value == "盘口" else 1)

    def _filter_rows(self, text: str) -> None:
        """按交易对关键词过滤左侧列表。"""
        query = text.strip().lower()
        for symbol, row in self._rows.items():
            row.setVisible(not query or query in symbol.lower())

    def _select_symbol(self, symbol: str) -> None:
        """点击左侧列表后切换交易对。"""
        if symbol not in self._rows or symbol == self._selected:
            return
        old_symbol, old_period = self._selected, _HTX_PERIODS.get(self._timeframe)
        self._selected = symbol
        self.symbol_label.setText(symbol)
        self._sync_header_badges()
        self._log("FEED", "info", f"切换交易对 {old_symbol} → {symbol}", symbol=symbol)
        for code, row in self._rows.items():
            row.set_selected(code == symbol)
        self._resubscribe_selection(old_symbol, old_period)
        self.sentiment_panel.set_symbol(symbol)
        if self._loading:
            self._pending_symbol = symbol
            QTimer.singleShot(200, self._retry_pending)
            return
        self.refresh()

    def _retry_pending(self) -> None:
        """等待当前请求结束后重试用户选择。"""
        if self._loading:
            QTimer.singleShot(200, self._retry_pending)
            return
        if self._pending_symbol is not None:
            self._pending_symbol = None
            self.refresh()

    def _log(
        self,
        tag: str,
        level: str,
        message: str,
        *,
        symbol: str | None = None,
        throttle_ms: int = 0,
    ) -> None:
        """往底部动态流写一条记录。

        Args:
            tag: 标签代码（``TICKER`` / ``KLINE`` / ``DEPTH`` / ``FEED`` / ``AI``）。
            level: ``info`` / ``success`` / ``warning`` / ``danger``。
            message: 正文。
            symbol: 交易对，缺省为当前选中项；系统事件传 ``系统``。
            throttle_ms: 同类记录的最小间隔，用于压制高频推送。
        """
        if throttle_ms > 0:
            now = self._now_ms()
            if now - self._log_at.get(tag, 0) < throttle_ms:
                return
            self._log_at[tag] = now
        self.event_log.push(tag, level, symbol or self._selected, message)

    def _set_feed_state(self, text: str, tone: str) -> None:
        """更新动态流右上角的行情通道状态（状态未变时不重写）。"""
        if text == self._feed_state:
            return
        self._feed_state = text
        self.event_log.set_feed_state(text, tone)

    def _on_depth_color_changed(self, scheme: str) -> None:
        """系统设置切换盘口配色后立即重绘，并记一条动态。"""
        self.depth_panel.set_color_scheme(scheme)
        label = "A股（买红卖绿）" if scheme == "cn" else "交易所（卖红买绿）"
        self._log("FEED", "info", f"盘口配色切换为{label}", symbol="系统")

    # ------------------------------------------------------------------
    # 盘口面板展开/收起：固定宽度防裁切 + 窄屏自动收起 + 用户偏好优先。
    # ------------------------------------------------------------------

    def side_collapsed(self) -> bool:
        """盘口面板当前是否处于收起状态。"""
        return self._side_collapsed

    def set_side_collapsed(self, collapsed: bool, *, save: bool = False) -> None:
        """应用盘口面板收起状态；K 线图自动占满释放出来的横向空间。

        Args:
            collapsed: 为真时隐藏右侧面板，为假时重新展开。
            save: 为真时发射 :attr:`side_collapsed_changed`，
                由主窗口写回持久化设置；启动恢复偏好时应保持缺省以免回写。
        """
        collapsed = bool(collapsed)
        if collapsed == self._side_collapsed:
            return
        self._side_collapsed = collapsed
        self.side_panel.setVisible(not collapsed)
        self.side_toggle_button.setChecked(not collapsed)
        if save:
            self.side_collapsed_changed.emit(collapsed)

    def _on_side_toggle_clicked(self, checked: bool) -> None:
        """点击 K 线工具栏「盘口」按钮：记录手动偏好并应用。"""
        self._side_preferred = checked
        self._side_auto_collapsed = False
        self.set_side_collapsed(not checked, save=True)

    def _collapse_side_panel(self) -> None:
        """点击面板右上角「收起 »」：记录手动偏好并应用。"""
        self._side_preferred = False
        self._side_auto_collapsed = False
        self.set_side_collapsed(True, save=True)

    def resizeEvent(self, event: QResizeEvent) -> None:
        """页面尺寸变化时按内容区可用宽度自动收起/恢复盘口面板。"""
        super().resizeEvent(event)
        self._update_side_auto_collapse()
        self._sync_header_badges()

    def showEvent(self, event: QShowEvent) -> None:
        """页面显示时校准一次自动收起（隐藏期间布局尺寸可能已变化）。"""
        super().showEvent(event)
        self._update_side_auto_collapse()
        self._sync_header_badges()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """K 线页头宽度变化（含盘口收起/展开）时同步标签显隐。"""
        if watched is self.header and event.type() == QEvent.Type.Resize:
            self._sync_header_badges()
        return super().eventFilter(watched, event)

    def _sync_header_badges(self) -> None:
        """页头变窄时按优先级隐藏尾部标签，并自动换行操作按钮避免文字被裁切。

        核心信息（交易对、永续徽章、价格、涨跌幅）始终完整显示；空间足够时
        操作按钮留在第一行右侧，资金费率、多空比、情绪标签按顺序从尾部隐藏；
        空间不足时操作按钮整体换到独立一行，仍保留全部文案。
        """
        if self._syncing_header:
            return
        available = self.header.width()
        if available <= 0:
            return
        self._syncing_header = True
        try:
            # 交易对名不允许被挤压截断，始终按完整文案占用宽度。
            self.symbol_label.setMinimumWidth(self.symbol_label.sizeHint().width())
            core = (self.symbol_label, self.perp_badge, self.price, self.change)
            actions = (
                self.session_button,
                self.refresh_button,
                self.side_toggle_button,
            )
            optional = (self.funding_badge, self.ls_badge, self.sentiment_badge)
            spacing = _HEADER_SPACING
            core_width = sum(widget.sizeHint().width() for widget in core)
            core_width += spacing * (len(core) - 1)
            actions_width = sum(widget.sizeHint().width() for widget in actions)
            actions_width += spacing * (len(actions) - 1)
            compact = (
                available
                < core_width + spacing + actions_width + _HEADER_COMPACT_GAP
            )
            self._set_header_compact(compact)
            fixed_width = (
                core_width if compact else core_width + spacing + actions_width
            )
            keep = len(optional)
            while keep > 0:
                needed = (
                    fixed_width
                    + sum(widget.sizeHint().width() for widget in optional[:keep])
                    + spacing * keep
                )
                if needed <= available:
                    break
                keep -= 1
            for index, badge in enumerate(optional):
                badge.setVisible(index < keep)
        finally:
            self._syncing_header = False

    def _set_header_compact(self, compact: bool) -> None:
        """窄屏时把操作按钮移到第二行，宽屏时收回第一行右侧。"""
        if compact == self._header_compact:
            return
        self._header_compact = compact
        actions = (
            self.session_button,
            self.refresh_button,
            self.side_toggle_button,
        )
        source = self._top_layout if compact else self._actions_layout
        target = self._actions_layout if compact else self._top_layout
        for widget in actions:
            source.removeWidget(widget)
            target.addWidget(widget)
        self._actions_row.setVisible(compact)

    def _update_side_auto_collapse(self) -> None:
        """按内容区可用宽度自动收起或恢复盘口面板。

        可用宽度低于阈值（三栏放不下）时自动收起，但不覆盖用户手动偏好，
        用户仍可点「盘口」展开；宽度恢复后仅还原来自自动触发的收起，
        用户手动收起的面板保持原状。
        """
        available = self.width() - _PAGE_HORIZONTAL_MARGINS
        if available < _SIDE_AUTO_COLLAPSE_WIDTH:
            if not self._side_collapsed and self._side_preferred is not True:
                self._side_auto_collapsed = True
                self.set_side_collapsed(True)
            return
        if self._side_auto_collapsed and self._side_collapsed:
            self._side_auto_collapsed = False
            self.set_side_collapsed(False)

    def _apply_market_mode(self) -> None:
        """准备行情通道：实时流优先，轮询只作为断线兜底。

        模拟账户只是把下单换成本地撮合，行情仍然是交易所公共行情，
        所以与实盘共用同一条实时流。不能因为 ``demo`` 就退化成慢速轮询，
        否则盘口、K 线与页头读数都会比实盘明显滞后。
        """
        # 按上下文实时判定而非读页面缓存的 ``_blocked``：账户切换回调可能
        # 早于基类刷新空态，读缓存会拿到上一个账户的结果。
        if not self.account_ready():
            self._stop_market_stream()
            self._fallback_timer.stop()
            self.stale_banner.hide()
            self._set_feed_state("未连接", "neutral")
            self._log(
                "FEED",
                "warning",
                "未选择账户，行情通道已停用",
                symbol="系统",
                throttle_ms=5_000,
            )
            return
        self._ensure_market_stream()
        if not self._ws_connected:
            self._start_poll_fallback()

    def _start_poll_fallback(self) -> None:
        """实时流尚未连上或已断开时启用兜底轮询。"""
        if not self._fallback_timer.isActive():
            self._fallback_timer.start()
            self._set_feed_state("兜底轮询", "warning")
            self._log(
                "FEED",
                "warning",
                f"实时流不可用，改用 {_FALLBACK_REFRESH_MS // 1000}s 兜底轮询",
                symbol="系统",
            )

    def _poll_fallback(self) -> None:
        """兜底轮询：实时流恢复后立即停表，避免与推送重复取数。"""
        if self._ws_connected:
            self._fallback_timer.stop()
            return
        self.refresh()

    def _ensure_market_stream(self) -> None:
        """启动行情实时流；未配置令牌（单测环境）或已启动时跳过。"""
        if self._market_ws is not None or not self.context.token:
            return
        from astra_trade.libs.common.config import get_settings

        ws = MarketWebSocketThread(get_settings().supervisor_url, self.context.token)
        ws.event_received.connect(self._on_market_event)
        ws.connection_changed.connect(self._on_ws_connection)
        ws.start()
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(ws.stop)
        self._market_ws = ws

    def _stop_market_stream(self) -> None:
        """停止行情实时流；仅在没有可用账户时调用。"""
        ws = self._market_ws
        self._market_ws = None
        self._ws_connected = False
        if ws is not None:
            ws.stop()

    def _on_ws_connection(self, connected: bool, message: str) -> None:
        """行情流连接状态变化：同步订阅并切换兜底策略。"""
        self._ws_connected = connected
        if connected:
            self.stale_banner.hide()
            self.stale_banner.setToolTip("")
            self._fallback_timer.stop()
            self._set_feed_state("实时流", "success")
            self._log(
                "FEED",
                "success",
                "行情实时流已连接，推送接管增量",
                symbol="系统",
                throttle_ms=5_000,
            )
            self._sync_subscriptions()
            # 重连后先拉一次 REST 快照重同步历史，再由推送接管增量。
            self.refresh()
        else:
            # 失败原因挂到悬浮提示：连接失败时只剩下兜底轮询，
            # 光看横幅文案无法区分是令牌失效、端口不通还是上游拒绝。
            self.stale_banner.setToolTip(message)
            self.stale_banner.show()
            self._set_feed_state("已断开", "danger")
            self._log(
                "FEED",
                "danger",
                f"行情实时流断开：{message or '原因未知'}",
                symbol="系统",
                throttle_ms=5_000,
            )
            self._start_poll_fallback()

    def _sync_subscriptions(self) -> None:
        """把当前页面兴趣（列表 + 选中交易对）发给 Supervisor。"""
        ws = self._market_ws
        if ws is None or not self._ws_connected:
            return
        # 未配置账户时不订阅任何行情，避免上游用默认交易所兜底取数。
        if not self.account_ready():
            return
        ws.send_message({"op": "sub", "channel": "tickers", "symbols": list(self._symbols)})
        symbol, period = self._selected, _HTX_PERIODS.get(self._timeframe, "60min")
        ws.send_message({"op": "sub", "channel": "kline", "symbol": symbol, "period": period})
        ws.send_message({"op": "sub", "channel": "depth", "symbol": symbol})
        ws.send_message({"op": "sub", "channel": "trades", "symbol": symbol})
        self._log(
            "FEED",
            "info",
            f"订阅 {len(self._symbols)} 个交易对行情 + {symbol} {self._timeframe} K线/盘口/成交",
            symbol="系统",
            throttle_ms=1_000,
        )

    def _resubscribe_selection(self, old_symbol: str, old_period: str | None) -> None:
        """切换交易对/周期后按需调整上游订阅。"""
        ws = self._market_ws
        if ws is None or not self._ws_connected:
            return
        if old_period is not None:
            ws.send_message(
                {"op": "unsub", "channel": "kline", "symbol": old_symbol, "period": old_period}
            )
            ws.send_message({"op": "unsub", "channel": "depth", "symbol": old_symbol})
            ws.send_message({"op": "unsub", "channel": "trades", "symbol": old_symbol})
        self._sync_subscriptions()

    def _on_market_event(self, event: dict[str, Any]) -> None:
        """分发一条行情推送事件。"""
        channel = event.get("channel")
        if channel == "state":
            self._on_ws_connection(bool(event.get("connected")), "")
        elif channel == "agent":
            self._on_agent_event(event.get("data") or {})
        elif channel == "ticker":
            self._on_ticker_event(event.get("data") or {})
        elif channel == "kline":
            self._on_kline_event(event.get("data") or {})
        elif channel == "depth":
            self._depth_pending = event.get("data") or {}
            self._panel_timer.start()
        elif channel == "trades":
            items = event.get("items")
            if isinstance(items, list):
                self._trades_pending.extend(item for item in items if isinstance(item, dict))
                self._trades_pending = self._trades_pending[-200:]
                self._panel_timer.start()

    def _on_agent_event(self, data: dict[str, Any]) -> None:
        """展示机会扫盘摘要、AI 每次调用结果与每轮运行摘要；完整入参只看模型日志。"""
        if data.get("event") == "signal_scan":
            source = "手动扫描" if data.get("source") == "manual" else "定时扫盘"
            mode = str(data.get("mode") or "shadow")
            created = int(data.get("signals_created") or 0)
            candidates = int(data.get("candidates") or 0)
            level = "success" if candidates > 0 else ("warning" if created > 0 else "info")
            regime_map = {
                "TREND_UP": "上升趋势",
                "TREND_DOWN": "下降趋势",
                "RANGE": "区间震荡",
                "TRANSITION": "过渡观望",
            }
            parts: list[str] = []
            raw_items = data.get("items")
            if isinstance(raw_items, list):
                for item in raw_items:
                    if not isinstance(item, dict):
                        continue
                    sym = str(item.get("symbol") or "-")
                    reg_raw = str(item.get("regime") or "TRANSITION")
                    reg = f"{regime_map.get(reg_raw, reg_raw)}({reg_raw})"
                    winner = item.get("winner")
                    item_created = int(item.get("signals_created") or 0)
                    if winner:
                        direction = str(item.get("direction") or "")
                        score = item.get("score")
                        score_text = f" {score}分" if score is not None else ""
                        parts.append(f"{sym}: {reg} · 通过闸门 {winner} {direction}{score_text}")
                    elif item_created > 0:
                        parts.append(f"{sym}: {reg} · 闸门拦截({item_created})")
                    else:
                        parts.append(f"{sym}: {reg} · 未命中")
            detail = " | ".join(parts) if parts else f"扫描 {int(data.get('scanned') or 0)} 个币种"
            message = f"{source}({mode}) · {detail}"
            self.event_log.push("SIGNAL", level, "扫盘", message, data.get("created_at_ms"))
            return
        if data.get("event") == "cycle" or "request" not in data:
            status = str(data.get("status") or "ok")
            level = "danger" if status == "failed" else "success"
            result = data.get("result")
            message = str(data.get("error") or "")
            if not message and isinstance(result, dict):
                message = agent_result_text({"response": result})
            elif message:
                # 模型校验异常会带多行堆栈，这里压成一行并限长。
                message = " ".join(message.split())[:160]
            tokens = int(data.get("prompt_tokens") or 0) + int(data.get("completion_tokens") or 0)
            self._log("AI", level, f"运行结束 {status} · {tokens} tokens · {message}", symbol="AI")
            return
        model = str(data.get("model") or "未知模型")
        task = AI_TASK_LABELS.get(str(data.get("task") or ""), str(data.get("task") or ""))
        call_id = str(data.get("call_id") or "")
        level = "danger" if data.get("status") == "error" else "info"
        message = (
            f"{model} [{task}] {agent_result_text(data)} "
            f"Token={data.get('prompt_tokens', 0)}+{data.get('completion_tokens', 0)}"
        )
        self.event_log.push("AI", level, "AI", message, data.get("created_at_ms"))
        self.event_log.summary.setToolTip(f"调用 {call_id}\n{message}")

    def _on_ticker_event(self, data: dict[str, Any]) -> None:
        """处理单条行情快照：更新列表行与选中页头。"""
        symbol = str(data.get("symbol", ""))
        if not symbol:
            return
        payload = dict(data)
        mode = self.context.kline_session_mode
        prev = self._ticker_cache.get(symbol)
        day_open = payload.get("day_open") or (prev.get("day_open") if isinstance(prev, dict) else None)
        if mode != "rolling_24h" and day_open is not None:
            payload["day_open"] = day_open
            pct = compute_session_change_pct(
                payload.get("last_price"),
                mode=mode,
                ticker_change_24h=payload.get("change_percent_24h"),
                day_open=day_open,
            )
            if pct is not None:
                payload["change_percent_24h"] = pct
        self._ticker_cache[symbol] = payload
        row = self._rows.get(symbol)
        if row is not None:
            row.set_ticker(payload)
        if symbol == self._selected:
            self._update_price_change(
                payload.get("last_price", "0"), payload.get("change_percent_24h", "0")
            )
            self.chart.set_last_price(payload.get("last_price", "0"))
            # 24H 成交量只能来自 ticker；K 线推送不含该字段。
            volume = payload.get("volume_24h")
            if volume is not None:
                self._volume_24h = compact_number(volume)
                self._refresh_session_stats()
            self._log(
                "TICKER",
                "info",
                f"最新价 {price_text(payload.get('last_price'))} · "
                f"涨跌 {decimal_text(payload.get('change_percent_24h'), 2)}%",
                symbol=symbol,
                throttle_ms=_TICKER_LOG_MS,
            )

    def _on_kline_event(self, data: dict[str, Any]) -> None:
        """处理形成中 K 线增量。"""
        if str(data.get("symbol", "")) != self._selected:
            return
        if str(data.get("timeframe", "")) != _HTX_PERIODS.get(self._timeframe):
            return
        # 非 UTC+8 模式下日线由 1h 重采样生成，HTX 原生 1d 推送桶边界不同，避免错位新开桶。
        if self._timeframe == "1d" and self.context.kline_session_mode != "utc_8":
            return
        self.chart.update_last_bar(data)
        self._merge_kline(data)
        self._log(
            "KLINE",
            "info",
            f"{self._timeframe} 收 {price_text(data.get('close'))} 量 {data.get('volume', '--')}",
            throttle_ms=_KLINE_LOG_MS,
        )

    def _apply_pending_panels(self) -> None:
        """冲洗盘口与逐笔面板的待刷新数据。"""
        self._panel_timer.stop()
        if self._depth_pending:
            depth = self._depth_pending
            self._depth_pending = None
            self.depth_panel.set_depth(depth)
            self.depth_panel.set_last_price(
                self._ticker_cache.get(self._selected, {}).get("last_price", "0")
            )
            bids = depth.get("bids") if isinstance(depth.get("bids"), list) else []
            asks = depth.get("asks") if isinstance(depth.get("asks"), list) else []
            self._log(
                "DEPTH",
                "info",
                f"盘口刷新：买 {len(bids)} 档 / 卖 {len(asks)} 档",
                throttle_ms=_DEPTH_LOG_MS,
            )
        if self._trades_pending:
            self.trade_panel.append_trades(self._trades_pending)
            self._trades_pending = []

    def _merge_kline(self, bar: dict[str, Any]) -> None:
        """把形成中的 K 线并入页头缓存并重绘读数。

        推送频率可达 10Hz，因此只维护尾部窗口：同一根覆盖、新周期追加；
        更早的历史补发直接忽略，下一次 REST 快照会整体校准。

        Args:
            bar: ``open_time_ms/open/high/low/close/volume`` 字典。
        """
        open_time = _as_int(bar.get("open_time_ms"))
        if open_time <= 0:
            return
        rows = self._klines
        if rows and _as_int(rows[-1].get("open_time_ms")) == open_time:
            rows[-1] = bar
        elif not rows or open_time > _as_int(rows[-1].get("open_time_ms")):
            rows.append(bar)
        else:
            return
        self._update_ohlc(rows)
        self._refresh_session_stats()

    def _refresh_session_stats(self) -> None:
        """用 K 线缓存与最新 ticker 重算页头的 24H 高低与成交量。"""
        high, low = _session_high_low(self._klines)
        self.stats.setText(
            f"24H 高 {price_text(high) if high else '--'}   "
            f"低 {price_text(low) if low else '--'}   量 {self._volume_24h or '--'}"
        )

    def _update_sentiment_badges(self, data: dict[str, Any]) -> None:
        """根据舆情与衍生品快照更新页头情绪胶囊。"""
        funding = data.get("funding_rate")
        if funding is None:
            self.funding_badge.setText("资金费率 --")
            self.funding_badge.set_tone("neutral")
        else:
            try:
                fval = float(funding)
            except (TypeError, ValueError):
                self.funding_badge.setText("资金费率 --")
                self.funding_badge.set_tone("neutral")
            else:
                self.funding_badge.setText(f"资金费率 {fval * 100:+.4f}%")
                self.funding_badge.set_tone("success" if fval >= 0 else "danger")

        ls_val = data.get("elite_account_ls")
        if ls_val is None:
            self.ls_badge.setText("多空比 --")
            self.ls_badge.set_tone("neutral")
        else:
            try:
                lval = float(ls_val)
            except (TypeError, ValueError):
                self.ls_badge.setText("多空比 --")
                self.ls_badge.set_tone("neutral")
            else:
                self.ls_badge.setText(f"多空比 {lval:.2f}")
                if lval >= 1.2:
                    self.ls_badge.set_tone("success")
                elif lval <= 0.85:
                    self.ls_badge.set_tone("danger")
                else:
                    self.ls_badge.set_tone("info")

        label = str(data.get("label") or "").strip()
        score = data.get("composite_score")
        fng = data.get("fng")
        if label:
            score_part = f" {float(score):+.2f}" if isinstance(score, (int, float)) else ""
            fng_part = f" · FnG {fng}" if fng is not None else ""
            self.sentiment_badge.setText(f"情绪 {label}{score_part}{fng_part}")
            lower = label.lower()
            if any(k in lower for k in ("bull", "greed", "偏多", "乐观")):
                self.sentiment_badge.set_tone("success")
            elif any(k in lower for k in ("bear", "fear", "偏空", "恐慌")):
                self.sentiment_badge.set_tone("danger")
            else:
                self.sentiment_badge.set_tone("info")
        else:
            self.sentiment_badge.setText("情绪 --")
            self.sentiment_badge.set_tone("neutral")
        # 标签文案变化会改变宽度，重算显隐避免被挤压裁切。
        self._sync_header_badges()

    def refresh(self) -> None:
        """WS 健康时跳过 REST 轮询；否则在后台读取前捕获界面选择。"""
        symbols = list(self.context.symbols or DEFAULT_EXCHANGE_SYMBOLS)
        if symbols != self._symbols:
            self._rebuild_symbol_rows(symbols)
            self._ticker_cache = {}
            self._klines = []
            self._volume_24h = ""
            self._applied_key = None
            self._kline_key = None
            self._kline_loaded_at_ms = 0
            self._force_klines = True
        if self._loading:
            self._pending_symbol = self._selected
            QTimer.singleShot(200, self._retry_pending)
            return
        self._request = self._build_request()
        self.sentiment_panel.refresh_data()
        if self._ws_connected and self._request[:2] == self._applied_key and not self._request[3]:
            # 实时流接管增量，且 K 线缓存未过期：无需 REST 轮询。
            # need_klines 为真（切换交易对/周期，或缓存超过 _KLINE_REFRESH_MS）时必须
            # 继续走 REST，否则页头 OHLC 与 24H 高低量会一直停在首次快照上。
            return
        super().refresh()

    def force_refresh(self) -> None:
        """手动刷新：忽略 K 线降频间隔，立即重拉历史。"""
        self._force_klines = True
        self.refresh()

    def _build_request(self) -> tuple[str, str, int, bool]:
        """捕获本次请求参数，并判断是否需要重新拉取 K 线。

        Returns:
            ``(交易对, 周期, K 线数量, 是否请求 K 线)``。
        """
        symbol, timeframe = self._selected, self._timeframe
        key = (symbol, timeframe)
        stale = self._now_ms() - self._kline_loaded_at_ms >= _KLINE_REFRESH_MS
        need_klines = self._force_klines or key != self._kline_key or stale
        self._force_klines = False
        return symbol, timeframe, self._bar_limit(timeframe), need_klines

    @staticmethod
    def _now_ms() -> int:
        """单调时钟毫秒数，不受系统时间调整影响。"""
        return int(time.monotonic() * 1000)

    def _rebuild_symbol_rows(self, symbols: list[str]) -> None:
        """按交易所币种配置重建左侧市场列表。"""
        for row in self._rows.values():
            self._list_layout.removeWidget(row)
            row.deleteLater()
        self._rows = {}
        self._symbols = symbols
        if self._selected not in self._symbols:
            self._selected = self._symbols[0] if self._symbols else ""
        self.symbol_label.setText(self._selected or "未配置币种")
        self._sync_header_badges()
        for symbol in self._symbols:
            row = MarketRow(
                symbol,
                _SYMBOL_COLORS.get(symbol, "#2563EB"),
                self._list_layout.parentWidget(),
            )
            row.clicked.connect(self._select_symbol)
            self._list_layout.insertWidget(self._list_layout.count() - 1, row)
            self._rows[symbol] = row
        for symbol, row in self._rows.items():
            row.set_selected(symbol == self._selected)

    def on_account_scope_changed(self) -> None:
        """切换账户后清空本地行情缓存，避免串用上一账户/交易所的数据。"""
        self._rebuild_symbol_rows(list(self.context.symbols or DEFAULT_EXCHANGE_SYMBOLS))
        self._ticker_cache = {}
        self._klines = []
        self._volume_24h = ""
        self._applied_key = None
        self._kline_key = None
        self._kline_loaded_at_ms = 0
        self._force_klines = True
        self._apply_market_mode()
        self._log("FEED", "info", "账户作用域变化，已清空行情缓存并重新判定通道", symbol="系统")
        exchange = self.context.exchange_scope()
        self.exchange_badge.set_status(
            exchange or "未配置交易所", "info" if exchange else "neutral"
        )

    def fetch_data(self, client: SupervisorApiClient) -> Any:
        """后台读取当前账户所属交易所的行情快照与 K 线。"""
        symbol, timeframe, limit, need_klines = self._request
        symbols = list(self._symbols)
        if not symbol or not symbols:
            return {"market": {}, "tickers": {}, "errors": ["交易所尚未配置可选币种"]}
        account_args = self.account_args()
        tickers: dict[str, dict[str, Any]] = {}
        market: dict[str, Any] = {}
        errors: list[str] = []
        with ThreadPoolExecutor(max_workers=2) as pool:
            ticker_future = pool.submit(
                client.market_tickers,
                symbols,
                timeout=_TICKERS_TIMEOUT,
                **account_args,
            )
            kline_future = (
                pool.submit(
                    client.market,
                    symbol,
                    timeframe,
                    limit,
                    timeout=_KLINE_TIMEOUT,
                    **account_args,
                )
                if need_klines
                else None
            )
            try:
                payload = ticker_future.result()
            except Exception as exc:
                errors.append(f"行情列表获取失败: {exc}")
            else:
                items = payload.get("tickers") if isinstance(payload, dict) else None
                if isinstance(items, dict):
                    tickers = {
                        str(code): value for code, value in items.items() if isinstance(value, dict)
                    }
            if kline_future is not None:
                try:
                    result = kline_future.result()
                except Exception as exc:
                    errors.append(f"K 线获取失败: {exc}")
                else:
                    if isinstance(result, dict):
                        market = result
        return {"market": market, "tickers": tickers, "errors": errors}

    def apply_data(self, data: Any) -> None:
        """更新左侧列表、右侧摘要与 K 线。"""
        if not isinstance(data, dict):
            return

        tickers = data.get("tickers") if isinstance(data.get("tickers"), dict) else {}
        for code, ticker in tickers.items():
            if isinstance(ticker, dict):
                self._ticker_cache[code] = ticker
        for code, row in self._rows.items():
            ticker = self._ticker_cache.get(code)
            if isinstance(ticker, dict):
                row.set_ticker(ticker)
            else:
                row.set_unavailable()

        market = data.get("market") if isinstance(data.get("market"), dict) else {}
        if market:
            self._apply_market(market)
        else:
            # 轻量刷新：只同步页头价格，保留当前 K 线与视窗。
            ticker = self._ticker_cache.get(self._request[0])
            if isinstance(ticker, dict):
                price = ticker.get("last_price", "0")
                self._update_price_change(price, ticker.get("change_percent_24h", "0"))
                self.chart.set_last_price(price)
                # 实时流可能已断开，成交量只能靠 REST tickers 跟上。
                volume = ticker.get("volume_24h")
                if volume is not None:
                    self._volume_24h = compact_number(volume)
                    self._refresh_session_stats()

        errors = data.get("errors") if isinstance(data.get("errors"), list) else []
        if errors:
            self.error_label.setText("；".join(str(item) for item in errors))
            self.error_label.show()

    def _apply_market(self, market: dict[str, Any]) -> None:
        """应用选中交易对的行情摘要与 K 线。"""
        ticker = market.get("ticker") if isinstance(market.get("ticker"), dict) else {}
        price = ticker.get("last_price", "0")
        self._update_price_change(price, ticker.get("change_percent_24h", "0"))

        klines = market.get("klines")
        if not isinstance(klines, list):
            return
        items = [item for item in klines if isinstance(item, dict)]
        # 页头读数以缓存为准：REST 快照整体替换，WS 增量在其上合并。
        self._klines = items
        self._volume_24h = compact_number(ticker.get("volume_24h", "0"))
        self._refresh_session_stats()
        self._update_ohlc(items)

        key = (self._request[0], self._request[1])
        reset_view = key != self._applied_key
        self._applied_key = key
        self._kline_key = key
        self._kline_loaded_at_ms = self._now_ms()
        self.chart.set_klines(items, reset_view=reset_view)
        self.chart.set_last_price(price)

    def _update_price_change(self, price: Any, change: Any) -> None:
        """更新页头最新价与涨跌幅。"""
        self.price.setText(price_text(price))
        positive = is_positive(change)
        arrow = "▲" if positive is True else "▼" if positive is False else "—"
        self.change.setText(f"{arrow} {decimal_text(change, 2)}%")
        self.change.setProperty(
            "trend",
            "up" if positive is True else "down" if positive is False else "flat",
        )
        self._repolish(self.change)
        self._sync_header_badges()

    def _update_ohlc(self, items: list[dict[str, Any]]) -> None:
        """更新精简 OHLC 信息条。"""
        if not items:
            self.ohlc_label.setText("开 --   高 --   低 --   收 --")
            return
        latest = items[-1]
        self.ohlc_label.setText(
            f"开 {price_text(latest.get('open'))}   "
            f"高 {price_text(latest.get('high'))}   "
            f"低 {price_text(latest.get('low'))}   "
            f"收 {price_text(latest.get('close'))}"
        )

    @staticmethod
    def _repolish(widget: QWidget) -> None:
        """刷新动态属性样式。"""
        style = widget.style()
        if style is not None:
            style.unpolish(widget)
            style.polish(widget)


def _as_int(value: object) -> int:
    """把推送/接口字段安全转换为整数时间戳；非法值按 0 处理。"""
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return 0


def _session_high_low(items: list[dict[str, Any]]) -> tuple[str, str]:
    """从最近 24 小时 K 线计算高/低。"""
    if not items:
        return "", ""
    timestamps = [_as_int(item.get("open_time_ms")) for item in items]
    last_time = max(timestamps)
    cutoff = last_time - 24 * 3_600_000
    selected = [item for item in items if _as_int(item.get("open_time_ms")) >= cutoff]
    if not selected:
        selected = items[-1:]
    highs: list[Decimal] = []
    lows: list[Decimal] = []
    for item in selected:
        try:
            highs.append(Decimal(str(item.get("high", "0"))))
            lows.append(Decimal(str(item.get("low", "0"))))
        except (InvalidOperation, ValueError):
            continue
    if not highs or not lows:
        return "", ""
    return str(max(highs)), str(min(lows))


__all__ = ["MarketPage"]
