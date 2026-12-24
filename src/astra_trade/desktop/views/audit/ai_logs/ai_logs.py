"""模型日志与审计页面：模型调用明细、工具调用与 Token 用量。"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from astra_trade.desktop.api.api_client import BackendApiClient
from astra_trade.desktop.components.common.combo import ComboBox
from astra_trade.desktop.components.common.data_table import Column, DataTable
from astra_trade.desktop.components.common.empty_state import EmptyStateWidget
from astra_trade.desktop.components.common.loading import LoadingButton
from astra_trade.desktop.components.common.panel import Panel
from astra_trade.desktop.components.common.segmented_control import SegmentedControl
from astra_trade.desktop.components.common.status_badge import StatusBadge
from astra_trade.desktop.components.common.toast import show_toast
from astra_trade.desktop.components.common.underline_tabs import UnderlineTabs
from astra_trade.desktop.stores.context import DesktopContext
from astra_trade.desktop.styles.icons import make_icon
from astra_trade.desktop.utils.formatting import time_text
from astra_trade.desktop.views.base import BasePage

_TAB_NAMES = ("模型调用", "工具调用", "Token 用量")


def _format_int(value: Any) -> str:
    """把整数格式化为带千分位的文本。"""
    try:
        return f"{int(value or 0):,}"
    except (TypeError, ValueError):
        return "0"


def _sum_metrics(items: list[Any]) -> dict[str, Any]:
    """把若干周期小计累加成一个合计行，用于窗口内的「总计」。"""
    totals: dict[str, Any] = {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "calls": 0,
    }
    for item in items:
        if not isinstance(item, dict):
            continue
        for key in totals:
            try:
                totals[key] += int(item.get(key) or 0)
            except (TypeError, ValueError):
                continue
    return totals


def _pretty_json(value: Any) -> str:
    """安全格式化 JSON 对象用于只读检视面板。"""
    if value is None or value == "":
        return "{}"
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return json.dumps(parsed, ensure_ascii=False, indent=2, default=str)
        except ValueError:
            return value
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


class AiLogsPage(BasePage):
    """全局 AI 审计与统计：模型调用、工具调用、Token 用量。"""

    account_scoped = False

    def __init__(self, context: DesktopContext, parent: QWidget | None = None) -> None:
        """创建模型日志与审计页面。"""
        super().__init__(
            "模型日志与审计",
            "集中查看大模型逐次调用详情、MCP 工具调用与 Token 用量。",
            context,
            parent,
        )
        tokens = context.theme.tokens
        self._calls_raw: list[dict[str, Any]] = []
        self._calls_view: list[dict[str, Any]] = []
        self._tools_raw: list[dict[str, Any]] = []
        self._models_raw: list[dict[str, Any]] = []
        self._token_stats: dict[str, Any] = {}
        self._token_model_cards: dict[str, QFrame] = {}
        self._selected_call: dict[str, Any] | None = None

        refresh = LoadingButton("刷新", self, color=tokens.muted)
        refresh.setCursor(Qt.CursorShape.PointingHandCursor)
        refresh.setIcon(make_icon("refresh", tokens.muted, size=15))
        refresh.setIconSize(QSize(15, 15))
        refresh.clicked.connect(self._refresh_with_loading)
        self.register_refresh_button(refresh)
        from astra_trade.desktop.components.chat import make_ask_ai_button

        self.add_header_action(
            make_ask_ai_button(self, "请分析近期模型调用延迟、失败原因与 Token 消耗")
        )
        self.add_header_action(refresh)

        self.tabs = UnderlineTabs(list(_TAB_NAMES), self)
        self.tabs.changed.connect(self._switch_tab)
        self.content.addWidget(self.tabs)

        self.stack = QStackedWidget(self)
        self.content.addWidget(self.stack, 1)

        self._build_calls_tab()
        self._build_tools_tab()
        self._build_tokens_tab()

    def _build_calls_tab(self) -> None:
        """构建「模型调用」页签：上表下详情（Request / Response 左右对照）。"""
        panel = Panel("模型调用日志", "逐次大模型请求耗时、Token 与完整入参/返回检视", self)
        self.call_model_filter = ComboBox(panel)
        self.call_model_filter.setFixedWidth(180)
        self.call_model_filter.addItem("全部模型", "")
        self.call_model_filter.currentIndexChanged.connect(lambda _: self._render_calls())
        self.call_status_filter = ComboBox(panel)
        self.call_status_filter.setFixedWidth(110)
        self.call_status_filter.addItem("全部状态", "")
        self.call_status_filter.addItem("成功", "ok")
        self.call_status_filter.addItem("失败", "error")
        self.call_status_filter.currentIndexChanged.connect(lambda _: self._render_calls())
        panel.add_header_action(self.call_model_filter)
        panel.add_header_action(self.call_status_filter)

        splitter = QSplitter(Qt.Orientation.Vertical, panel)
        self.calls_table = DataTable(
            [
                Column("时间", resize=QHeaderView.ResizeMode.Fixed, width=150),
                Column("账户", resize=QHeaderView.ResizeMode.Fixed, width=130),
                Column("任务", resize=QHeaderView.ResizeMode.Fixed, width=110),
                Column("模型", resize=QHeaderView.ResizeMode.Fixed, width=170),
                Column("状态", resize=QHeaderView.ResizeMode.Fixed, width=76),
                Column("输入 / 输出 Token", resize=QHeaderView.ResizeMode.Fixed, width=140),
                Column("耗时", resize=QHeaderView.ResizeMode.Fixed, width=90),
            ],
            splitter,
            sortable=False,
            compact=True,
        )
        self.calls_table.set_empty_state("暂无模型调用记录", "Agent 调用大模型后会自动记录")
        self.calls_table.cellClicked.connect(self._on_call_row_clicked)
        splitter.addWidget(self.calls_table)

        inspector = QWidget(splitter)
        inspector_layout = QVBoxLayout(inspector)
        inspector_layout.setContentsMargins(0, 8, 0, 0)
        inspector_layout.setSpacing(8)
        top_bar = QHBoxLayout()
        top_bar.setContentsMargins(0, 0, 0, 0)
        self.call_detail_title = QLabel("调用详情 · 点击上方记录查看入参与返回", inspector)
        self.call_detail_title.setObjectName("SectionTitle")
        top_bar.addWidget(self.call_detail_title, 1)
        copy_btn = QPushButton("复制 JSON", inspector)
        copy_btn.setObjectName("Ghost")
        copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        copy_btn.clicked.connect(self._copy_call_json)
        top_bar.addWidget(copy_btn)
        inspector_layout.addLayout(top_bar)

        detail_row = QHBoxLayout()
        detail_row.setContentsMargins(0, 0, 0, 0)
        detail_row.setSpacing(12)

        req_box = QVBoxLayout()
        req_box.setSpacing(4)
        req_lbl = QLabel("请求入参 (Request)", inspector)
        req_lbl.setObjectName("FieldLabel")
        self.call_request_view = QPlainTextEdit(inspector)
        self.call_request_view.setObjectName("MessageDetail")
        self.call_request_view.setReadOnly(True)
        self.call_request_view.setPlaceholderText("选择一条调用记录查看请求入参…")
        req_box.addWidget(req_lbl)
        req_box.addWidget(self.call_request_view, 1)

        resp_box = QVBoxLayout()
        resp_box.setSpacing(4)
        resp_lbl = QLabel("模型返回 (Response / Error)", inspector)
        resp_lbl.setObjectName("FieldLabel")
        self.call_response_view = QPlainTextEdit(inspector)
        self.call_response_view.setObjectName("MessageDetail")
        self.call_response_view.setReadOnly(True)
        self.call_response_view.setPlaceholderText("选择一条调用记录查看模型返回或错误信息…")
        resp_box.addWidget(resp_lbl)
        resp_box.addWidget(self.call_response_view, 1)

        detail_row.addLayout(req_box, 1)
        detail_row.addLayout(resp_box, 1)
        inspector_layout.addLayout(detail_row, 1)
        splitter.addWidget(inspector)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)

        panel.add_widget(splitter, 1)
        self.stack.addWidget(panel)

    def _build_tools_tab(self) -> None:
        """构建「工具调用」页签。"""
        panel = Panel("MCP 工具调用", "Agent 调用内置交易工具与外部 MCP 服务的执行明细", self)
        self.tools_table = DataTable(
            [
                Column("时间", resize=QHeaderView.ResizeMode.Fixed, width=150),
                Column("来源", resize=QHeaderView.ResizeMode.Fixed, width=100),
                Column("工具", resize=QHeaderView.ResizeMode.Fixed, width=180),
                Column("状态", resize=QHeaderView.ResizeMode.Fixed, width=76),
                Column("参数"),
                Column("错误", resize=QHeaderView.ResizeMode.Fixed, width=220),
            ],
            panel,
            sortable=False,
            compact=True,
        )
        self.tools_table.set_empty_state("暂无工具调用记录", "Agent 调用工具后会记录在这里")
        panel.add_widget(self.tools_table, 1)
        self.stack.addWidget(panel)

    _TOKEN_MODES = ("总计 / 模型", "每天", "每月")

    def _build_tokens_tab(self) -> None:
        """构建「Token 用量」页签：总计行 + 每模型行卡片的分层表格。"""
        panel = Panel(
            "Token 消耗统计",
            "「总计 / 模型」看累计与各模型小计；「每天 / 每月」按周期分组，合计见右上角",
            self,
            spacing=4,
            header_gap=8,
        )
        self.token_summary_label = QLabel("累计 0 Tokens · 输入 0 · 输出 0", panel)
        self.token_summary_label.setObjectName("Muted")
        self.token_mode = SegmentedControl(list(self._TOKEN_MODES), panel)
        self.token_mode.changed.connect(lambda _: self._render_token_stats())
        panel.add_header_action(self.token_summary_label)
        panel.add_header_action(self.token_mode)

        scroll = QScrollArea(panel)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        list_content = QWidget(scroll)
        list_content.setObjectName("StrategyListContent")
        self._token_rows_layout = QVBoxLayout(list_content)
        self._token_rows_layout.setContentsMargins(0, 0, 0, 0)
        self._token_rows_layout.setSpacing(8)
        self.token_empty_state = EmptyStateWidget(
            "暂无 Token 消耗记录",
            "大模型调用后会自动累计统计",
            list_content,
        )
        self.token_empty_state.hide()
        self._token_rows_layout.addWidget(self.token_empty_state)
        self._token_rows_layout.addStretch(1)
        scroll.setWidget(list_content)
        panel.add_widget(scroll, 1)
        self.stack.addWidget(panel)

    def _token_metric_values(self, item: dict[str, Any]) -> list[tuple[str, QLabel]]:
        """构建四列统计：列标题与内容标签。"""
        prompt_label = QLabel(_format_int(item.get("prompt_tokens")))
        prompt_label.setObjectName("StructuredValue")
        completion_label = QLabel(_format_int(item.get("completion_tokens")))
        completion_label.setObjectName("StructuredValue")
        total_label = QLabel(_format_int(item.get("total_tokens")))
        total_label.setObjectName("StructuredValue")
        calls_label = QLabel(_format_int(item.get("calls")))
        calls_label.setObjectName("StructuredValue")
        return [
            ("输入 Tokens", prompt_label),
            ("输出 Tokens", completion_label),
            ("总 Tokens", total_label),
            ("调用次数", calls_label),
        ]

    def _token_metric_box(
        self, column_title: str, content: QLabel, *, show_title: bool = True
    ) -> QWidget:
        """构建固定宽度的「列标题 + 值」小盒；数值右对齐保证同列上下对齐。"""
        box = QWidget()
        box.setFixedWidth(130 if column_title != "调用次数" else 100)
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(1)
        align = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        content.setAlignment(align)
        if show_title:
            title_label = QLabel(column_title)
            title_label.setObjectName("StructuredColumnTitle")
            title_label.setAlignment(align)
            column.addWidget(title_label)
        else:
            column.addStretch(1)
        column.addWidget(content)
        if not show_title:
            column.addStretch(1)
        return box

    def _token_group_card(
        self, title: str, item: dict[str, Any], *, summary: bool = False
    ) -> QFrame:
        """构建外层大卡片：标题条（名称 + 徽章 + 四列小计）+ 内嵌模型行容器。"""
        card = QFrame()
        card.setObjectName("StructuredRowCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(1)

        bar = QWidget(card)
        bar.setObjectName("StructuredSummaryBar")
        bar.setFixedHeight(40)
        bar_row = QHBoxLayout(bar)
        bar_row.setContentsMargins(13, 0, 13, 0)
        bar_row.setSpacing(8)
        name_label = QLabel(title)
        name_label.setObjectName("StructuredTitle")
        bar_row.addWidget(name_label)
        badge = QLabel("全部" if summary else "小计")
        badge.setObjectName("MiniChip")
        badge.setFixedHeight(20)
        if summary:
            badge.setProperty("tone", "accent")
        bar_row.addWidget(badge, 0, Qt.AlignmentFlag.AlignVCenter)
        bar_row.addStretch(1)
        for column_title, content in self._token_metric_values(item):
            content.setObjectName("StructuredTitle")
            bar_row.addWidget(self._token_metric_box(column_title, content))
        layout.addWidget(bar)

        inner = QWidget(card)
        inner.setObjectName("TokenGroupBody")
        inner_layout = QVBoxLayout(inner)
        # 左右 0 让内嵌行与标题条等宽，行的 13px 边距与标题条一致，保证列上下对齐。
        inner_layout.setContentsMargins(0, 6, 0, 6)
        inner_layout.setSpacing(6)
        inner_layout.addStretch(1)
        layout.addWidget(inner)
        return card

    def _token_group_body(self, card: QFrame) -> QVBoxLayout:
        """取外层大卡片的内嵌行容器布局（构建时固定在第 2 项）。"""
        inner = card.layout().itemAt(1).widget()
        layout = inner.layout()
        assert isinstance(layout, QVBoxLayout)
        return layout

    def _token_model_row(self, item: dict[str, Any], *, clickable_key: str = "") -> QFrame:
        """构建内嵌的模型小卡片行（浅灰底 + 四列指标，可点击跳转）。"""
        row = QFrame()
        row.setObjectName("TokenModelRow")
        row.setFixedHeight(40)
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(13, 0, 13, 0)
        row_layout.setSpacing(8)
        name_label = QLabel(str(item.get("label") or item.get("model") or "--"))
        name_label.setObjectName("StructuredValue")
        name_label.setFixedWidth(150)
        row_layout.addWidget(name_label)
        row_layout.addStretch(1)
        # 内层行不带列标题（标题只在外层标题条出现一次），仅对齐显示数值。
        for column_title, content in self._token_metric_values(item):
            row_layout.addWidget(self._token_metric_box(column_title, content, show_title=False))
        if clickable_key:
            row.setCursor(Qt.CursorShape.PointingHandCursor)
            row.mousePressEvent = self._make_token_card_click(  # type: ignore[method-assign]
                clickable_key
            )
        return row

    def select_tab(self, name: str) -> None:
        """程序化切换到指定页签。"""
        self.tabs.set_current(name, emit=True)

    def _switch_tab(self, name: str) -> None:
        """按页签名称切换主栈索引。"""
        if name in _TAB_NAMES:
            self.stack.setCurrentIndex(_TAB_NAMES.index(name))

    def fetch_data(self, client: BackendApiClient) -> dict[str, Any]:
        """后台并发拉取全局模型调用日志、工具调用与 Token 汇总。"""
        return {
            "calls": client.ai_logs(limit=200),
            "tools": client.agent_tool_calls(),
            "models": client.ai_models(),
            "token_stats": client.ai_token_stats(),
        }

    def apply_data(self, data: Any) -> None:
        """刷新三个页签的数据与筛选选项。"""
        if not isinstance(data, dict):
            return
        self._calls_raw = list(data.get("calls") or [])
        self._tools_raw = list(data.get("tools") or [])
        self._models_raw = list(data.get("models") or [])
        stats = data.get("token_stats")
        self._token_stats = stats if isinstance(stats, dict) else {}

        self._sync_filters()
        self._render_calls()
        self._render_tools()
        self._render_token_stats()

    def _sync_filters(self) -> None:
        """同步模型筛选下拉。"""
        cur_model = str(self.call_model_filter.currentData() or "")
        model_options: list[tuple[str, str]] = []
        seen_ids: set[str] = set()
        for item in self._models_raw:
            if not isinstance(item, dict):
                continue
            mid = str(item.get("model_id") or "")
            label = str(item.get("label") or item.get("model_name") or mid)
            if mid and mid not in seen_ids:
                seen_ids.add(mid)
                model_options.append((mid, label))
        for item in self._calls_raw:
            if not isinstance(item, dict):
                continue
            mid = str(item.get("model_id") or item.get("model") or "")
            label = str(item.get("model") or mid)
            if mid and mid not in seen_ids:
                seen_ids.add(mid)
                model_options.append((mid, label))
        self.call_model_filter.blockSignals(True)
        self.call_model_filter.clear()
        self.call_model_filter.addItem("全部模型", "")
        for mid, label in model_options:
            self.call_model_filter.addItem(label, mid)
        self.call_model_filter.setCurrentIndex(max(self.call_model_filter.findData(cur_model), 0))
        self.call_model_filter.blockSignals(False)

    def _render_calls(self) -> None:
        """渲染模型调用日志表，并自动刷新首条详情。"""
        model_id = str(self.call_model_filter.currentData() or "")
        status = str(self.call_status_filter.currentData() or "")
        filtered: list[dict[str, Any]] = []
        for item in self._calls_raw:
            if not isinstance(item, dict):
                continue
            item_mid = str(item.get("model_id") or item.get("model") or "")
            if model_id and item_mid != model_id and str(item.get("model") or "") != model_id:
                continue
            item_ok = item.get("status") == "ok"
            if status == "ok" and not item_ok:
                continue
            if status == "error" and item_ok:
                continue
            filtered.append(item)

        self._calls_view = filtered
        rows = [
            [
                time_text(item.get("created_at_ms")),
                item.get("account_label") or "--",
                item.get("task") or "--",
                item.get("model") or "--",
                "",
                f"{_format_int(item.get('prompt_tokens'))} / "
                f"{_format_int(item.get('completion_tokens'))}",
                f"{int(item.get('latency_ms') or 0):,} ms",
            ]
            for item in filtered
        ]
        self.calls_table.set_rows(rows)
        for idx, item in enumerate(filtered):
            ok = item.get("status") == "ok"
            badge = StatusBadge("成功" if ok else "失败", "success" if ok else "danger", self)
            self.calls_table.setCellWidget(idx, 4, badge)
        if filtered:
            self._show_call_detail(filtered[0])
        else:
            self._selected_call = None
            self.call_detail_title.setText("调用详情 · 暂无匹配记录")
            self.call_request_view.setPlainText("")
            self.call_response_view.setPlainText("")

    def _on_call_row_clicked(self, row: int, _column: int) -> None:
        """点击模型调用行时展示完整请求与返回。"""
        if 0 <= row < len(self._calls_view):
            self._show_call_detail(self._calls_view[row])

    def _show_call_detail(self, item: dict[str, Any]) -> None:
        """把选中调用的 Request 与 Response 渲染到下方左右分栏。"""
        self._selected_call = item
        call_id = item.get("call_id") or "--"
        model_name = item.get("model") or "--"
        self.call_detail_title.setText(f"调用详情 · {call_id} ({model_name})")
        self.call_request_view.setPlainText(_pretty_json(item.get("request")))
        response_payload = (
            {"error": item.get("error"), "response": item.get("response")}
            if item.get("error")
            else item.get("response")
        )
        self.call_response_view.setPlainText(_pretty_json(response_payload))

    def _copy_call_json(self) -> None:
        """复制当前选中调用的完整 JSON 到剪贴板。"""
        if not self._selected_call:
            return
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(_pretty_json(self._selected_call))
            show_toast(self, "已复制调用详情 JSON", self.context.theme.tokens, level="success")

    def _render_tools(self) -> None:
        """渲染 MCP 工具调用表。"""
        rows = [
            [
                time_text(item.get("created_at_ms")),
                item.get("source") or "内置工具",
                item.get("tool_name") or item.get("tool") or "--",
                "",
                str(item.get("arguments") or item.get("params") or "--"),
                str(item.get("error") or ""),
            ]
            for item in self._tools_raw
            if isinstance(item, dict)
        ]
        self.tools_table.set_rows(rows)
        for idx, item in enumerate(r for r in self._tools_raw if isinstance(r, dict)):
            ok = item.get("status") in {"ok", "success", True} or not item.get("error")
            badge = StatusBadge("成功" if ok else "失败", "success" if ok else "danger", self)
            self.tools_table.setCellWidget(idx, 3, badge)

    def _render_token_stats(self) -> None:
        """渲染 Token 统计：总计行 + 分组（模型 / 日期 / 月份）与每模型小计。"""
        total = self._token_stats.get("total")
        total = total if isinstance(total, dict) else {}
        mode = self.token_mode.current
        # 分组：每项为 (周期小计行, 该周期内各模型小计)；总计 / 模型 模式整表一组。
        # 默认只展示当前周期（每天→当月，每月→今年），历史数据等查询条件上线后再放开；
        # 后端按 UTC strftime 归桶，这里也用 UTC 前缀匹配，保证窗口与分桶键一致。
        now = datetime.now(UTC)
        if mode == "每天":
            prefix = f"{now:%Y-%m}"
            groups = [
                (item, item.get("models") or [])
                for item in self._token_stats.get("daily") or []
                if isinstance(item, dict) and str(item.get("date") or "").startswith(prefix)
            ]
            # 汇总行与下方周期卡片同口径：只合计当前窗口内的数据。
            window_total = _sum_metrics([item for item, _ in groups])
            summary_prefix = "本月累计"
        elif mode == "每月":
            prefix = f"{now:%Y}"
            groups = [
                (item, item.get("models") or [])
                for item in self._token_stats.get("monthly") or []
                if isinstance(item, dict) and str(item.get("month") or "").startswith(prefix)
            ]
            window_total = _sum_metrics([item for item, _ in groups])
            summary_prefix = "本年累计"
        else:
            groups = [(None, self._token_stats.get("models") or [])]
            window_total = total
            summary_prefix = "累计"
        self.token_summary_label.setText(
            f"{summary_prefix} {_format_int(window_total.get('total_tokens'))} Tokens · "
            f"输入 {_format_int(window_total.get('prompt_tokens'))} · "
            f"输出 {_format_int(window_total.get('completion_tokens'))}"
        )
        self._rebuild_token_rows(window_total, groups)

    def _rebuild_token_rows(
        self,
        total: dict[str, Any],
        groups: list[tuple[dict[str, Any] | None, list[Any]]],
    ) -> None:
        """重建「大框套小框」：周期大卡片内嵌各模型小卡片行；空数据显示空态。"""
        while self._token_rows_layout.count():
            entry = self._token_rows_layout.takeAt(0)
            widget = entry.widget() if entry is not None else None
            if widget is not None and widget is not self.token_empty_state:
                widget.setParent(None)
                widget.deleteLater()
        self._token_rows_layout.insertWidget(0, self.token_empty_state)
        self._token_rows_layout.addStretch(1)
        self._token_model_cards.clear()

        has_data = bool(total.get("calls") or total.get("total_tokens") or groups)
        if not has_data:
            # 每天 / 每月 只展示当前周期，空态需区分「窗口内无数据」与「从未有记录」。
            mode = self.token_mode.current
            if mode == "每天":
                self.token_empty_state.set_message(
                    "本月暂无 Token 消耗", "切换到「总计 / 模型」查看历史累计"
                )
            elif mode == "每月":
                self.token_empty_state.set_message(
                    "今年暂无 Token 消耗", "切换到「总计 / 模型」查看历史累计"
                )
            else:
                self.token_empty_state.set_message(
                    "暂无 Token 消耗记录", "大模型调用后会自动累计统计"
                )
        self.token_empty_state.setVisible(not has_data)
        if not has_data:
            return

        def _add_card(widget: QWidget) -> None:
            # stretch 固定在末尾，新卡片插入到它之前。
            self._token_rows_layout.insertWidget(self._token_rows_layout.count() - 1, widget)

        # 总计大卡片只在「总计 / 模型」模式常驻顶部；每天 / 每月 的合计已移到右上角汇总行，
        # 列表里直接是周期卡片，不再重复一行「按天合计 / 按月合计」。
        mode = self.token_mode.current
        if mode == "总计 / 模型":
            total_card = self._token_group_card("总计", total, summary=True)
            total_body = self._token_group_body(total_card)
            self._token_model_cards["总计"] = total_card
            _add_card(total_card)
        else:
            total_body = None

        def _add_model_row(layout: QVBoxLayout, model_item: dict[str, Any]) -> None:
            key = str(model_item.get("model_id") or model_item.get("model") or "")
            clickable = key if key in self.call_model_targets() else ""
            row = self._token_model_row(model_item, clickable_key=clickable)
            layout.insertWidget(layout.count() - 1, row)
            if clickable:
                self._token_model_cards[key] = row

        total_models = groups[0][1] if groups and groups[0][0] is None else []
        if total_body is not None:
            for model_item in total_models:
                if isinstance(model_item, dict):
                    _add_model_row(total_body, model_item)

        for period, models in groups:
            if period is None:
                continue  # 总计 / 模型 模式的模型行已并入总计大卡片。
            title = str(period.get("date") or period.get("month") or "--")
            group_card = self._token_group_card(title, period)
            group_body = self._token_group_body(group_card)
            for model_item in models:
                if isinstance(model_item, dict):
                    _add_model_row(group_body, model_item)
            _add_card(group_card)

    def call_model_targets(self) -> set[str]:
        """「模型调用」筛选器当前可用的模型键集合。"""
        targets: set[str] = set()
        for idx in range(self.call_model_filter.count()):
            data = self.call_model_filter.itemData(idx)
            if data:
                targets.add(str(data))
        return targets

    def _make_token_card_click(self, key: str):
        """生成点击模型行卡片后跳转「模型调用」并按模型筛选的回调。"""

        def handler(_event) -> None:
            idx = self.call_model_filter.findData(key)
            if idx >= 0:
                self.call_model_filter.setCurrentIndex(idx)
            self.select_tab("模型调用")

        return handler


__all__ = ["AiLogsPage"]
