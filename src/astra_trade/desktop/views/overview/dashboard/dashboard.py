"""仪表盘页面。"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from PySide6.QtCore import QDateTime, QSize, Qt, QTime
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QWidget,
)

from astra_trade.desktop.api.api_client import BackendApiClient
from astra_trade.desktop.components.common.data_table import Column, DataTable
from astra_trade.desktop.components.common.event_params import event_params_button
from astra_trade.desktop.components.common.kpi_card import KpiCard
from astra_trade.desktop.components.common.loading import LoadingButton
from astra_trade.desktop.components.common.panel import Panel
from astra_trade.desktop.components.common.segmented_control import SegmentedControl
from astra_trade.desktop.components.common.status_badge import StatusBadge
from astra_trade.desktop.stores.context import DesktopContext
from astra_trade.desktop.styles.icons import make_icon
from astra_trade.desktop.utils.event_format import event_category, event_summary
from astra_trade.desktop.utils.formatting import (
    decimal_text,
    is_positive,
    signed_text,
    time_text,
)
from astra_trade.desktop.utils.labels import STRATEGY_MODE, STRATEGY_STATUS, code_label
from astra_trade.desktop.views.base import BasePage

_EVENT_CATEGORIES: tuple[str, ...] = ("策略", "交易", "风控", "其他")


class DashboardPage(BasePage):
    """账户 KPI、持仓、策略状态与最近事件。"""

    requires_account = True

    def __init__(self, context: DesktopContext, parent: QWidget | None = None) -> None:
        """创建页面。"""
        super().__init__(
            "仪表盘",
            "账户权益、持仓、策略与系统运行状态总览。",
            context,
            parent,
        )
        tokens = context.theme.tokens
        self._range = "今日"
        self._event_filter = "全部"
        self._events_all: list[dict[str, Any]] = []
        self._color_scheme = context.depth_color if context.depth_color in {"cn", "intl"} else "cn"
        self._positions_sig: str = ""
        self._strategies_sig: str = ""
        self._events_sig: str = ""
        self._positions_all: list[dict[str, Any]] = []

        self.range_control = SegmentedControl(["今日", "7日", "30日"], self)
        self.range_control.changed.connect(self._on_range_changed)
        self.add_header_action(self.range_control)
        refresh = LoadingButton("刷新", self, color=tokens.muted)
        refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        refresh.setIcon(make_icon("refresh", tokens.muted, size=15))
        refresh.setIconSize(QSize(15, 15))
        refresh.clicked.connect(self._refresh_with_loading)
        self.register_refresh_button(refresh)
        self.add_header_action(refresh)

        self.cards = {
            "equity": KpiCard(
                "账户权益", tokens, self, icon="bank", color_scheme=self._color_scheme
            ),
            "available": KpiCard(
                "可用保证金", tokens, self, icon="sliders", color_scheme=self._color_scheme
            ),
            "unrealized": KpiCard(
                "未实现盈亏", tokens, self, icon="chart", color_scheme=self._color_scheme
            ),
            "today": KpiCard(
                "今日盈亏", tokens, self, icon="swap", color_scheme=self._color_scheme
            ),
            "total": KpiCard(
                "累计盈亏", tokens, self, icon="dashboard", color_scheme=self._color_scheme
            ),
        }
        cards_layout = QHBoxLayout()
        cards_layout.setSpacing(14)
        for card in self.cards.values():
            cards_layout.addWidget(card, 1)
        self.content.addLayout(cards_layout)

        # 交易员风控驾驶舱摘要条：总在险名义额 / 净值敞口比 / 手续费磨损率。
        self.risk_strip = QLabel("在险敞口 --  ·  手续费磨损 --", self)
        self.risk_strip.setObjectName("Muted")
        self.risk_strip.setContentsMargins(2, 0, 2, 0)
        self.content.addWidget(self.risk_strip)

        context.theme.add_listener(self._apply_theme)
        context.add_depth_color_listener(self._on_depth_color_changed)

        self.positions = DataTable(
            [
                Column("交易对"),
                Column(
                    "方向",
                    resize=QHeaderView.ResizeMode.Fixed,
                    width=56,
                ),
                Column("张数", resize=QHeaderView.ResizeMode.Fixed, width=56),
                Column("持仓量", resize=QHeaderView.ResizeMode.Fixed, width=76),
                Column("标记价", resize=QHeaderView.ResizeMode.Fixed, width=84),
                Column("收益", resize=QHeaderView.ResizeMode.Fixed, width=68),
            ],
            self,
            sortable=False,
            compact=True,
        )
        self.positions.set_empty_state("暂无持仓", "当前账户没有持仓")
        self.strategies = DataTable(
            [
                Column("策略"),
                Column("交易对", resize=QHeaderView.ResizeMode.Fixed, width=90),
                Column("模式", resize=QHeaderView.ResizeMode.Fixed, width=64),
                Column("状态", resize=QHeaderView.ResizeMode.Fixed, width=72),
                Column("预算", resize=QHeaderView.ResizeMode.Fixed, width=78),
                Column("止损", resize=QHeaderView.ResizeMode.Fixed, width=70),
            ],
            self,
            sortable=False,
            compact=True,
        )
        self.strategies.set_empty_state("暂无策略", "创建策略后显示运行状态")

        positions_panel = Panel("当前持仓", "实时仓位与标记价", self)
        positions_panel.add_header_action(self._view_all_button("trading"))
        positions_panel.add_widget(self.positions, 1)
        strategies_panel = Panel("策略运行状态", "运行模式与止损保护", self)
        strategies_panel.add_header_action(self._view_all_button("strategy"))
        strategies_panel.add_widget(self.strategies, 1)

        self.events = DataTable(
            [
                Column(
                    "时间",
                    resize=QHeaderView.ResizeMode.Fixed,
                    width=152,
                ),
                Column(
                    "类型",
                    resize=QHeaderView.ResizeMode.Fixed,
                    width=96,
                ),
                Column("详情"),
                Column("参数", resize=QHeaderView.ResizeMode.Fixed, width=64),
            ],
            self,
            sortable=False,
        )
        self.events.set_empty_state("暂无事件", "策略、交易与风控事件会显示在这里")
        events_panel = Panel("最近事件", "策略、交易与风控事件", self)
        self.event_filter = SegmentedControl(
            ["全部", "策略", "交易", "风控"],
            self,
        )
        self.event_filter.changed.connect(self._on_event_filter)
        events_panel.add_header_action(self.event_filter)
        events_panel.add_header_action(self._view_all_button("trade_logs"))
        events_panel.add_widget(self.events, 1)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(14)
        grid.addWidget(positions_panel, 0, 0)
        grid.addWidget(strategies_panel, 0, 1)
        grid.addWidget(events_panel, 1, 0, 1, 2)
        grid.setRowStretch(0, 1)
        grid.setRowStretch(1, 1)
        self.content.addLayout(grid, 1)

        self.warning = QLabel("", self)
        self.warning.setObjectName("ErrorBanner")
        self.warning.setWordWrap(True)
        self.warning.hide()
        self.content.insertWidget(0, self.warning)

    def _view_all_button(self, page_id: str) -> QPushButton:
        """创建「查看全部」链接按钮。"""
        button = QPushButton("查看全部 →", self)
        button.setObjectName("LinkButton")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(lambda: self.navigation_requested.emit(page_id))
        return button

    def fetch_data(self, client: BackendApiClient) -> Any:
        """后台读取仪表盘及合并后的策略、交易事件（按当前账户）。"""
        return client.dashboard(**self.account_args(), start_ms=self._range_start_ms())

    def _apply_theme(self, tokens: Any) -> None:
        """主题切换后同步 KPI 图标颜色；页面隐藏时延后刷新。"""
        self._run_theme_update(tokens, self._refresh_theme_cards)

    def _refresh_theme_cards(self, tokens: Any) -> None:
        """按当前主题刷新 KPI 卡片。"""
        for card in self.cards.values():
            card.apply_theme(tokens)

    def _on_depth_color_changed(self, scheme: str) -> None:
        """响应红涨绿跌 / 绿涨红跌全局配色切换，保持仪表盘与行情/交易页语义一致。"""
        self._color_scheme = scheme if scheme in {"cn", "intl"} else "cn"
        for card in self.cards.values():
            card.set_color_scheme(self._color_scheme)
        self._positions_sig = ""
        self._render_positions(self._positions_all)

    def _on_range_changed(self, value: str) -> None:
        """记录时间范围切换并重新计算盈亏。"""
        self._range = value
        self.cards["today"].title_label.setText(f"{value}盈亏")
        self.refresh()

    def _range_start_ms(self) -> int:
        """返回本地时间范围内首日零点的 UTC 毫秒时间戳。"""
        days = {"今日": 0, "7日": 6, "30日": 29}.get(self._range, 0)
        midnight = QDateTime.currentDateTime().addDays(-days)
        midnight.setTime(QTime(0, 0, 0, 0))
        return midnight.toMSecsSinceEpoch()

    def _on_event_filter(self, value: str) -> None:
        """按事件类别过滤表格。"""
        self._event_filter = value
        self._render_events()

    def apply_data(self, data: Any) -> None:
        """更新仪表盘。"""
        if not isinstance(data, dict):
            return
        self.warning.hide()
        account = data.get("account") if isinstance(data.get("account"), dict) else {}
        equity = account.get("equity", "0")
        available = account.get("available", "0")
        unrealized = account.get("unrealized_pnl", "0")
        self.cards["equity"].set_value(
            decimal_text(equity),
            "账户总权益",
            unit="USDT",
        )
        self.cards["available"].set_value(
            decimal_text(available),
            "可用于开仓",
            unit="USDT",
        )
        change, change_positive = _ratio_text(unrealized, equity)
        self.cards["unrealized"].set_value(
            signed_text(unrealized),
            "浮动盈亏",
            is_positive(unrealized),
            unit="USDT",
            change=change,
            change_positive=change_positive,
        )
        pnl = data.get("pnl") if isinstance(data.get("pnl"), dict) else {}
        range_pnl = pnl.get("range_pnl")
        total_pnl = pnl.get("total_pnl")
        self.cards["today"].set_value(
            signed_text(range_pnl),
            "已实现盈亏（扣手续费）" if range_pnl is not None else "暂无成交记录",
            is_positive(range_pnl),
            unit="USDT",
        )
        self.cards["total"].set_value(
            signed_text(total_pnl),
            "已实现盈亏（扣手续费）" if total_pnl is not None else "暂无成交记录",
            is_positive(total_pnl),
            unit="USDT",
        )

        positions = data.get("positions") if isinstance(data.get("positions"), list) else []
        self._positions_all = [item for item in positions if isinstance(item, dict)]
        self._render_positions(self._positions_all)
        strategies = data.get("strategies") if isinstance(data.get("strategies"), list) else []
        self._render_strategies(strategies)
        events = data.get("events") if isinstance(data.get("events"), list) else []
        self._events_all = [item for item in events if isinstance(item, dict)]
        self._render_events()
        self._update_risk_strip(equity, self._positions_all, pnl)

        worker = data.get("worker") if isinstance(data.get("worker"), dict) else {}
        if worker.get("error"):
            self.warning.setText(f"Worker: {worker['error']}")
            self.warning.show()

    def _update_risk_strip(
        self, equity_raw: object, positions: list[dict[str, Any]], pnl: dict[str, Any]
    ) -> None:
        """更新总在险名义额、杠杆敞口占比与历史手续费磨损率提示。"""
        try:
            equity_dec = Decimal(str(equity_raw))
        except (InvalidOperation, ValueError, TypeError):
            equity_dec = Decimal("0")
        notional_sum = Decimal("0")
        for pos in positions:
            try:
                notional_sum += abs(Decimal(str(pos.get("notional") or 0)))
            except (InvalidOperation, ValueError, TypeError):
                continue
        exp_text = f"{notional_sum:.1f} USDT"
        if equity_dec > 0:
            exp_text += f"（{notional_sum / equity_dec * 100:.0f}% 权益 / {notional_sum / equity_dec:.2f}x）"
        wear = pnl.get("fee_wear_pct")
        gross = pnl.get("gross_pnl_all")
        fees = pnl.get("total_fees_all")
        if wear is not None:
            wear_text = f"{wear}%（手续费 {decimal_text(fees)} / 毛利 {decimal_text(gross)}）"
        elif fees is not None:
            wear_text = f"手续费 {decimal_text(fees)} USDT"
        else:
            wear_text = "--"
        self.risk_strip.setText(
            f"当前持仓名义敞口：{exp_text}  ·  持仓币数：{len(positions)}  ·  历史手续费磨损：{wear_text}"
        )

    def _render_positions(self, positions: list[Any]) -> None:
        """渲染持仓表与方向徽章（带签名比对避免无变化重建子控件）。"""
        import json as _json

        items = [item for item in positions if isinstance(item, dict)]
        sig = _json.dumps(
            [
                (
                    i.get("symbol"),
                    i.get("position_side"),
                    i.get("volume"),
                    i.get("notional"),
                    i.get("mark_price"),
                    i.get("unrealized_pnl"),
                    self._color_scheme,
                )
                for i in items
            ],
            default=str,
        )
        if sig == self._positions_sig:
            return
        self._positions_sig = sig
        rows = [
            [
                item.get("symbol"),
                _direction_label(str(item.get("position_side") or "")),
                decimal_text(item.get("volume")),
                decimal_text(item.get("notional")),
                decimal_text(item.get("mark_price")),
                signed_text(item.get("unrealized_pnl")),
            ]
            for item in items
        ]
        self.positions.set_rows(rows)
        for index, item in enumerate(items):
            label, tone = _direction_badge(
                str(item.get("position_side") or ""), scheme=self._color_scheme
            )
            self.positions.set_cell_widget(
                index,
                1,
                StatusBadge(label, tone, self.positions),
                text=label,
            )

    def _render_strategies(self, strategies: list[Any]) -> None:
        """渲染策略表、状态与止损徽章（带签名比对跳过无变化重绘）。"""
        import json as _json

        items = [item for item in strategies if isinstance(item, dict)]
        sig = _json.dumps(
            [
                (
                    i.get("name"),
                    i.get("symbol"),
                    i.get("mode"),
                    i.get("status"),
                    i.get("budget"),
                    i.get("stop_loss_enabled"),
                )
                for i in items
            ],
            default=str,
        )
        if sig == self._strategies_sig:
            return
        self._strategies_sig = sig
        rows = [
            [
                item.get("name"),
                item.get("symbol"),
                code_label(STRATEGY_MODE, item.get("mode")),
                _status_label(str(item.get("status") or "")),
                decimal_text(item.get("budget")),
                "已启用" if item.get("stop_loss_enabled") else "缺失",
            ]
            for item in items
        ]
        self.strategies.set_rows(rows)
        for index, item in enumerate(items):
            status_label, status_tone = _status_badge(str(item.get("status") or ""))
            self.strategies.set_cell_widget(
                index,
                3,
                StatusBadge(status_label, status_tone, self.strategies),
                text=status_label,
            )
            stop_text, stop_tone = (
                ("已启用", "success") if item.get("stop_loss_enabled") else ("缺失", "warning")
            )
            self.strategies.set_cell_widget(
                index,
                5,
                StatusBadge(stop_text, stop_tone, self.strategies),
                text=stop_text,
            )

    def _render_events(self) -> None:
        """按当前筛选渲染事件表、类型徽章与参数入口（带签名比对跳过无变化重绘）。"""
        import json as _json

        selected = self._event_filter
        items = [
            item
            for item in self._events_all
            if selected == "全部" or event_category(item) == selected
        ]
        sig = _json.dumps(
            [
                (selected, i.get("created_at_ms"), event_category(i), event_summary(i))
                for i in items
            ],
            default=str,
        )
        if sig == self._events_sig:
            return
        self._events_sig = sig
        rows = [
            [
                _event_time(item.get("created_at_ms")),
                event_category(item),
                event_summary(item),
                "",
            ]
            for item in items
        ]
        self.events.set_rows(rows)
        for index, item in enumerate(items):
            category = event_category(item)
            self.events.set_cell_widget(
                index,
                1,
                StatusBadge(category, _event_tone(category), self.events),
                text=category,
            )
            self.events.set_cell_widget(index, 3, event_params_button(self.events, self, item))


def _direction_label(side: str) -> str:
    """持仓方向中文文案。"""
    return "做多" if side == "long" else "做空" if side == "short" else "--"


def _direction_badge(side: str, *, scheme: str = "cn") -> tuple[str, str]:
    """持仓方向与语义色（跟随全局红涨绿跌 / 绿涨红跌设置）。"""
    if side == "long":
        return "做多", ("success" if scheme == "intl" else "danger")
    if side == "short":
        return "做空", ("danger" if scheme == "intl" else "success")
    return "--", "neutral"


def _status_label(status: str) -> str:
    """策略状态中文文案。"""
    return STRATEGY_STATUS.get(status, (status or "--", "neutral"))[0]


def _status_badge(status: str) -> tuple[str, str]:
    """策略状态与语义色。"""
    return STRATEGY_STATUS.get(status, (status or "--", "neutral"))


def _ratio_text(value: object, base: object) -> tuple[str, bool | None]:
    """计算相对基准的百分比文案与方向。"""
    try:
        number = Decimal(str(value))
        denominator = Decimal(str(base))
    except (InvalidOperation, ValueError):
        return "", None
    if denominator == 0:
        return "", None
    ratio = number / denominator * 100
    return f"{ratio:+.2f}%", ratio > 0 if ratio != 0 else None


def _event_tone(category: str) -> str:
    """事件类别的徽章色调。"""
    return {
        "策略": "info",
        "交易": "success",
        "风控": "danger",
        "其他": "neutral",
    }.get(category, "neutral")


def _event_time(value: object) -> str:
    """事件时间文本。"""
    return time_text(value)


__all__ = ["DashboardPage"]
