"""交易管理页面。"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from astra_trade.desktop.services.api_client import SupervisorApiClient
from astra_trade.desktop.theme.icons import make_icon
from astra_trade.desktop.viewmodels.context import DesktopContext
from astra_trade.desktop.viewmodels.event_format import event_summary
from astra_trade.desktop.viewmodels.formatting import (
    decimal_text,
    is_positive,
    price_text,
    signed_text,
    time_text,
)
from astra_trade.desktop.viewmodels.labels import (
    EVENT_TYPE,
    ORDER_STATUS,
    ORDER_TYPE,
    code_label,
    order_action_label,
)
from astra_trade.desktop.views.base import BasePage
from astra_trade.desktop.widgets.combo import ComboBox
from astra_trade.desktop.widgets.confirm_dialog import confirm, error
from astra_trade.desktop.widgets.data_table import Column, DataTable
from astra_trade.desktop.widgets.empty_state import EmptyStateWidget
from astra_trade.desktop.widgets.event_params import event_params_button
from astra_trade.desktop.widgets.inline_actions import InlineAction, InlineActionsCell
from astra_trade.desktop.widgets.kpi_card import KpiCard
from astra_trade.desktop.widgets.loading import LoadingButton
from astra_trade.desktop.widgets.panel import Panel
from astra_trade.desktop.widgets.position_row_card import PositionRowCard
from astra_trade.desktop.widgets.toast import show_toast

_OPEN_STATUSES = {
    "pending_new",
    "new",
    "partially_filled",
    "cancel_pending",
    "unknown",
}
# 盈亏分析默认统计区间（天）。
_PNL_DAYS = 30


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


def _titled(title: str, widget: QWidget, parent: QWidget | None = None) -> QWidget:
    """小标题 + 表格的纵向容器。"""
    box = QWidget(parent)
    layout = QVBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    label = QLabel(title, box)
    label.setObjectName("SectionTitle")
    layout.addWidget(label)
    layout.addWidget(widget, 1)
    return box


class TradingPage(BasePage):
    """当前委托、持仓、历史订单与交易事件。"""

    requires_account = True

    def __init__(self, context: DesktopContext, parent: QWidget | None = None) -> None:
        """创建页面。"""
        super().__init__(
            "交易管理",
            "当前委托、持仓与历史记录；仅支持撤单和平仓。",
            context,
            parent,
        )
        tokens = context.theme.tokens
        self._orders_raw: list[dict[str, Any]] = []
        self._positions_raw: list[dict[str, Any]] = []
        self._events_raw: list[dict[str, Any]] = []
        self._positions_view: list[dict[str, Any]] = []
        self._pnl: dict[str, Any] = {}

        self.panel = Panel("订单与持仓", "撤单与平仓需二次确认", self)
        self.tabs = QTabWidget(self)
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setDrawBase(False)
        self.tabs.tabBar().setExpanding(False)

        self.orders = DataTable(
            [
                Column("订单ID", resize=QHeaderView.ResizeMode.Fixed, width=1),
                Column("时间", resize=QHeaderView.ResizeMode.Fixed, width=150),
                Column("交易对", resize=QHeaderView.ResizeMode.Fixed, width=110),
                Column("方向", resize=QHeaderView.ResizeMode.Fixed, width=70),
                Column("类型", resize=QHeaderView.ResizeMode.Fixed, width=90),
                Column("价格", resize=QHeaderView.ResizeMode.Fixed, width=100),
                Column("数量", resize=QHeaderView.ResizeMode.Fixed, width=100),
                Column("状态", resize=QHeaderView.ResizeMode.Fixed, width=100),
                Column("策略"),
                Column("操作", resize=QHeaderView.ResizeMode.Fixed, width=80),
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
                Column("时间", resize=QHeaderView.ResizeMode.Fixed, width=150),
                Column("交易对", resize=QHeaderView.ResizeMode.Fixed, width=110),
                Column("方向", resize=QHeaderView.ResizeMode.Fixed, width=70),
                Column("价格", resize=QHeaderView.ResizeMode.Fixed, width=100),
                Column("数量", resize=QHeaderView.ResizeMode.Fixed, width=100),
                Column("成交", resize=QHeaderView.ResizeMode.Fixed, width=100),
                Column("状态"),
            ],
            self,
            # 后端已按时间倒序返回；开启排序会按隐藏的订单 ID 列重排。
            sortable=False,
        )
        self.history.setColumnHidden(0, True)
        self.history.set_empty_state("暂无历史订单", "历史订单会保留在这里")

        # 盈亏分析：区间 KPI + 按交易对 / 按日汇总 ----------------------
        self.analysis = QWidget(self.tabs)
        analysis_layout = QVBoxLayout(self.analysis)
        analysis_layout.setContentsMargins(0, 8, 0, 0)
        analysis_layout.setSpacing(12)
        self.pnl_cards: dict[str, KpiCard] = {
            "realized": KpiCard("已实现盈亏", tokens, self.analysis, icon="chart"),
            "unrealized": KpiCard("未实现盈亏", tokens, self.analysis, icon="layers"),
            "fills": KpiCard("成交笔数", tokens, self.analysis, icon="spark"),
            "fees": KpiCard("手续费", tokens, self.analysis, icon="swap"),
            "win_rate": KpiCard("胜率", tokens, self.analysis, icon="shield"),
        }
        # 未实现盈亏来自页面刷新时的实时持仓；没有持仓时隐藏这张卡。
        self.pnl_cards["unrealized"].setVisible(False)
        kpi_row = QHBoxLayout()
        kpi_row.setContentsMargins(0, 0, 0, 0)
        kpi_row.setSpacing(12)
        for card in self.pnl_cards.values():
            kpi_row.addWidget(card)
        analysis_layout.addLayout(kpi_row)

        self.pnl_symbols = DataTable(
            [
                Column("交易对"),
                Column("成交笔数", resize=QHeaderView.ResizeMode.Fixed, width=100),
                Column("已实现盈亏", resize=QHeaderView.ResizeMode.Fixed, width=140),
                Column("未实现盈亏", resize=QHeaderView.ResizeMode.Fixed, width=140),
                Column("手续费", resize=QHeaderView.ResizeMode.Fixed, width=120),
                Column("胜率", resize=QHeaderView.ResizeMode.Fixed, width=90),
            ],
            self.analysis,
            sortable=False,
        )
        self.pnl_symbols.set_empty_state("暂无成交", "区间内没有成交记录")
        self.pnl_daily = DataTable(
            [
                Column("日期"),
                Column("成交笔数", resize=QHeaderView.ResizeMode.Fixed, width=100),
                Column("已实现盈亏", resize=QHeaderView.ResizeMode.Fixed, width=140),
                Column("手续费", resize=QHeaderView.ResizeMode.Fixed, width=120),
            ],
            self.analysis,
            sortable=False,
        )
        self.pnl_daily.set_empty_state("暂无成交", "区间内没有成交记录")
        tables_row = QHBoxLayout()
        tables_row.setContentsMargins(0, 0, 0, 0)
        tables_row.setSpacing(14)
        tables_row.addWidget(_titled("按交易对", self.pnl_symbols, self.analysis), 3)
        tables_row.addWidget(_titled("按交易日", self.pnl_daily, self.analysis), 2)
        analysis_layout.addLayout(tables_row, 1)

        self.events = DataTable(
            [
                Column("时间", resize=QHeaderView.ResizeMode.Fixed, width=150),
                Column("类型", resize=QHeaderView.ResizeMode.Fixed, width=120),
                Column("详情"),
                Column("参数", resize=QHeaderView.ResizeMode.Fixed, width=64),
            ],
            self,
            # 事件按后端时间序返回；开启排序会让行内参数按钮与行错位。
            sortable=False,
        )
        self.events.set_empty_state("暂无交易事件", "成交、撤单与风控事件会显示在这里")

        self._tables = (
            self.orders,
            self.positions_tab,
            self.history,
            self.analysis,
            self.events,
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
        self.content.addWidget(self.panel, 1)
        context.theme.add_listener(self._apply_theme)

    def _on_tab_changed(self, index: int) -> None:
        """盈亏分析是账户维度汇总，不跟随交易对筛选。"""
        self.symbol_filter.setEnabled(self.tabs.widget(index) is not self.analysis)

    def _apply_theme(self, tokens: Any) -> None:
        """主题切换后刷新盈亏分析 KPI 图标颜色。"""
        for card in self.pnl_cards.values():
            card.apply_theme(tokens)

    def fetch_data(self, client: SupervisorApiClient) -> Any:
        """后台读取当前账户的订单、持仓、事件与盈亏汇总。"""
        account_args = self.account_args()
        return {
            "orders": client.orders(300, **account_args),
            "positions": client.positions(**account_args),
            "events": client.trade_events(200, **account_args),
            "pnl": client.pnl_analysis(_PNL_DAYS, **account_args),
        }

    def apply_data(self, data: Any) -> None:
        """更新原始数据、交易对筛选与表格。"""
        if not isinstance(data, dict):
            return
        orders = data.get("orders") if isinstance(data.get("orders"), list) else []
        positions = data.get("positions") if isinstance(data.get("positions"), list) else []
        events = data.get("events") if isinstance(data.get("events"), list) else []
        self._orders_raw = [item for item in orders if isinstance(item, dict)]
        self._positions_raw = [item for item in positions if isinstance(item, dict)]
        self._events_raw = [item for item in events if isinstance(item, dict)]
        self._pnl = data.get("pnl") if isinstance(data.get("pnl"), dict) else {}
        self._refresh_symbol_filter()
        self._render_tables()

    def _refresh_symbol_filter(self) -> None:
        """从数据中更新交易对筛选项。"""
        current = self.symbol_filter.currentText() or "全部"
        symbols = sorted(
            {
                str(item.get("symbol"))
                for item in (*self._orders_raw, *self._positions_raw, *self._events_raw)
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

    def _render_tables(self) -> None:
        """按 Tab 上下文渲染数据与行内操作。"""
        orders = self._filtered(self._orders_raw)
        # 统一按时间降序：后端已倒序，这里再防御一次筛选/合并后的顺序。
        orders = sorted(orders, key=lambda item: int(item.get("created_at_ms") or 0), reverse=True)
        open_orders = [item for item in orders if item.get("status") in _OPEN_STATUSES]
        positions = self._filtered(self._positions_raw)
        events = self._filtered(self._events_raw)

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
            self.orders.set_cell_widget(index, 9, cell)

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
                    code_label(ORDER_STATUS, item.get("status")),
                ]
                for item in orders
            ]
        )
        event_rows = [
            [
                time_text(item.get("created_at_ms")),
                code_label(EVENT_TYPE, item.get("event_type")),
                event_summary(item),
                "",
            ]
            for item in events
        ]
        self.events.set_rows(event_rows)
        for index, item in enumerate(events):
            self.events.set_cell_widget(index, 3, event_params_button(self.events, self, item))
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

    def _render_analysis(self) -> None:
        """渲染盈亏分析 KPI 与「按交易对 / 按日」汇总表。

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

        symbols = pnl.get("symbols") if isinstance(pnl.get("symbols"), list) else []
        rows: list[list[Any]] = []
        seen: set[str] = set()
        for item in symbols:
            if not isinstance(item, dict):
                continue
            symbol = str(item.get("symbol") or "")
            seen.add(symbol)
            rows.append(
                [
                    symbol,
                    item.get("fill_count"),
                    signed_text(item.get("realized_pnl")),
                    signed_text(by_symbol[symbol]) if symbol in by_symbol else "--",
                    decimal_text(item.get("fees")),
                    f"{float(item.get('win_rate') or 0.0) * 100:.0f}%",
                ]
            )
        # 有持仓但区间内没有成交的币种也补一行，保证浮盈实时可见。
        for symbol, value in by_symbol.items():
            if symbol in seen:
                continue
            rows.append([symbol, 0, "0.00", signed_text(value), "0.00", "--"])
        self.pnl_symbols.set_rows(rows)
        daily = pnl.get("daily") if isinstance(pnl.get("daily"), list) else []
        self.pnl_daily.set_rows(
            [
                [
                    item.get("date"),
                    item.get("fill_count"),
                    signed_text(item.get("realized_pnl")),
                    decimal_text(item.get("fees")),
                ]
                for item in daily
                if isinstance(item, dict)
            ]
        )

    def _update_tab_titles(self, order_count: int, position_count: int) -> None:
        """更新 Tab 标题计数。"""
        self.tabs.setTabText(0, f"当前委托 ({order_count})")
        self.tabs.setTabText(1, f"当前持仓 ({position_count})")
        self.tabs.setTabText(2, "历史订单")
        self.tabs.setTabText(3, "盈亏分析")
        self.tabs.setTabText(4, "交易事件")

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

    def _cancel_order(self, local_order_id: str) -> None:
        """撤销指定订单。"""
        if not confirm(self, "确认撤单", "确定要撤销该订单吗？", danger=True):
            return
        result = self.context.call("cancel_order", local_order_id, **self.account_args())
        if not isinstance(result, dict):
            error(self, "撤单失败", self.context.last_error_exc or self.context.last_error)
            return
        show_toast(self, "撤单请求已提交", self.context.theme.tokens, level="success")
        self.refresh()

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
        result = self.context.call(
            "close_position",
            {"symbol": symbol, "position_side": side, "volume": volume},
            **self.account_args(),
        )
        if not isinstance(result, dict):
            error(self, "平仓失败", self.context.last_error_exc or self.context.last_error)
            return
        show_toast(self, "平仓请求已提交", self.context.theme.tokens, level="success")
        self.refresh()

    def cancel_selected(self) -> None:
        """兼容旧接口：撤销当前选中委托。"""
        values = self.orders.selected_row_values()
        if values:
            self._cancel_order(values[0])


__all__ = ["TradingPage"]
