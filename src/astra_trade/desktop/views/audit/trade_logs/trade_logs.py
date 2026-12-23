"""交易与风控日志页面：统一收口账户级交易事件与风控拦截记录。"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QHBoxLayout, QHeaderView, QLabel, QStackedWidget, QWidget

from astra_trade.desktop.api.api_client import BackendApiClient
from astra_trade.desktop.components.common.combo import ComboBox
from astra_trade.desktop.components.common.data_table import Column, DataTable
from astra_trade.desktop.components.common.event_params import event_params_button
from astra_trade.desktop.components.common.loading import LoadingButton
from astra_trade.desktop.components.common.panel import Panel
from astra_trade.desktop.components.common.segmented_control import SegmentedControl
from astra_trade.desktop.components.common.status_badge import StatusBadge
from astra_trade.desktop.components.common.underline_tabs import UnderlineTabs
from astra_trade.desktop.stores.context import DesktopContext
from astra_trade.desktop.styles.icons import make_icon
from astra_trade.desktop.utils.event_format import event_summary
from astra_trade.desktop.utils.formatting import time_text
from astra_trade.desktop.utils.labels import (
    EVENT_TYPE,
    RECORD_STATUS,
    RECORD_TYPE,
    code_label,
)
from astra_trade.desktop.views.base import BasePage

_STOP_TYPES = {"stop_trigger", "early_stop"}


class TradeLogsPage(BasePage):
    """账户级审计日志：交易事件与风控事件。"""

    requires_account = True

    def __init__(self, context: DesktopContext, parent: QWidget | None = None) -> None:
        """创建交易与风控日志页面。"""
        super().__init__(
            "交易与风控日志",
            "集中查看成交、撤单、拒单与止损触发等账户级审计记录。",
            context,
            parent,
        )
        tokens = context.theme.tokens
        self._events_raw: list[dict[str, Any]] = []
        self._records_raw: list[dict[str, Any]] = []

        refresh = LoadingButton("刷新", self, color=tokens.muted)
        refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        refresh.setIcon(make_icon("refresh", tokens.muted, size=15))
        refresh.setIconSize(QSize(15, 15))
        refresh.clicked.connect(self._refresh_with_loading)
        self.register_refresh_button(refresh)
        from astra_trade.desktop.components.chat import make_ask_ai_button

        self.add_header_action(make_ask_ai_button(self, "/复盘 分析近期交易与风控拦截记录"))
        self.add_header_action(refresh)

        self.tabs = UnderlineTabs(["交易事件", "风控事件"], self)
        self.tabs.changed.connect(self._switch_tab)
        self.content.addWidget(self.tabs)

        self.stack = QStackedWidget(self)
        self.content.addWidget(self.stack, 1)

        # 页签 1：交易事件 --------------------------------------------------
        self.trade_panel = Panel("交易事件", "成交、撤单与策略执行事件", self)
        self.symbol_filter = ComboBox(self.trade_panel)
        self.symbol_filter.setFixedWidth(136)
        self.symbol_filter.addItem("全部交易对", "")
        self.symbol_filter.currentIndexChanged.connect(lambda _: self._render_trade_events())
        filter_bar = QWidget(self.trade_panel)
        filter_row = QHBoxLayout(filter_bar)
        filter_row.setContentsMargins(0, 0, 0, 0)
        filter_row.setSpacing(6)
        symbol_label = QLabel("交易对", filter_bar)
        symbol_label.setObjectName("Muted")
        filter_row.addWidget(symbol_label)
        filter_row.addWidget(self.symbol_filter)
        self.trade_panel.add_header_action(filter_bar)

        self.trade_events = DataTable(
            [
                Column("时间", resize=QHeaderView.ResizeMode.Fixed, width=155),
                Column("类型", resize=QHeaderView.ResizeMode.Fixed, width=120),
                Column("交易对", resize=QHeaderView.ResizeMode.Fixed, width=110),
                Column("详情"),
                Column("参数", resize=QHeaderView.ResizeMode.Fixed, width=68),
            ],
            self.trade_panel,
            sortable=False,
            compact=True,
        )
        self.trade_events.set_empty_state("暂无交易事件", "成交、撤单与执行事件会记录在这里")
        self.trade_panel.add_widget(self.trade_events, 1)
        self.stack.addWidget(self.trade_panel)

        # 页签 2：风控事件 --------------------------------------------------
        self.risk_panel = Panel("风控事件", "拒单、强制止损与风控拦截记录", self)
        self.record_filter = SegmentedControl(["全部", "拒单", "止损"], self.risk_panel)
        self.record_filter.changed.connect(lambda _value: self._render_risk_records())
        self.risk_panel.add_header_action(self.record_filter)

        self.risk_records = DataTable(
            [
                Column("时间", resize=QHeaderView.ResizeMode.Fixed, width=155),
                Column("类型", resize=QHeaderView.ResizeMode.Fixed, width=110),
                Column("状态", resize=QHeaderView.ResizeMode.Fixed, width=90),
                Column("策略", resize=QHeaderView.ResizeMode.Fixed, width=150),
                Column("交易对", resize=QHeaderView.ResizeMode.Fixed, width=110),
                Column("原因"),
            ],
            self.risk_panel,
            sortable=False,
            compact=True,
        )
        self.risk_records.set_empty_state("暂无风控事件", "拒单与止损触发后会记录在这里")
        self.risk_panel.add_widget(self.risk_records, 1)
        self.stack.addWidget(self.risk_panel)

    def select_tab(self, name: str) -> None:
        """程序化切换到指定页签。"""
        self.tabs.set_current(name, emit=True)

    def _switch_tab(self, name: str) -> None:
        """切换交易事件 / 风控事件视图。"""
        self.stack.setCurrentIndex(0 if name == "交易事件" else 1)

    def fetch_data(self, client: BackendApiClient) -> dict[str, Any]:
        """后台并发拉取交易事件与风控事件。"""
        account = self.account_args()
        return {
            "events": client.trade_events(**account),
            "records": client.risk_records(**account),
        }

    def apply_data(self, data: Any) -> None:
        """回填日志数据并刷新筛选下拉。"""
        if not isinstance(data, dict):
            return
        self._events_raw = list(data.get("events") or data.get("trade_events") or [])
        self._records_raw = list(data.get("records") or data.get("risk_records") or [])
        self._sync_symbol_filter()
        self._render_trade_events()
        self._render_risk_records()

    def _sync_symbol_filter(self) -> None:
        """根据当前交易事件刷新交易对筛选选项。"""
        current = str(self.symbol_filter.currentData() or "")
        symbols = sorted(
            {
                str(item.get("symbol") or "").upper()
                for item in self._events_raw
                if isinstance(item, dict) and item.get("symbol")
            }
        )
        self.symbol_filter.blockSignals(True)
        self.symbol_filter.clear()
        self.symbol_filter.addItem("全部交易对", "")
        for symbol in symbols:
            self.symbol_filter.addItem(symbol, symbol)
        idx = self.symbol_filter.findData(current)
        self.symbol_filter.setCurrentIndex(max(idx, 0))
        self.symbol_filter.blockSignals(False)

    def _render_trade_events(self) -> None:
        """渲染交易事件表。"""
        selected = str(self.symbol_filter.currentData() or "")
        items = [
            item
            for item in self._events_raw
            if isinstance(item, dict)
            and (not selected or str(item.get("symbol") or "").upper() == selected)
        ]
        rows = [
            [
                time_text(item.get("created_at_ms")),
                code_label(EVENT_TYPE, item.get("event_type")),
                str(item.get("symbol") or "—"),
                event_summary(item),
                "",
            ]
            for item in items
        ]
        self.trade_events.set_rows(rows)
        for row_index, item in enumerate(items):
            button = event_params_button(self.trade_events, self, item)
            if button is not None:
                self.trade_events.setCellWidget(row_index, 4, button)

    def _render_risk_records(self) -> None:
        """渲染风控事件表。"""
        mode = self.record_filter.current
        filtered: list[dict[str, Any]] = []
        for item in self._records_raw:
            if not isinstance(item, dict):
                continue
            record_type = str(item.get("record_type") or "")
            status = str(item.get("status") or "")
            if mode == "拒单" and status != "rejected":
                continue
            if mode == "止损" and record_type not in _STOP_TYPES:
                continue
            filtered.append(item)

        rows = [
            [
                time_text(item.get("created_at_ms")),
                code_label(RECORD_TYPE, item.get("record_type")),
                "",
                item.get("strategy_id") or "--",
                item.get("symbol") or "--",
                item.get("reason") or "--",
            ]
            for item in filtered
        ]
        self.risk_records.set_rows(rows)
        for row_index, item in enumerate(filtered):
            raw_status = str(item.get("status") or "")
            tone = "danger" if raw_status in {"rejected", "triggered", "failed"} else "info"
            badge = StatusBadge(code_label(RECORD_STATUS, raw_status), tone, self.risk_records)
            self.risk_records.setCellWidget(row_index, 2, badge)


__all__ = ["TradeLogsPage"]
