"""策略管理页面。"""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from typing import Any

import shiboken6
from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLineEdit,
    QProgressDialog,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from astra_trade.desktop.api.api_client import BackendApiClient
from astra_trade.desktop.components.common.confirm_dialog import confirm, error
from astra_trade.desktop.components.common.empty_state import EmptyStateWidget
from astra_trade.desktop.components.common.loading import LoadingButton
from astra_trade.desktop.components.common.panel import Panel
from astra_trade.desktop.components.common.segmented_control import SegmentedControl
from astra_trade.desktop.components.common.summary_card import SummaryCard
from astra_trade.desktop.components.common.toast import show_toast
from astra_trade.desktop.components.trading.strategy_row_card import StrategyRowCard
from astra_trade.desktop.stores.context import DesktopContext
from astra_trade.desktop.styles.icons import make_icon
from astra_trade.desktop.utils.formatting import decimal_text
from astra_trade.desktop.views.base import BasePage
from astra_trade.desktop.views.trading.strategy.strategy_detail import StrategyDetailDialog
from astra_trade.desktop.views.trading.strategy.strategy_wizard import StrategyWizard


class StrategyPage(BasePage):
    """策略列表、创建与生命周期操作。"""

    requires_account = True

    def __init__(self, context: DesktopContext, parent: QWidget | None = None) -> None:
        """创建页面。"""
        super().__init__(
            "策略管理",
            "创建、启动、暂停与停止 DIRECT / GRID 策略。",
            context,
            parent,
        )
        tokens = context.theme.tokens
        self._items: list[dict[str, Any]] = []
        self._row_cards: dict[str, StrategyRowCard] = {}
        self._selected_id = ""
        self._filter = "全部"
        self._query = ""

        create = QPushButton("创建策略", self)
        create.setObjectName("Primary")
        create.setCursor(Qt.CursorShape.PointingHandCursor)
        create.setIcon(make_icon("plus", tokens.on_accent, size=15))
        create.setIconSize(QSize(15, 15))
        create.clicked.connect(self.open_wizard)
        from astra_trade.desktop.components.chat import make_ask_ai_button

        self.add_header_action(
            make_ask_ai_button(self, "请总结当前运行中策略状态、风险敞口与优化建议")
        )
        self.add_header_action(create)
        refresh = LoadingButton("刷新", self, color=tokens.muted)
        refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        refresh.setIcon(make_icon("refresh", tokens.muted, size=15))
        refresh.setIconSize(QSize(15, 15))
        refresh.clicked.connect(self._refresh_with_loading)
        self.register_refresh_button(refresh)
        self.add_header_action(refresh)

        self.summary = {
            "running": SummaryCard("运行中策略", self),
            "paused": SummaryCard("已暂停", self),
            "error": SummaryCard("异常告警", self),
            "occupied": SummaryCard("总占用名义额", self),
        }
        summary_layout = QHBoxLayout()
        summary_layout.setSpacing(14)
        for card in self.summary.values():
            summary_layout.addWidget(card, 1)
        self.content.addLayout(summary_layout)

        self.panel = Panel(
            "策略列表",
            "实时策略、策略编码与止盈监控",
            self,
            spacing=4,
            header_gap=8,
        )
        self.search = QLineEdit(self.panel)
        self.search.setPlaceholderText("搜索名称 / 编码 / 交易对")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(220)
        self.search.setFixedHeight(30)
        self.search.textChanged.connect(self._on_search_changed)
        self.filter_control = SegmentedControl(["全部", "运行中", "已暂停"], self.panel)
        self.filter_control.changed.connect(self._on_filter_changed)
        # 查询条件回到标题栏右侧（第一版布局），不再单独占一行。
        self.panel.add_header_action(self.search)
        self.panel.add_header_action(self.filter_control)

        scroll = QScrollArea(self.panel)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        list_content = QWidget(scroll)
        list_content.setObjectName("StrategyListContent")
        self._list_layout = QVBoxLayout(list_content)
        self._list_layout.setContentsMargins(0, 0, 0, 0)
        self._list_layout.setSpacing(0)
        self._rows_layout = QVBoxLayout()
        self._rows_layout.setContentsMargins(0, 0, 0, 0)
        self._rows_layout.setSpacing(8)
        self._list_layout.addLayout(self._rows_layout)
        self._list_layout.addStretch(1)
        self.empty_state = EmptyStateWidget(
            "暂无策略",
            "创建第一个策略后查看运行状态",
            list_content,
            action_text="+ 创建策略",
        )
        self.empty_state.action_clicked.connect(self.open_wizard)
        self.empty_state.hide()
        self._list_layout.addWidget(self.empty_state)
        self._list_layout.addStretch(1)
        scroll.setWidget(list_content)
        self.panel.add_widget(scroll, 1)
        self.content.addWidget(self.panel, 1)
        context.theme.add_listener(self._apply_theme)

    def open_wizard(self) -> None:
        """打开创建向导。"""
        dialog = StrategyWizard(self.context.theme.tokens, self, context=self.context)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        payload = dialog.payload()
        account_args = self.account_args()

        def fetch(client: BackendApiClient) -> Any:
            return client.create_strategy(payload, **account_args)

        def success(result: Any) -> None:
            if not isinstance(result, dict):
                error(self, "创建失败", "后台未返回有效的策略数据")
                return
            show_toast(self, "策略已创建", self.context.theme.tokens, level="success")
            self.refresh(force=True)

        self._run_busy(
            "正在创建策略，请稍候…",
            fetch,
            success,
            lambda message: error(self, "创建失败", message),
        )

    def open_edit_for(self, strategy_id: str) -> None:
        """打开未启动策略的编辑表单。"""
        item = next(
            (
                candidate
                for candidate in self._items
                if str(candidate.get("strategy_id") or "") == strategy_id
            ),
            None,
        )
        if item is None:
            item = self.context.call("strategy_detail", strategy_id, **self.account_args())
        if not isinstance(item, dict):
            error(self, "读取失败", self.context.last_error_exc or self.context.last_error)
            return
        if item.get("status") not in {"draft", "stopped", "error"}:
            error(self, "无法编辑", "只有未启动或已停止的策略可以编辑。")
            return
        dialog = StrategyWizard(
            self.context.theme.tokens,
            self,
            strategy=item,
            context=self.context,
        )
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        payload = dialog.payload()
        account_args = self.account_args()

        def fetch(client: BackendApiClient) -> Any:
            return client.update_strategy(strategy_id, payload, **account_args)

        def success(result: Any) -> None:
            if not isinstance(result, dict):
                error(self, "编辑失败", "后台未返回有效的策略数据")
                return
            show_toast(self, "策略已更新", self.context.theme.tokens, level="success")
            self.refresh(force=True)

        self._run_busy(
            "正在保存策略参数，请稍候…",
            fetch,
            success,
            lambda message: error(self, "编辑失败", message),
        )

    def selected_id(self) -> str:
        """读取选中策略 ID。"""
        return self._selected_id

    def show_detail(self) -> None:
        """打开当前选中策略详情。"""
        strategy_id = self.selected_id()
        if strategy_id:
            self.show_detail_for(strategy_id)

    def show_detail_for(self, strategy_id: str) -> None:
        """按 ID 打开策略详情。"""
        detail = self.context.call("strategy_detail", strategy_id, **self.account_args())
        if not isinstance(detail, dict):
            error(self, "读取失败", self.context.last_error_exc or self.context.last_error)
            return
        StrategyDetailDialog(detail, self.context.theme.tokens, self).exec()

    def run_action(self, action: str) -> None:
        """对当前选中策略执行操作。"""
        strategy_id = self.selected_id()
        if not strategy_id:
            return
        self.run_action_for(strategy_id, action)

    def run_action_for(self, strategy_id: str, action: str) -> None:
        """按 ID 执行策略操作。"""
        if action in {"stop", "close"} and not confirm(
            self,
            "确认操作",
            "停止策略不会取消已有仓位的强制止损；平仓会立即平掉持仓。",
            danger=True,
        ):
            return
        account_args = self.account_args()
        messages = {
            "start": "正在启动策略，可能需要获取行情并下单…",
            "pause": "正在暂停策略…",
            "resume": "正在恢复策略…",
            "stop": "正在停止策略…",
            "close": "正在平仓，请稍候…",
        }

        def fetch(client: BackendApiClient) -> Any:
            return client.strategy_action(strategy_id, action, **account_args)

        def success(result: Any) -> None:
            if not isinstance(result, dict):
                error(self, "操作失败", "后台未返回有效的策略数据")
                return
            show_toast(self, f"操作完成: {action}", self.context.theme.tokens, level="success")
            self.refresh(force=True)

        self._run_busy(
            messages.get(action, "正在处理策略操作…"),
            fetch,
            success,
            lambda message: error(self, "操作失败", message),
        )

    def _run_busy(
        self,
        message: str,
        fetcher: Callable[[BackendApiClient], Any],
        on_success: Callable[[Any], None],
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        """在后台线程执行耗时写操作，并用模态 loading 阻塞重复点击。"""
        progress = QProgressDialog(message, "", 0, 0, self)
        progress.setWindowTitle("请稍候")
        progress.setCancelButton(None)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.setMinimumWidth(360)
        progress.show()

        def close_loading() -> None:
            if shiboken6.isValid(progress):
                progress.close()

        def success(result: Any) -> None:
            close_loading()
            if shiboken6.isValid(self):
                on_success(result)

        def failure(error_message: str) -> None:
            close_loading()
            if not shiboken6.isValid(self):
                return
            if on_error is None:
                error(self, "操作失败", error_message)
            else:
                on_error(error_message)

        self.context.fetch_async(fetcher, success, failure)

    def fetch_data(self, client: BackendApiClient) -> Any:
        """后台读取当前账户的策略列表。"""
        return client.strategies(**self.account_args())

    def apply_data(self, items: Any) -> None:
        """更新汇总指标并重建策略行。"""
        if not isinstance(items, list):
            return
        self._items = [item for item in items if isinstance(item, dict)]
        self._update_summary()
        self._rebuild_rows()

    def _update_summary(self) -> None:
        """计算运行中、暂停、异常与名义占用汇总；已停止策略不计入名义占用。"""
        running = sum(1 for item in self._items if item.get("status") == "running")
        paused = sum(1 for item in self._items if item.get("status") == "paused")
        errors = sum(
            1
            for item in self._items
            if item.get("health") in {"error", "unavailable"} or item.get("error")
        )
        occupied = Decimal("0")
        by_symbol: dict[str, Decimal] = {}
        limit = Decimal("0")
        for item in self._items:
            item_limit = _amount_value(item.get("risk_position_limit"))
            if item_limit is not None and item_limit > limit:
                limit = item_limit
            if str(item.get("status") or "") == "stopped":
                # 已停止的策略不再占用名义额度，不计入总额与单币种峰值。
                continue
            value = _amount_value(item.get("occupied_notional"))
            if value is not None:
                occupied += value
                key = str(item.get("symbol") or item.get("strategy_id") or "")
                by_symbol[key] = by_symbol.get(key, Decimal("0")) + value
        self.summary["running"].set_value(str(running), "个策略")
        self.summary["paused"].set_value(str(paused), "个策略")
        self.summary["error"].set_value(str(errors), "个策略")
        hint = "USDT"
        if limit > 0:
            peak = max(by_symbol.values(), default=Decimal("0"))
            ratio = peak / limit * 100
            hint = f"USDT · 单币种最高名义占用率 {ratio:.1f}%（上限 {decimal_text(limit)}）"
        self.summary["occupied"].set_value(decimal_text(occupied), hint)

    def _on_filter_changed(self, value: str) -> None:
        """切换状态筛选。"""
        self._filter = value
        self._rebuild_rows()

    def _on_search_changed(self, text: str) -> None:
        """按名称/编码/交易对搜索。"""
        self._query = text.strip().lower()
        self._rebuild_rows()

    def _matches(self, item: dict[str, Any]) -> bool:
        """判断策略是否符合当前筛选与搜索条件。"""
        status = str(item.get("status") or "")
        if self._filter == "运行中" and status not in {"running", "starting"}:
            return False
        if self._filter == "已暂停" and status != "paused":
            return False
        if not self._query:
            return True
        haystack = " ".join(
            (
                str(item.get("name") or ""),
                str(item.get("strategy_id") or ""),
                str(item.get("symbol") or ""),
            )
        ).lower()
        return self._query in haystack

    def _rebuild_rows(self) -> None:
        """按筛选条件重建复合行卡片。"""
        while self._rows_layout.count():
            entry = self._rows_layout.takeAt(0)
            widget = entry.widget() if entry is not None else None
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._row_cards.clear()

        visible = [item for item in self._items if self._matches(item)]
        for item in visible:
            card = StrategyRowCard(item, self.context.theme.tokens, self.panel)
            card.action_triggered.connect(self._on_row_action)
            card.selected.connect(self._select_row)
            card.copied.connect(self._on_code_copied)
            self._rows_layout.addWidget(card)
            self._row_cards[str(item.get("strategy_id") or "")] = card

        if self._selected_id not in self._row_cards:
            self._selected_id = ""
        if not self._items:
            self.empty_state.set_message("暂无策略", "创建第一个策略后查看运行状态")
        else:
            self.empty_state.set_message("没有匹配的策略", "调整筛选条件或搜索关键词")
        self.empty_state.setVisible(not visible)
        self.panel.set_subtitle("实时策略、策略编码与止盈监控")

    def _select_row(self, strategy_id: str) -> None:
        """记录选中策略并刷新选中态。"""
        self._selected_id = strategy_id
        for key, card in self._row_cards.items():
            card.setProperty("selected", "true" if key == strategy_id else "false")
            style = card.style()
            if style is not None:
                style.unpolish(card)
                style.polish(card)

    def _on_code_copied(self, strategy_id: str) -> None:
        """提示完整策略编码已复制。"""
        show_toast(
            self,
            f"已复制策略编码 {strategy_id}",
            self.context.theme.tokens,
            level="success",
        )

    def _apply_theme(self, tokens: Any) -> None:
        """主题切换后重建行卡片；页面隐藏时延后到重新显示再执行。"""
        self._run_theme_update(tokens, self._refresh_theme_rows)

    def _refresh_theme_rows(self, _tokens: Any) -> None:
        """按当前主题重建策略行卡片。"""
        self._rebuild_rows()

    def _on_row_action(self, key: str) -> None:
        """分发行内操作。"""
        action, _, strategy_id = key.partition("|")
        if not strategy_id:
            return
        if action == "detail":
            self.show_detail_for(strategy_id)
            return
        if action == "edit":
            self.open_edit_for(strategy_id)
            return
        self.run_action_for(strategy_id, action)


def _amount_value(value: Any) -> Decimal | None:
    """把接口金额转换为 Decimal；缺失或非法时返回 None。"""
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return number if number.is_finite() else None


__all__ = ["StrategyPage"]
