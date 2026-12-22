"""交易管理页面。"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from astra_trade.desktop.api.api_client import SupervisorApiClient
from astra_trade.desktop.components.charts.pnl_charts import (
    BidirectionalBarChart,
    MiniBar,
    PnlAreaChart,
    Sparkline,
    SymbolDonutChart,
    pnl_color,
)
from astra_trade.desktop.components.common.combo import ComboBox
from astra_trade.desktop.components.common.confirm_dialog import confirm, error
from astra_trade.desktop.components.common.data_table import Column, DataTable
from astra_trade.desktop.components.common.empty_state import EmptyStateWidget
from astra_trade.desktop.components.common.inline_actions import InlineAction, InlineActionsCell
from astra_trade.desktop.components.common.kpi_card import KpiCard
from astra_trade.desktop.components.common.loading import LoadingButton, LoadingOverlay
from astra_trade.desktop.components.common.panel import Panel
from astra_trade.desktop.components.common.segmented_control import SegmentedControl
from astra_trade.desktop.components.common.toast import show_toast
from astra_trade.desktop.components.trading.position_row_card import PositionRowCard
from astra_trade.desktop.components.trading.symbol_row_card import (
    SymbolRowCard,
    fill_count,
    is_position_only,
    share_text,
    win_rate_text,
)
from astra_trade.desktop.stores.context import DesktopContext
from astra_trade.desktop.styles.icons import make_icon
from astra_trade.desktop.utils.formatting import (
    decimal_text,
    is_positive,
    price_text,
    signed_text,
    time_text,
)
from astra_trade.desktop.utils.labels import (
    ORDER_STATUS,
    ORDER_TYPE,
    code_label,
    order_action_label,
)
from astra_trade.desktop.views.base import BasePage

_OPEN_STATUSES = {
    "pending_new",
    "new",
    "partially_filled",
    "cancel_pending",
    "unknown",
}
# 盈亏分析默认统计区间（天）。
_PNL_DAYS = 30
# 「按交易日」区间预设文案 -> 天数。
_RANGE_DAYS = {"近7天": 7, "近30天": 30, "近90天": 90}


def _order_price(item: dict[str, Any]) -> str:
    """订单价格：市价单没有委托价，退回成交均价，始终展示具体数额。"""
    for key in ("price", "avg_price"):
        value = item.get(key)
        try:
            number = Decimal(str(value))
        except (InvalidOperation, TypeError, ValueError):
            continue
        if number > 0:
            return price_text(number)
    return "--"


class TradingPage(BasePage):
    """当前委托、持仓、历史订单与盈亏分析。"""

    requires_account = True

    def __init__(self, context: DesktopContext, parent: QWidget | None = None) -> None:
        """创建页面。"""
        super().__init__(
            "交易管理",
            "当前委托、持仓、历史订单与盈亏分析；交易事件已迁至审计中心。",
            context,
            parent,
        )
        tokens = context.theme.tokens
        self._orders_raw: list[dict[str, Any]] = []
        self._positions_raw: list[dict[str, Any]] = []
        self._positions_view: list[dict[str, Any]] = []
        self._pnl: dict[str, Any] = {}
        self._busy_count = 0
        # 盈亏分析当前统计区间与盘口配色（cn/intl，用于盈亏语义色解析）。
        self._pnl_days = _PNL_DAYS
        self._pnl_scheme = context.depth_color if context.depth_color in {"cn", "intl"} else "cn"
        context.add_depth_color_listener(self._on_depth_color_changed)

        self.panel = Panel("订单与持仓", "撤单与平仓需二次确认", self)
        self.tabs = QTabWidget(self)
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setDrawBase(False)
        self.tabs.tabBar().setExpanding(False)

        self.orders = DataTable(
            [
                Column("订单ID", resize=QHeaderView.ResizeMode.Fixed, width=1),
                Column("下单时间", resize=QHeaderView.ResizeMode.Fixed, width=150),
                Column("交易对", resize=QHeaderView.ResizeMode.Fixed, width=110),
                Column("方向", resize=QHeaderView.ResizeMode.Fixed, width=70),
                Column("类型", resize=QHeaderView.ResizeMode.Fixed, width=90),
                Column("价格", resize=QHeaderView.ResizeMode.Fixed, width=100),
                Column("数量", resize=QHeaderView.ResizeMode.Fixed, width=100),
                Column("状态", resize=QHeaderView.ResizeMode.Fixed, width=100),
                Column("策略", resize=QHeaderView.ResizeMode.Fixed, width=100),
                Column("更新时间", resize=QHeaderView.ResizeMode.Fixed, width=150),
                Column("操作"),
            ],
            self,
            sortable=False,
        )
        self.orders.setColumnHidden(0, True)
        self.orders.set_empty_state("暂无当前委托", "提交订单后会显示在这里")

        # 当前持仓：与策略管理一致的复合行卡片列表，一次看全方向、
        # 浮动盈亏与风控相关价格，避免横向挤在十几个表格列里。
        self.positions_tab = QWidget(self)
        positions_layout = QVBoxLayout(self.positions_tab)
        positions_layout.setContentsMargins(0, 4, 0, 0)
        positions_layout.setSpacing(0)
        positions_scroll = QScrollArea(self.positions_tab)
        positions_scroll.setWidgetResizable(True)
        positions_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        positions_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # 卡片列表自身可滚动；给页签一个下限，避免面板被压扁。
        positions_scroll.setMinimumHeight(220)
        positions_content = QWidget(positions_scroll)
        positions_content.setObjectName("PositionListContent")
        self._position_list_layout = QVBoxLayout(positions_content)
        self._position_list_layout.setContentsMargins(0, 0, 0, 0)
        self._position_list_layout.setSpacing(0)
        self._position_rows = QVBoxLayout()
        self._position_rows.setContentsMargins(0, 0, 0, 0)
        self._position_rows.setSpacing(8)
        self._position_list_layout.addLayout(self._position_rows)
        self._position_list_layout.addStretch(1)
        self.positions_empty = EmptyStateWidget(
            "暂无持仓",
            "当前账户没有持仓",
            positions_content,
        )
        self.positions_empty.hide()
        self._position_list_layout.addWidget(self.positions_empty)
        self._position_list_layout.addStretch(1)
        positions_scroll.setWidget(positions_content)
        positions_layout.addWidget(positions_scroll, 1)
        self.position_cards: list[PositionRowCard] = []

        self.history = DataTable(
            [
                Column("订单ID", resize=QHeaderView.ResizeMode.Fixed, width=1),
                Column("下单时间", resize=QHeaderView.ResizeMode.Fixed, width=150),
                Column("交易对", resize=QHeaderView.ResizeMode.Fixed, width=110),
                Column("方向", resize=QHeaderView.ResizeMode.Fixed, width=70),
                Column("价格", resize=QHeaderView.ResizeMode.Fixed, width=100),
                Column("数量", resize=QHeaderView.ResizeMode.Fixed, width=100),
                Column("成交", resize=QHeaderView.ResizeMode.Fixed, width=100),
                Column("手续费", resize=QHeaderView.ResizeMode.Fixed, width=100),
                Column("状态", resize=QHeaderView.ResizeMode.Fixed, width=100),
                # 末列不设固定宽度：拉伸填满剩余空间。
                Column("更新时间"),
            ],
            self,
            # 后端已按时间倒序返回；开启排序会按隐藏的订单 ID 列重排。
            sortable=False,
        )
        self.history.setColumnHidden(0, True)
        self.history.set_empty_state("暂无历史订单", "历史订单会保留在这里")

        # 盈亏分析：KPI + 走势图 + 按交易对 / 按交易日，纵向独立区块 ------
        self.analysis = QWidget(self.tabs)
        analysis_layout = QVBoxLayout(self.analysis)
        analysis_layout.setContentsMargins(0, 8, 0, 0)
        analysis_layout.setSpacing(14)
        self.pnl_cards: dict[str, KpiCard] = {
            "realized": KpiCard("已实现盈亏", tokens, self.analysis, icon="chart"),
            "unrealized": KpiCard("未实现盈亏", tokens, self.analysis, icon="layers"),
            "fills": KpiCard("成交笔数", tokens, self.analysis, icon="spark"),
            "fees": KpiCard("手续费", tokens, self.analysis, icon="swap"),
            "win_rate": KpiCard("胜率", tokens, self.analysis, icon="shield"),
        }
        # 已实现盈亏卡内嵌区间累计走势迷你线：放在数值行右侧（高于数值行不撑高卡片），
        # 不改变卡片最小高度，保证与同行卡片逐行对齐。
        self.realized_sparkline = Sparkline(tokens, self.pnl_cards["realized"], height=22)
        # 宽度不足时允许收缩到 0，优先保证数值文本完整显示。
        self.realized_sparkline.setMinimumWidth(0)
        self.pnl_cards["realized"].add_value_trailing(self.realized_sparkline)
        # 未实现盈亏来自页面刷新时的实时持仓；没有持仓时隐藏这张卡。
        self.pnl_cards["unrealized"].setVisible(False)
        kpi_row = QHBoxLayout()
        kpi_row.setContentsMargins(0, 0, 0, 0)
        kpi_row.setSpacing(12)
        for card in self.pnl_cards.values():
            kpi_row.addWidget(card, 1)
        analysis_layout.addLayout(kpi_row)

        # 「盈亏与交易走势」：左累计盈亏趋势 + 右交易对占比环图。
        trend_card = Panel("累计盈亏趋势（30日）", "按日汇总的已实现盈亏累计曲线", self.analysis)
        self.trend_hint = QLabel("区间内暂无成交", trend_card)
        self.trend_hint.setObjectName("Muted")
        trend_card.add_header_action(self.trend_hint)
        self.trend_chart = PnlAreaChart(tokens, trend_card)
        trend_card.add_widget(self.trend_chart, 1)

        donut_card = Panel("交易对成交占比", "区间内各交易对成交笔数与盈亏", self.analysis)
        self.symbol_pnl_list = QVBoxLayout()
        self.symbol_pnl_list.setContentsMargins(0, 0, 0, 0)
        self.symbol_pnl_list.setSpacing(6)
        donut_row = QHBoxLayout()
        donut_row.setContentsMargins(0, 0, 0, 0)
        donut_row.setSpacing(14)
        self.donut_chart = SymbolDonutChart(tokens, donut_card, min_height=190)
        donut_row.addWidget(self.donut_chart, 0, Qt.AlignmentFlag.AlignVCenter)
        symbol_pnl_wrap = QWidget(donut_card)
        symbol_pnl_wrap.setLayout(self.symbol_pnl_list)
        donut_row.addWidget(symbol_pnl_wrap, 1)
        donut_card.body.addLayout(donut_row)
        donut_card.body.addStretch(1)

        charts_row = QHBoxLayout()
        charts_row.setContentsMargins(0, 0, 0, 0)
        charts_row.setSpacing(14)
        charts_row.addWidget(trend_card, 3)
        charts_row.addWidget(donut_card, 2)
        analysis_layout.addLayout(charts_row)

        # 「按交易对」独立区块：工具栏（搜索 + 导出）+ 1:2 对比条 + 明细表。
        symbol_block = Panel(
            "按交易对",
            "各交易对成交数据与盈亏明细",
            self.analysis,
        )
        self.symbol_search = QLineEdit(symbol_block)
        self.symbol_search.setPlaceholderText("搜索交易对")
        self.symbol_search.setClearButtonEnabled(True)
        self.symbol_search.setFixedWidth(170)
        self.symbol_search.textChanged.connect(
            lambda _: self._render_symbol_section(self._positions_unrealized_map())
        )
        symbol_block.add_header_action(self.symbol_search)
        self.export_button = QPushButton("导出数据", symbol_block)
        self.export_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_button.clicked.connect(self._export_symbol_data)
        symbol_block.add_header_action(self.export_button)

        compare_card = Panel(
            "交易对成交与胜率对比",
            "横向条形对比各交易对成交笔数与胜率",
            symbol_block,
        )
        self.symbol_compare_layout = QVBoxLayout()
        self.symbol_compare_layout.setContentsMargins(0, 0, 0, 0)
        self.symbol_compare_layout.setSpacing(8)
        compare_wrap = QWidget(compare_card)
        compare_wrap.setLayout(self.symbol_compare_layout)
        compare_card.body.addWidget(compare_wrap)
        compare_card.body.addStretch(1)

        # 明细同样用行卡片：固定列宽的表格在窄窗口下会被裁切，
        # 换成与策略管理一致的行卡片后各列按比例收缩，宽度自适应。
        symbol_detail = Panel("交易对盈亏明细", "按交易对汇总成交与盈亏", symbol_block)
        # 不再套内层滚动区：页面本身已有滚动，双层滚动会把第二张卡片压掉，
        # 看起来仍像「表格不全」。这里让卡片随内容撑高，由页面统一滚动。
        symbol_list_content = QWidget(symbol_detail)
        symbol_list_content.setObjectName("SymbolListContent")
        self._symbol_list_content = symbol_list_content
        self._symbol_list_layout = QVBoxLayout(symbol_list_content)
        self._symbol_list_layout.setContentsMargins(0, 0, 0, 0)
        self._symbol_list_layout.setSpacing(0)
        self._symbol_rows_layout = QVBoxLayout()
        self._symbol_rows_layout.setContentsMargins(0, 0, 0, 0)
        self._symbol_rows_layout.setSpacing(8)
        self._symbol_list_layout.addLayout(self._symbol_rows_layout)
        self.symbol_empty = EmptyStateWidget(
            "暂无成交",
            "区间内没有成交记录",
            symbol_list_content,
        )
        self.symbol_empty.hide()
        self._symbol_list_layout.addWidget(self.symbol_empty)
        symbol_detail.add_widget(symbol_list_content)
        symbol_detail.body.addStretch(1)
        self.symbol_cards: list[SymbolRowCard] = []
        self.symbol_rows: list[dict[str, Any]] = []

        symbol_split = QHBoxLayout()
        symbol_split.setContentsMargins(0, 0, 0, 0)
        symbol_split.setSpacing(14)
        symbol_split.addWidget(compare_card, 1)
        symbol_split.addWidget(symbol_detail, 2)
        symbol_block.body.addLayout(symbol_split, 1)
        analysis_layout.addWidget(symbol_block, 1)

        # 「按交易日」独立区块：区间预设 + 双向柱图 + 每日明细表。
        daily_block = Panel("按交易日", "按交易日期汇总与每日盈亏趋势", self.analysis)
        self.daily_range = SegmentedControl(
            ["近7天", "近30天", "近90天"], daily_block, current="近30天"
        )
        self.daily_range.changed.connect(self._on_daily_range_changed)
        daily_block.add_header_action(self.daily_range)

        distribution_card = Panel(
            "每日盈亏分布", "盈利向上、亏损向下，柱端标注当日数值", daily_block
        )
        self.daily_chart = BidirectionalBarChart(tokens, distribution_card)
        distribution_card.add_widget(self.daily_chart, 1)

        self.pnl_daily = DataTable(
            [
                Column("日期", align=Qt.AlignmentFlag.AlignLeft),
                Column("交易对", align=Qt.AlignmentFlag.AlignLeft),
                Column(
                    "成交笔数",
                    align=Qt.AlignmentFlag.AlignRight,
                    resize=QHeaderView.ResizeMode.Fixed,
                    width=90,
                ),
                Column(
                    "已实现盈亏 (USDT)",
                    align=Qt.AlignmentFlag.AlignRight,
                    resize=QHeaderView.ResizeMode.Fixed,
                    width=150,
                ),
                Column(
                    "手续费 (USDT)",
                    align=Qt.AlignmentFlag.AlignRight,
                    resize=QHeaderView.ResizeMode.Fixed,
                    width=130,
                ),
                Column(
                    "胜率",
                    align=Qt.AlignmentFlag.AlignRight,
                    resize=QHeaderView.ResizeMode.Fixed,
                    width=80,
                ),
                Column("交易状态"),
            ],
            self,
            sortable=False,
        )
        self.pnl_daily.set_empty_state("暂无成交", "区间内没有成交记录")

        daily_split = QHBoxLayout()
        daily_split.setContentsMargins(0, 0, 0, 0)
        daily_split.setSpacing(14)
        daily_split.addWidget(distribution_card, 1)
        daily_split.addWidget(self.pnl_daily, 2)
        daily_block.body.addLayout(daily_split, 1)
        analysis_layout.addWidget(daily_block, 1)
        analysis_layout.addStretch(1)

        self._tables = (
            self.orders,
            self.positions_tab,
            self.history,
            self.analysis,
        )
        for table in self._tables:
            self.tabs.addTab(table, "")
        self._update_tab_titles(0, 0)

        self.symbol_filter = ComboBox(self)
        self.symbol_filter.addItem("全部")
        self.symbol_filter.setFixedWidth(140)
        self.symbol_filter.currentTextChanged.connect(lambda _: self._render_tables())
        self.refresh_button = LoadingButton("", self, color=tokens.muted)
        self.refresh_button.setObjectName("IconButton")
        self.refresh_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh_button.setIcon(make_icon("refresh", tokens.muted, size=15))
        self.refresh_button.setIconSize(QSize(15, 15))
        self.refresh_button.setToolTip("刷新")
        self.refresh_button.clicked.connect(self._refresh_with_loading)
        self.register_refresh_button(self.refresh_button)

        corner = QWidget(self.tabs)
        corner_layout = QHBoxLayout(corner)
        corner_layout.setContentsMargins(0, 0, 0, 0)
        corner_layout.setSpacing(8)
        label = QLabel("交易对", corner)
        label.setObjectName("Muted")
        corner_layout.addWidget(label)
        corner_layout.addWidget(self.symbol_filter)
        corner_layout.addWidget(self.refresh_button)
        self.tabs.setCornerWidget(corner, Qt.Corner.TopRightCorner)
        self.tabs.currentChanged.connect(self._on_tab_changed)

        self.panel.add_widget(self.tabs, 1)
        self.overlay = LoadingOverlay(self.panel, text="正在处理…", color=tokens.accent)
        self.content.addWidget(self.panel, 1)
        context.theme.add_listener(self._apply_theme)

    def _on_tab_changed(self, index: int) -> None:
        """盈亏分析是账户维度汇总，不跟随交易对筛选。"""
        self.symbol_filter.setEnabled(self.tabs.widget(index) is not self.analysis)

    def _apply_theme(self, tokens: Any) -> None:
        """主题切换后刷新盈亏分析；页面隐藏时延后到重新显示再执行。"""
        self._run_theme_update(tokens, self._refresh_theme_widgets)

    def _refresh_theme_widgets(self, tokens: Any) -> None:
        """刷新盈亏分析 KPI 图标、图表颜色与行卡片。"""
        for card in self.pnl_cards.values():
            card.apply_theme(tokens)
        self.realized_sparkline.apply_theme(tokens)
        self.trend_chart.apply_theme(tokens)
        self.donut_chart.apply_theme(tokens)
        self.daily_chart.apply_theme(tokens)
        # 行卡片没有独立的 apply_theme：按新主题重建一次。
        self._render_symbol_section()
        self._render_symbol_pnl_list(
            self._pnl.get("symbols") if isinstance(self._pnl.get("symbols"), list) else [],
            self._pnl_scheme,
        )

    def fetch_data(self, client: SupervisorApiClient) -> Any:
        """后台读取当前账户的订单、持仓与盈亏汇总。"""
        account_args = self.account_args()
        return {
            "orders": client.orders(300, **account_args),
            "positions": client.positions(**account_args),
            "pnl": client.pnl_analysis(self._pnl_days, **account_args),
        }

    def apply_data(self, data: Any) -> None:
        """更新原始数据、交易对筛选与表格。"""
        if not isinstance(data, dict):
            return
        orders = data.get("orders") if isinstance(data.get("orders"), list) else []
        positions = data.get("positions") if isinstance(data.get("positions"), list) else []
        self._orders_raw = [item for item in orders if isinstance(item, dict)]
        self._positions_raw = [item for item in positions if isinstance(item, dict)]
        self._pnl = data.get("pnl") if isinstance(data.get("pnl"), dict) else {}
        # 「按交易对」明细行的原始数据，供搜索过滤与导出使用。
        symbols = self._pnl.get("symbols")
        self.symbol_rows = (
            [item for item in symbols if isinstance(item, dict)]
            if isinstance(symbols, list)
            else []
        )
        self._refresh_symbol_filter()
        self._render_tables()

    def _refresh_symbol_filter(self) -> None:
        """从数据中更新交易对筛选项。"""
        current = self.symbol_filter.currentText() or "全部"
        symbols = sorted(
            {
                str(item.get("symbol"))
                for item in (*self._orders_raw, *self._positions_raw)
                if item.get("symbol")
            }
        )
        self.symbol_filter.blockSignals(True)
        self.symbol_filter.clear()
        self.symbol_filter.addItem("全部")
        self.symbol_filter.addItems(symbols)
        if current in symbols or current == "全部":
            self.symbol_filter.setCurrentText(current)
        else:
            self.symbol_filter.setCurrentText("全部")
        self.symbol_filter.blockSignals(False)

    def _filtered(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """按当前交易对筛选。"""
        selected = self.symbol_filter.currentText() or "全部"
        if selected == "全部":
            return items
        return [item for item in items if item.get("symbol") == selected]

    def _on_depth_color_changed(self, scheme: str) -> None:
        """盘口配色切换：重解析盈亏语义色并重绘图表。"""
        if scheme not in {"cn", "intl"}:
            scheme = "cn"
        self._pnl_scheme = scheme
        if self._pnl:
            self._render_analysis()

    def _render_tables(self) -> None:
        """按 Tab 上下文渲染数据与行内操作。"""
        orders = self._filtered(self._orders_raw)
        # 统一按时间降序：后端已倒序，这里再防御一次筛选/合并后的顺序。
        orders = sorted(orders, key=lambda item: int(item.get("created_at_ms") or 0), reverse=True)
        open_orders = [item for item in orders if item.get("status") in _OPEN_STATUSES]
        positions = self._filtered(self._positions_raw)

        order_rows = [
            [
                item.get("local_order_id"),
                time_text(item.get("created_at_ms")),
                item.get("symbol"),
                order_action_label(item.get("side"), item.get("reduce_only")),
                code_label(ORDER_TYPE, item.get("order_type")),
                _order_price(item),
                decimal_text(item.get("volume")),
                code_label(ORDER_STATUS, item.get("status")),
                item.get("strategy_id") or "",
                time_text(item.get("updated_at_ms")),
                "",
            ]
            for item in open_orders
        ]
        self.orders.set_rows(order_rows)
        for index, item in enumerate(open_orders):
            local_id = str(item.get("local_order_id") or "")
            cell = InlineActionsCell(
                [InlineAction("撤单", f"cancel|{local_id}")],
                self.orders,
            )
            cell.action_triggered.connect(self._on_order_action)
            self.orders.set_cell_widget(index, 10, cell)

        self._render_positions(positions)

        self.history.set_rows(
            [
                [
                    item.get("local_order_id"),
                    time_text(item.get("created_at_ms")),
                    item.get("symbol"),
                    order_action_label(item.get("side"), item.get("reduce_only")),
                    _order_price(item),
                    decimal_text(item.get("volume")),
                    decimal_text(item.get("filled_volume")),
                    decimal_text(item.get("fee")),
                    code_label(ORDER_STATUS, item.get("status")),
                    time_text(item.get("updated_at_ms")),
                ]
                for item in orders
            ]
        )
        self._render_analysis()
        self._update_tab_titles(len(open_orders), len(positions))

    def _render_positions(self, positions: list[dict[str, Any]]) -> None:
        """按当前筛选重建持仓卡片列表。

        Args:
            positions: 已按交易对筛选过的持仓数据。
        """
        self._clear_position_cards()
        for item in positions:
            card = PositionRowCard(item, self.positions_tab)
            card.action_triggered.connect(self._on_position_action)
            self._position_rows.addWidget(card)
            self.position_cards.append(card)
        self.positions_empty.setVisible(not positions)

    def _clear_position_cards(self) -> None:
        """移除全部持仓卡片，避免重建时控件泄漏。"""
        while self._position_rows.count():
            entry = self._position_rows.takeAt(0)
            widget = entry.widget() if entry is not None else None
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self.position_cards.clear()

    def _clear_symbol_cards(self) -> None:
        """移除全部交易对行卡片，避免重建时控件泄漏。"""
        while self._symbol_rows_layout.count():
            entry = self._symbol_rows_layout.takeAt(0)
            widget = entry.widget() if entry is not None else None
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self.symbol_cards.clear()

    def _render_analysis(self) -> None:
        """渲染盈亏分析 KPI、走势图表与「按交易对 / 按交易日」区块。

        Note:
            成交维度来自接口（与持仓无关）；未实现盈亏由页面刷新时的实时持仓
            合并展示，没有持仓时隐藏浮盈卡片并留空对应列。
        """
        pnl = self._pnl if isinstance(self._pnl, dict) else {}
        summary = pnl.get("summary") if isinstance(pnl.get("summary"), dict) else {}
        realized = summary.get("realized_pnl")
        fees = summary.get("fees")
        wins = int(summary.get("win_count") or 0)
        losses = int(summary.get("loss_count") or 0)
        win_rate = float(summary.get("win_rate") or 0.0)
        fill_count = int(summary.get("fill_count") or 0)
        days = int(pnl.get("days") or _PNL_DAYS)
        scheme = self._pnl_scheme

        # 实时持仓：与页面刷新同步，用于补充未实现盈亏展示。
        position_unrealized = Decimal("0")
        position_count = 0
        by_symbol: dict[str, Decimal] = {}
        for item in self._positions_raw:
            try:
                value = Decimal(str(item.get("unrealized_pnl") or 0))
            except (InvalidOperation, ValueError):
                value = Decimal("0")
            position_unrealized += value
            position_count += 1
            symbol = str(item.get("symbol") or "")
            by_symbol[symbol] = by_symbol.get(symbol, Decimal("0")) + value

        self.pnl_cards["realized"].set_value(
            signed_text(realized),
            f"{days} 日已平仓",
            is_positive(realized),
            unit="USDT",
        )
        realized_color = pnl_color(
            self.context.theme.tokens, is_positive(realized) is not False, scheme=scheme
        )
        self.realized_sparkline.set_series(
            self._cumulative_series()[1],
            realized_color,
        )
        self.pnl_cards["fills"].set_value(str(fill_count), f"{days} 日成交", unit="笔")
        self.pnl_cards["fees"].set_value(decimal_text(fees), "区间手续费", unit="USDT")
        self.pnl_cards["win_rate"].set_value(
            f"{win_rate * 100:.0f}%",
            f"胜 {wins} 负 {losses}",
        )
        unrealized_card = self.pnl_cards["unrealized"]
        unrealized_card.setVisible(position_count > 0)
        if position_count:
            unrealized_card.set_value(
                signed_text(position_unrealized),
                f"当前 {position_count} 个持仓",
                is_positive(position_unrealized),
                unit="USDT",
            )

        self._render_trend_section(pnl, scheme)
        self._render_symbol_section(by_symbol, scheme)
        self._render_daily_section()

    def _symbol_detail_rows(self) -> list[dict[str, Any]]:
        """合并 API 交易对行与仅持仓币种，作为明细表数据源。

        Note:
            只有持仓、区间内无成交的币种也补一行，保证浮盈列不缺行。
        """
        rows = list(self.symbol_rows)
        seen = {str(item.get("symbol") or "") for item in rows}
        for symbol, value in self._positions_unrealized_map().items():
            if symbol and symbol not in seen:
                rows.append({"symbol": symbol, "unrealized_only": True, "unrealized_pnl": value})
        return rows

    def _cumulative_series(self) -> tuple[list[str], list[float]]:
        """按日升序返回 ``[(日期标签, 累计盈亏)]`` 序列。

        Note:
            接口的 ``daily`` 按日期倒序返回，这里反转为升序后累加。
        """
        pnl = self._pnl if isinstance(self._pnl, dict) else {}
        daily = pnl.get("daily") if isinstance(pnl.get("daily"), list) else []
        labels: list[str] = []
        values: list[float] = []
        total = 0.0
        for item in reversed([row for row in daily if isinstance(row, dict)]):
            try:
                total += float(item.get("realized_pnl") or 0)
            except (TypeError, ValueError):
                continue
            labels.append(str(item.get("date") or ""))
            values.append(total)
        return labels, values

    def _render_trend_section(self, pnl: dict[str, Any], scheme: str) -> None:
        """渲染累计盈亏趋势图与交易对占比环图。"""
        tokens = self.context.theme.tokens
        labels, values = self._cumulative_series()
        self.trend_chart.set_series(labels, values)
        self.trend_chart.set_color_scheme(scheme)
        self.trend_chart.apply_theme(tokens)
        current = values[-1] if values else 0.0
        self.trend_hint.setText(f"当前累计盈亏: {current:+.4f} USDT")
        self.trend_hint.setStyleSheet(f"color: {tokens.muted}; font-size: 12px;")

        symbols = pnl.get("symbols") if isinstance(pnl.get("symbols"), list) else []
        items = [
            (str(item.get("symbol") or ""), int(item.get("fill_count") or 0))
            for item in symbols
            if isinstance(item, dict)
        ]
        self.donut_chart.set_items(items)
        self.donut_chart.apply_theme(tokens)
        self._render_symbol_pnl_list(symbols, scheme)

    def _render_symbol_pnl_list(self, symbols: list[Any], scheme: str) -> None:
        """重建环图右侧的每交易对盈亏条列表。

        Note:
            文字与比例条并排摆放，不再把盈亏文案压在满格色条上，
            深色主题下也不会出现红底红字看不清的问题。
        """
        tokens = self.context.theme.tokens
        while self.symbol_pnl_list.count():
            entry = self.symbol_pnl_list.takeAt(0)
            widget = entry.widget() if entry is not None else None
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        rows = [item for item in symbols if isinstance(item, dict)]
        max_abs = max((abs(float(item.get("realized_pnl") or 0)) for item in rows), default=0.0)
        if not rows:
            hint = QLabel("区间内暂无成交", self.analysis)
            hint.setStyleSheet(f"color: {tokens.muted}; font-size: 12px;")
            self.symbol_pnl_list.addWidget(hint)
            self.symbol_pnl_list.addStretch(1)
            return
        for item in rows:
            symbol = str(item.get("symbol") or "")
            try:
                value = float(item.get("realized_pnl") or 0)
            except (TypeError, ValueError):
                value = 0.0
            color = pnl_color(tokens, value >= 0, scheme=scheme)
            ratio = abs(value) / max_abs if max_abs > 0 else 0.0
            row = QWidget(self.analysis)
            row.setMinimumHeight(22)
            layout = QHBoxLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(8)
            label = QLabel(symbol, row)
            label.setStyleSheet(f"color: {tokens.text}; font-size: 12px;")
            bar = MiniBar(tokens, row, height=6)
            bar.setFixedWidth(64)
            bar.set_ratio(ratio, color)
            value_label = QLabel(f"{value:+.4f} USDT", row)
            value_label.setStyleSheet(f"color: {color}; font-size: 12px;")
            layout.addWidget(label)
            layout.addStretch(1)
            layout.addWidget(bar, 0, Qt.AlignmentFlag.AlignVCenter)
            layout.addWidget(value_label)
            self.symbol_pnl_list.addWidget(row)
        self.symbol_pnl_list.addStretch(1)

    def _render_symbol_section(
        self,
        by_symbol: dict[str, Decimal] | None = None,
        scheme: str | None = None,
    ) -> None:
        """渲染「按交易对」区块：对比条 + 明细行卡片。"""
        if by_symbol is None:
            by_symbol = self._positions_unrealized_map()
        if scheme is None:
            scheme = self._pnl_scheme
        tokens = self.context.theme.tokens
        keyword = self.symbol_search.text().strip().lower()
        symbols = [
            item
            for item in self._symbol_detail_rows()
            if not keyword or keyword in str(item.get("symbol") or "").lower()
        ]
        # 左侧「交易对成交与胜率对比」：双色横条（成交笔数 + 胜率）。
        while self.symbol_compare_layout.count():
            entry = self.symbol_compare_layout.takeAt(0)
            widget = entry.widget() if entry is not None else None
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        visible = symbols[:6]
        if not visible:
            hint = QLabel("区间内暂无成交", self.analysis)
            hint.setStyleSheet(f"color: {tokens.muted}; font-size: 12px;")
            self.symbol_compare_layout.addWidget(hint)
        else:
            max_fills = max(int(item.get("fill_count") or 0) for item in visible) or 1
            for item in visible:
                symbol = str(item.get("symbol") or "")
                fills = int(item.get("fill_count") or 0)
                rate = float(item.get("win_rate") or 0.0)
                row = QWidget(self.analysis)
                grid = QVBoxLayout(row)
                grid.setContentsMargins(0, 0, 0, 0)
                grid.setSpacing(3)
                head = QHBoxLayout()
                head.setContentsMargins(0, 0, 0, 0)
                name = QLabel(symbol, row)
                name.setStyleSheet(f"color: {tokens.text}; font-size: 12px;")
                count_label = QLabel(
                    f"{fills} 笔 · 胜率 {rate * 100:.0f}%",
                    row,
                )
                count_label.setStyleSheet(f"color: {tokens.muted}; font-size: 11px;")
                head.addWidget(name)
                head.addStretch(1)
                head.addWidget(count_label)
                grid.addLayout(head)
                fills_bar = MiniBar(tokens, row, height=6)
                fills_bar.set_ratio(fills / max_fills, tokens.accent)
                grid.addWidget(fills_bar)
                rate_bar = MiniBar(tokens, row, height=6)
                rate_bar.set_ratio(rate, pnl_color(tokens, True, scheme=scheme))
                grid.addWidget(rate_bar)
                self.symbol_compare_layout.addWidget(row)
        self.symbol_compare_layout.addStretch(1)

        # 右侧明细：行卡片列表，窄窗口下按比例收缩而不是被裁切。
        total_abs = sum(
            abs(float(item.get("realized_pnl") or 0))
            for item in symbols
            if not item.get("unrealized_only")
        )
        self._clear_symbol_cards()
        for item in symbols:
            symbol = str(item.get("symbol") or "")
            pnl_value = float(item.get("realized_pnl") or 0)
            share = abs(pnl_value) / total_abs if total_abs > 0 else 0.0
            card = SymbolRowCard(
                item,
                share=share,
                unrealized=(signed_text(by_symbol[symbol]) if symbol in by_symbol else "--"),
                parent=self._symbol_list_content,
            )
            self._symbol_rows_layout.addWidget(card)
            self.symbol_cards.append(card)
        self.symbol_empty.setVisible(not symbols)

    def _render_daily_section(self) -> None:
        """渲染「按交易日」区块：双向柱图 + 每日明细表。"""
        tokens = self.context.theme.tokens
        pnl = self._pnl if isinstance(self._pnl, dict) else {}
        daily = [item for item in pnl.get("daily", []) if isinstance(item, dict)]
        daily = sorted(daily, key=lambda item: str(item.get("date") or ""), reverse=False)
        self.daily_chart.set_series(
            [str(item.get("date") or "") for item in daily],
            [float(item.get("realized_pnl") or 0) for item in daily],
        )
        self.daily_chart.set_color_scheme(self._pnl_scheme)
        self.daily_chart.apply_theme(tokens)
        rows = []
        for item in daily:
            wins = int(item.get("win_count") or 0)
            losses = int(item.get("loss_count") or 0)
            rate = float(item.get("win_rate") or 0.0)
            symbols = item.get("symbols") if isinstance(item.get("symbols"), list) else []
            names = "、".join(
                str(entry.get("symbol") or "") for entry in symbols if isinstance(entry, dict)
            )
            rows.append(
                [
                    str(item.get("date") or ""),
                    names or "--",
                    int(item.get("fill_count") or 0),
                    signed_text(item.get("realized_pnl")),
                    decimal_text(item.get("fees")),
                    f"{rate * 100:.0f}%",
                    f"{rate * 100:.0f}% (胜{wins} 负{losses})",
                ]
            )
        self.pnl_daily.set_rows(rows)

    def _on_daily_range_changed(self, label: str) -> None:
        """区间预设切换：按新天数重新拉取盈亏分析。"""
        days = _RANGE_DAYS.get(label, _PNL_DAYS)
        if days == self._pnl_days:
            return
        self._pnl_days = days
        self._begin_busy("正在加载盈亏分析…")
        account_args = self.account_args()

        def done(result: Any) -> None:
            self._end_busy()
            if isinstance(result, dict):
                self._pnl = result
                self._render_analysis()
            else:
                show_toast(self, "盈亏分析加载失败", self.context.theme.tokens, level="error")

        def failed(message: str) -> None:
            self._end_busy()
            error(self, "盈亏分析加载失败", message or "请求失败")

        self.context.fetch_async(
            lambda client: client.pnl_analysis(days, **account_args),
            done,
            failed,
        )

    def _export_symbol_data(self) -> None:
        """把当前「按交易对」明细导出为 CSV 文件。"""
        rows = self._symbol_detail_rows()
        if not rows:
            show_toast(self, "没有可导出的数据", self.context.theme.tokens, level="warning")
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "导出交易对盈亏明细",
            "pnl_by_symbol.csv",
            "CSV (*.csv)",
        )
        if not path:
            return
        header = [
            "交易对",
            "成交笔数",
            "已实现盈亏",
            "未实现盈亏",
            "手续费",
            "胜率",
            "盈亏占比",
        ]
        total_abs = sum(
            abs(float(item.get("realized_pnl") or 0))
            for item in rows
            if not item.get("unrealized_only")
        )
        lines = [",".join(header)]
        unrealized_map = self._positions_unrealized_map()
        for item in rows:
            only_position = is_position_only(item)
            symbol = str(item.get("symbol") or "")
            pnl_value = float(item.get("realized_pnl") or 0)
            share = abs(pnl_value) / total_abs if total_abs > 0 else 0.0
            lines.append(
                ",".join(
                    [
                        symbol,
                        str(fill_count(item)),
                        "0.00" if only_position else str(item.get("realized_pnl") or ""),
                        signed_text(unrealized_map[symbol]) if symbol in unrealized_map else "",
                        "--" if only_position else str(item.get("fees") or ""),
                        win_rate_text(item),
                        share_text(item, share),
                    ]
                )
            )
        try:
            Path(path).write_text("\n".join(lines), encoding="utf-8-sig")
        except OSError as exc:
            error(self, "导出失败", str(exc))
            return
        show_toast(self, "导出成功", self.context.theme.tokens, level="success")

    def _positions_unrealized_map(self) -> dict[str, Decimal]:
        """按交易对汇总当前持仓浮盈。"""
        result: dict[str, Decimal] = {}
        for item in self._positions_raw:
            symbol = str(item.get("symbol") or "")
            try:
                value = Decimal(str(item.get("unrealized_pnl") or 0))
            except (InvalidOperation, ValueError):
                value = Decimal("0")
            result[symbol] = result.get(symbol, Decimal("0")) + value
        return result

    def _update_tab_titles(self, order_count: int, position_count: int) -> None:
        """更新 Tab 标题计数。"""
        self.tabs.setTabText(0, f"当前委托 ({order_count})")
        self.tabs.setTabText(1, f"当前持仓 ({position_count})")
        self.tabs.setTabText(2, "历史订单")
        self.tabs.setTabText(3, "盈亏分析")

    def _on_order_action(self, key: str) -> None:
        """处理当前委托行内撤单。"""
        action, _, local_id = key.partition("|")
        if action == "cancel" and local_id:
            self._cancel_order(local_id)

    def _on_position_action(self, key: str) -> None:
        """处理当前持仓行内平仓。"""
        parts = key.split("|")
        if len(parts) == 4 and parts[0] == "close":
            self._close_position(parts[1], parts[2], parts[3])

    def _begin_busy(self, text: str) -> None:
        """显示耗时操作遮罩，支持并发计数。"""
        self._busy_count += 1
        self.overlay.show_overlay(text)

    def _end_busy(self) -> None:
        """结束一次耗时操作，计数归零后隐藏遮罩。"""
        self._busy_count = max(0, self._busy_count - 1)
        if self._busy_count == 0:
            self.overlay.hide_overlay()

    def _cancel_order(self, local_order_id: str) -> None:
        """撤销指定订单。"""
        if not confirm(self, "确认撤单", "确定要撤销该订单吗？", danger=True):
            return
        account_args = self.account_args()
        self._begin_busy("正在提交撤单请求…")

        def done(result: Any) -> None:
            self._end_busy()
            if not isinstance(result, dict):
                error(self, "撤单失败", "后台未返回有效订单状态")
                return
            show_toast(self, "撤单请求已提交", self.context.theme.tokens, level="success")
            self.refresh(force=True)

        def failed(message: str) -> None:
            self._end_busy()
            error(self, "撤单失败", message or "请求失败")

        self.context.fetch_async(
            lambda client: client.cancel_order(local_order_id, **account_args),
            done,
            failed,
        )

    def _close_position(self, symbol: str, side: str, volume: str) -> None:
        """平掉指定持仓。"""
        side_label = "做多" if side == "long" else "做空" if side == "short" else side
        if not confirm(
            self,
            "确认平仓",
            f"确定平掉 {symbol} {side_label} {volume} 张吗？该操作不可撤销。",
            danger=True,
        ):
            return
        account_args = self.account_args()
        payload = {"symbol": symbol, "position_side": side, "volume": volume}
        self._begin_busy("正在提交平仓请求…")

        def done(result: Any) -> None:
            self._end_busy()
            if not isinstance(result, dict):
                error(self, "平仓失败", "后台未返回有效持仓状态")
                return
            show_toast(self, "平仓请求已提交", self.context.theme.tokens, level="success")
            self.refresh(force=True)

        def failed(message: str) -> None:
            self._end_busy()
            error(self, "平仓失败", message or "请求失败")

        self.context.fetch_async(
            lambda client: client.close_position(payload, **account_args),
            done,
            failed,
        )

    def cancel_selected(self) -> None:
        """兼容旧接口：撤销当前选中委托。"""
        values = self.orders.selected_row_values()
        if values:
            self._cancel_order(values[0])


__all__ = ["TradingPage"]
