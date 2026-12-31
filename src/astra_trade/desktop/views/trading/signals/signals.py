"""桌面端「机会信号」记录与复盘看板（与策略管理页一致的复合行卡片布局）。"""

from __future__ import annotations

import contextlib
from datetime import datetime
from typing import Any

import shiboken6
from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from astra_trade.desktop.api.api_client import BackendApiClient
from astra_trade.desktop.components.common.combo import ComboBox, current_value
from astra_trade.desktop.components.common.data_table import Column, DataTable
from astra_trade.desktop.components.common.empty_state import EmptyStateWidget
from astra_trade.desktop.components.common.loading import LoadingButton
from astra_trade.desktop.components.common.panel import Panel
from astra_trade.desktop.components.common.status_badge import StatusBadge
from astra_trade.desktop.components.common.summary_card import SummaryCard
from astra_trade.desktop.components.common.toast import show_toast
from astra_trade.desktop.components.trading.signal_row_card import (
    REGIME_LABELS,
    SETUP_LABELS,
    STATUS_LABELS,
    SignalRowCard,
)
from astra_trade.desktop.stores.context import DesktopContext
from astra_trade.desktop.styles.icons import make_icon
from astra_trade.desktop.views.base import BasePage

_MODE_LABELS: dict[str, tuple[str, str]] = {
    "live": ("实盘启用 (live)", "success"),
    "shadow": ("影子观察 (shadow)", "info"),
    "off": ("已关闭 (off)", "warning"),
}

_PROFILE_LABELS: dict[str, str] = {
    "intraday": "日内",
    "swing": "波段",
    "position": "中长线",
    "custom": "自定义",
}


def _format_scan_item(item: dict[str, Any]) -> str:
    """将单币种扫描结果格式化为可读文本。"""
    symbol = str(item.get("symbol") or "-")
    regime_raw = str(item.get("regime") or "TRANSITION")
    regime = REGIME_LABELS.get(regime_raw, regime_raw)
    winner = item.get("winner")
    created = int(item.get("signals_created") or 0)
    if winner:
        direction = str(item.get("direction") or "")
        score = item.get("score")
        score_text = f"，{score}分" if score is not None else ""
        return f"{symbol}: {regime} · 通过闸门 {winner} {direction}{score_text}"
    if created > 0:
        return f"{symbol}: {regime} · 命中形态但被闸门拦截（新增 {created} 条记录）"
    return f"{symbol}: {regime} · 未命中入场形态"


_REJECT_CODE_LABELS: dict[str, str] = {
    "RISK_REJECTED": "交易风控预检拒绝（如止损宽度超限、名义上限或保证金不足）",
    "G5_STOP_WIDTH": "止损宽度超出允许范围（扫描/风控上限 2.0×ATR）",
    "SYMBOL_MISMATCH": "复核返回的决策币种与当前目标信号不一致",
    "REVIEW_TIMEOUT": "超过信号有效期仍未完成复核，已自动过期",
    "START_FAILED": "策略创建或启动失败",
}


class SignalDetailDialog(QDialog):
    """单条机会信号的 12 项硬闸门逐项明细与打分拆解弹窗。"""

    def __init__(self, item: dict[str, Any], parent: QWidget | None = None) -> None:
        """构建信号详情弹窗。"""
        super().__init__(parent)
        self.setWindowTitle(f"机会信号明细 · {item.get('symbol') or ''}")
        self.resize(680, 520)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        setup_raw = str(item.get("setup_type") or "")
        setup_text = SETUP_LABELS.get(setup_raw, setup_raw)
        direction = "做多" if str(item.get("direction") or "").lower() == "long" else "做空"
        title = QLabel(f"{item.get('symbol') or '--'} · {setup_text} ({direction})", self)
        title.setObjectName("SectionTitle")
        layout.addWidget(title)

        status_raw = str(item.get("status") or "")
        status_text = STATUS_LABELS.get(status_raw, (status_raw or "--", "neutral"))[0]
        reject_code = str(item.get("reject_code") or "").strip()
        lines = [
            f"信号 ID：{item.get('signal_id')}    状态：{status_text}    "
            f"市场状态：{REGIME_LABELS.get(str(item.get('regime') or ''), str(item.get('regime') or ''))}",
            f"建议入场：{item.get('suggested_entry')}    回踩区间：[{item.get('entry_low')}, {item.get('entry_high')}]",
            f"止损价：{item.get('stop_price')}    T1：{item.get('target1')}    "
            f"T2：{item.get('target2') or '--'}    扣费净RR：{item.get('rr_t1')}R",
            f"规则评分：{item.get('score')} 分    拒绝码：{reject_code or '无'}",
            f"关联运行：{item.get('execution_id') or '--'}    "
            f"关联决策：{item.get('decision_id') or '--'}    "
            f"关联策略：{item.get('strategy_id') or '--'}",
            f"形态理由：{', '.join(item.get('reasons') or []) or '--'}",
            f"打分拆解：{item.get('score_breakdown') or {}}",
            "",
            "================ 硬性入场闸门逐项明细 ================",
        ]
        gate_checks = [
            chk
            for chk in (item.get("gate") or item.get("gate_checks") or [])
            if isinstance(chk, dict)
        ]
        has_failed_gate = False
        has_reject_code_in_gate = False
        for chk in gate_checks:
            passed = bool(chk.get("passed"))
            mark = "✅" if passed else "❌"
            code = str(chk.get("code") or chk.get("name") or "-")
            if not passed:
                has_failed_gate = True
            if reject_code and code == reject_code and not passed:
                has_reject_code_in_gate = True
            msg = chk.get("message") or chk.get("detail") or ""
            actual = chk.get("actual")
            threshold = chk.get("threshold")
            extra = f"（实测 {actual} / 阈值 {threshold}）" if actual or threshold else ""
            lines.append(f"{mark} {code}: {msg}{extra}")

        if reject_code and not has_reject_code_in_gate:
            label = str(item.get("reject_reason") or "").strip() or _REJECT_CODE_LABELS.get(
                reject_code, "后续风控/复核环节拦截"
            )
            lines.extend(
                [
                    "",
                    "================ 后续拦截 / 终止原因 ================",
                    (
                        "⚠️ 说明：扫描阶段的已启用闸门均显示通过，实际拦截发生在后续环节："
                        if not has_failed_gate
                        else "⚠️ 说明：除上方闸门明细外，信号还记录了以下终止原因："
                    ),
                    f"❌ {reject_code}: {label}",
                ]
            )

        viewer = QPlainTextEdit(self)
        viewer.setReadOnly(True)
        viewer.setPlainText("\n".join(lines))
        layout.addWidget(viewer, 1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        close_btn = QPushButton("关闭", self)
        close_btn.setObjectName("Primary")
        close_btn.clicked.connect(self.accept)
        footer.addWidget(close_btn)
        layout.addLayout(footer)


class ScanDetailDialog(QDialog):
    """最近一次机会扫描（定时收盘或手动触发）的逐币种明细弹窗。"""

    def __init__(self, scan: dict[str, Any], parent: QWidget | None = None) -> None:
        """构建扫盘明细弹窗。"""
        super().__init__(parent)
        self.setWindowTitle("最近扫盘详细记录")
        self.resize(760, 460)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        ts_ms = int(scan.get("created_at_ms") or 0)
        ts_text = (
            datetime.fromtimestamp(ts_ms / 1000).strftime("%Y-%m-%d %H:%M:%S")
            if ts_ms > 0
            else datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        )
        src_text = "手动扫描" if scan.get("source") == "manual" else "定时扫盘"
        mode = str(scan.get("mode") or "shadow")
        scanned = int(scan.get("scanned") or 0)
        created = int(scan.get("signals_created") or 0)
        candidates = int(scan.get("candidates") or 0)

        title = QLabel(f"{src_text}明细 · {ts_text}", self)
        title.setObjectName("SectionTitle")
        layout.addWidget(title)

        meta = QLabel(
            f"模式：{mode}  ·  已扫描 {scanned} 个币种  ·  新增 {created} 条信号  ·  通过闸门 {candidates} 条",
            self,
        )
        meta.setObjectName("Muted")
        layout.addWidget(meta)

        table = DataTable(
            [
                Column("币种", resize=QHeaderView.ResizeMode.Fixed, width=116),
                Column("市场状态", resize=QHeaderView.ResizeMode.Fixed, width=180),
                Column("扫描结果", resize=QHeaderView.ResizeMode.Fixed, width=130),
                Column("命中详情", resize=QHeaderView.ResizeMode.Stretch),
            ],
            self,
            sortable=False,
            row_height=36,
        )
        raw_items = scan.get("items")
        items = (
            [it for it in raw_items if isinstance(it, dict)] if isinstance(raw_items, list) else []
        )
        rows: list[list[str]] = []
        badges: list[tuple[str, str]] = []
        for it in items:
            sym = str(it.get("symbol") or "--")
            reg_raw = str(it.get("regime") or "TRANSITION")
            reg = REGIME_LABELS.get(reg_raw, reg_raw)
            winner = it.get("winner")
            item_created = int(it.get("signals_created") or 0)
            if winner:
                direction = "做多" if str(it.get("direction") or "").lower() == "long" else "做空"
                score = it.get("score")
                score_text = f" · {score}分" if score is not None else ""
                setup_text = SETUP_LABELS.get(str(winner), str(winner))
                res_text, tone = "通过闸门", "success"
                detail = f"{setup_text} ({direction}){score_text}"
            elif item_created > 0:
                res_text, tone = "闸门拦截", "warning"
                detail = f"命中形态但被闸门拦截（新增 {item_created} 条记录）"
            else:
                res_text, tone = "未命中形态", "neutral"
                detail = "--"
            rows.append([sym, reg, "", detail])
            badges.append((res_text, tone))
        table.set_rows(rows)
        for idx, (res_text, tone) in enumerate(badges):
            holder = QWidget(table)
            h_layout = QHBoxLayout(holder)
            h_layout.setContentsMargins(6, 0, 6, 0)
            h_layout.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            h_layout.addWidget(StatusBadge(res_text, tone, holder))
            table.set_cell_widget(idx, 2, holder, text=res_text)
        if not rows:
            table.set_empty_state("暂无币种明细", "本次扫描未返回逐币种记录")
        layout.addWidget(table, 1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        close_btn = QPushButton("关闭", self)
        close_btn.setObjectName("Primary")
        close_btn.clicked.connect(self.accept)
        footer.addWidget(close_btn)
        layout.addLayout(footer)


_SIGNAL_PAGE_SIZE = 20
_MAX_RENDERED_SIGNALS = 100


class SignalsPage(BasePage):
    """纯记录与复盘视图：对齐策略管理页的汇总卡 + 复合行卡片列表布局。"""

    def __init__(self, context: DesktopContext, parent: QWidget | None = None) -> None:
        """构建机会信号记录与复盘看板。"""
        super().__init__(
            "机会信号",
            "查看确定性结构扫描记录、入场闸门逐项明细与 24h 复盘归因统计；扫盘与闸门参数在「信号配置」修改。",
            context,
            parent,
        )
        tokens = context.theme.tokens
        self._all_signals: list[dict[str, Any]] = []
        self._row_cards: dict[str, SignalRowCard] = {}
        self._last_scan: dict[str, Any] | None = None
        self._selected_id = ""
        self._status = ""
        self._query = ""
        self._visible_limit = _SIGNAL_PAGE_SIZE
        self._render_signature: str | None = None
        self._initial_scroll_done = False
        self._suppress_auto_load_more = False
        self._has_more_signals = False
        self._pending_signals: list[dict[str, Any]] | None = None

        # 页头操作区（与策略管理页面一致）。
        self.mode_badge = StatusBadge("引擎加载中…", "neutral", self, dot=True)
        self.goto_config_btn = QPushButton("去配置", self)
        self.goto_config_btn.setObjectName("Ghost")
        self.goto_config_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.goto_config_btn.clicked.connect(
            lambda: self.navigation_requested.emit("signal_config")
        )

        self.scan_btn = QPushButton("立即扫描", self)
        self.scan_btn.setObjectName("Primary")
        self.scan_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.scan_btn.setIcon(make_icon("spark", tokens.on_accent, size=15))
        self.scan_btn.setIconSize(QSize(15, 15))
        self.scan_btn.clicked.connect(self.trigger_manual_scan)

        self.refresh_btn = LoadingButton("刷新", self, color=tokens.muted)
        self.refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh_btn.setIcon(make_icon("refresh", tokens.muted, size=15))
        self.refresh_btn.setIconSize(QSize(15, 15))
        self.refresh_btn.clicked.connect(self._refresh_with_loading)
        self.register_refresh_button(self.refresh_btn)

        from astra_trade.desktop.components.chat import make_ask_ai_button

        self.add_header_action(self.mode_badge)
        self.add_header_action(make_ask_ai_button(self, "/信号归因 分析近期机会信号放行与拦截分布"))
        self.add_header_action(self.goto_config_btn)
        self.add_header_action(self.scan_btn)
        self.add_header_action(self.refresh_btn)

        # 1. 顶部 4 张汇总指标卡（与策略管理页 SummaryCard 布局一致）。
        self.summary = {
            "engine": SummaryCard("机会引擎与周期", self),
            "signals": SummaryCard("信号流水统计", self),
            "perf": SummaryCard("24h 归因统计", self),
            "filter_eval": SummaryCard("闸门 / 否决均值", self),
        }
        summary_layout = QHBoxLayout()
        summary_layout.setSpacing(14)
        for card in self.summary.values():
            summary_layout.addWidget(card, 1)
        self.content.addLayout(summary_layout)

        # 2. 主列表卡片：与策略管理页一致的 Panel + QScrollArea + 复合行卡片。
        self.panel = Panel(
            "信号流水",
            "按时间正序展示结构扫描记录（最新在最底部），双击行或点「闸门详情」查看入场闸门逐项明细",
            self,
            spacing=6,
            header_gap=8,
        )
        self.search = QLineEdit(self.panel)
        self.search.setPlaceholderText("搜索币种 / 形态 / 拒绝码")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(220)
        self.search.setFixedHeight(30)
        self.search.textChanged.connect(self._on_search_changed)

        self.status_filter = ComboBox(self.panel)
        self.status_filter.setFixedWidth(165)
        self.status_filter.addItem("全部状态", "")
        self.status_filter.addItem("影子记录 (shadow)", "shadow_logged")
        self.status_filter.addItem("待复核 (candidate)", "candidate")
        self.status_filter.addItem("闸门拦截 (rejected)", "gate_rejected")
        self.status_filter.addItem("LLM 否决 (vetoed)", "vetoed")
        self.status_filter.addItem("限价挂单中 (pending)", "pending_entry")
        self.status_filter.addItem("已成交 (filled)", "filled")
        self.status_filter.addItem("已平仓 (closed)", "closed")
        self.status_filter.addItem("已过期/失效 (expired)", "expired")
        self.status_filter.currentIndexChanged.connect(self._on_status_changed)

        self.panel.add_header_action(self.search)
        self.panel.add_header_action(self.status_filter)

        self.scan_bar = QWidget(self.panel)
        scan_bar_layout = QHBoxLayout(self.scan_bar)
        scan_bar_layout.setContentsMargins(2, 0, 2, 2)
        scan_bar_layout.setSpacing(10)
        self.scan_summary_label = QLabel("", self.scan_bar)
        self.scan_summary_label.setObjectName("Muted")
        self.scan_detail_btn = QPushButton("查看详细记录", self.scan_bar)
        self.scan_detail_btn.setObjectName("LinkButton")
        self.scan_detail_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.scan_detail_btn.clicked.connect(self._open_last_scan_detail)
        scan_bar_layout.addWidget(self.scan_summary_label)
        scan_bar_layout.addWidget(self.scan_detail_btn)
        scan_bar_layout.addStretch(1)
        self.scan_bar.hide()
        self.panel.add_widget(self.scan_bar)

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
            "暂无机会信号",
            "等待 K 线收盘自动扫盘，或点击「立即扫描」手动检查当前结构",
            list_content,
            action_text="立即扫描",
        )
        self.empty_state.action_clicked.connect(self.trigger_manual_scan)
        self.empty_state.hide()
        self._list_layout.addWidget(self.empty_state)
        self._list_layout.addStretch(1)
        scroll.setWidget(list_content)
        self._list_content = list_content
        self._scroll_area = scroll
        scroll_bar = scroll.verticalScrollBar()
        if scroll_bar is not None:
            scroll_bar.valueChanged.connect(self._on_scroll_value_changed)
        self.panel.add_widget(scroll, 1)

        self.new_signals_button = QPushButton("", self.panel)
        self.new_signals_button.setObjectName("ToolPill")
        self.new_signals_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_signals_button.hide()
        self.new_signals_button.clicked.connect(self._apply_pending_signals)
        self.panel.add_widget(self.new_signals_button)

        self.content.addWidget(self.panel, 1)

    def _refresh_with_loading(self) -> None:
        """手动点击刷新时显示加载态。"""
        self.refresh(force=True, show_loading=True)

    def refresh_data(self) -> None:
        """兼容旧调用入口，转发至 BasePage.refresh。"""
        self.refresh(force=True)

    def fetch_data(self, client: BackendApiClient) -> dict[str, Any]:
        """后台并发拉取扫盘配置摘要、最近信号流水与 24h 归因统计。"""
        return {
            "config": client.setup_config(),
            "signals": client.signals(limit=_MAX_RENDERED_SIGNALS),
            "perf": client.signals_performance(horizon="24h"),
        }

    def apply_data(self, data: Any) -> None:
        """渲染配置摘要、指标卡与复合行卡片列表。"""
        if not isinstance(data, dict):
            return
        self._apply_config_summary(data.get("config") or {})
        self._apply_perf(data.get("perf") or {})
        raw_signals = data.get("signals")
        incoming_signals = (
            [item for item in raw_signals if isinstance(item, dict)]
            if isinstance(raw_signals, list)
            else []
        )
        old_ids = {str(item.get("signal_id") or "") for item in self._all_signals}
        new_ids = {str(item.get("signal_id") or "") for item in incoming_signals}
        new_count = len([sid for sid in (new_ids - old_ids) if sid])

        bar = (
            self._scroll_area.verticalScrollBar() if shiboken6.isValid(self._scroll_area) else None
        )
        is_browsing_history = (
            bar is not None and bar.maximum() > 0 and bar.value() < bar.maximum() - 40
        ) or self._visible_limit > _SIGNAL_PAGE_SIZE
        if is_browsing_history and self._all_signals:
            if new_count > 0:
                self._pending_signals = incoming_signals
                self.new_signals_button.setText(f"↓ 新增 {new_count} 条信号 · 点击查看最新")
                self.new_signals_button.show()
            return

        self._pending_signals = None
        self.new_signals_button.hide()
        self._all_signals = incoming_signals
        has_new_signal = bool(new_ids - old_ids)
        self._render_cards(scroll_to_bottom=(not self._initial_scroll_done) or has_new_signal)

    def trigger_manual_scan(self) -> None:
        """手动立即触发一次确定性机会扫描并刷新列表。"""
        self.scan_btn.setEnabled(False)
        self.scan_btn.setText("扫描中…")

        def run(client: Any) -> dict[str, Any]:
            return dict(client.scan_signals())

        def done(result: dict[str, Any]) -> None:
            self.scan_btn.setEnabled(True)
            self.scan_btn.setText("立即扫描")
            ok = bool(result.get("ok", True))
            if not ok:
                msg = str(result.get("message") or "扫描未执行")
                self.scan_summary_label.setText(msg)
                self.scan_detail_btn.hide()
                self.scan_bar.show()
                if hasattr(self.context, "theme"):
                    show_toast(self, msg, self.context.theme.tokens, level="warning")
                return
            scanned = int(result.get("scanned") or 0)
            created = int(result.get("signals_created") or 0)
            candidates = int(result.get("candidates") or 0)
            mode = str(result.get("mode") or "shadow")
            msg = (
                f"手动扫描完成（{mode}）：已扫描 {scanned} 个币种，"
                f"新增 {created} 条信号，通过闸门 {candidates} 条"
            )
            self._render_last_scan(
                {
                    **result,
                    "source": "manual",
                    "created_at_ms": int(datetime.now().timestamp() * 1000),
                }
            )
            if hasattr(self.context, "theme"):
                show_toast(self, msg, self.context.theme.tokens, level="success")
            self.refresh(force=True)

        def fail(msg: str) -> None:
            self.scan_btn.setEnabled(True)
            self.scan_btn.setText("立即扫描")
            err = f"手动扫描失败: {msg}"
            self.scan_summary_label.setText(err)
            self.scan_detail_btn.hide()
            self.scan_bar.show()
            if hasattr(self.context, "theme"):
                show_toast(self, err, self.context.theme.tokens, level="error")

        self.context.fetch_async(run, done, fail)

    def _on_search_changed(self, text: str) -> None:
        self._query = text.strip().upper()
        self._visible_limit = _SIGNAL_PAGE_SIZE
        self._render_cards(scroll_to_bottom=True)

    def _on_status_changed(self) -> None:
        self._status = str(current_value(self.status_filter) or "")
        self._visible_limit = _SIGNAL_PAGE_SIZE
        self._render_cards(scroll_to_bottom=True)

    def _apply_pending_signals(self) -> None:
        """应用后台暂存的最新信号并回到底部最新一条。"""
        pending = self._pending_signals
        self._pending_signals = None
        self.new_signals_button.hide()
        if pending is None:
            return
        self._visible_limit = _SIGNAL_PAGE_SIZE
        self._all_signals = pending
        self._render_cards(scroll_to_bottom=True)

    def _on_scroll_value_changed(self, value: int) -> None:
        """向上滚动接近顶部时自动加载更早一批信号。"""
        if self._suppress_auto_load_more:
            return
        bar = (
            self._scroll_area.verticalScrollBar() if shiboken6.isValid(self._scroll_area) else None
        )
        if bar is None or bar.maximum() <= 0:
            return
        if value <= 60 and self._has_more_signals and self._visible_limit < _MAX_RENDERED_SIGNALS:
            self._load_more_signals()

    def _load_more_signals(self) -> None:
        """向上加载更早一批信号记录，单页最多保留 _MAX_RENDERED_SIGNALS 条。"""
        if not self._has_more_signals or self._visible_limit >= _MAX_RENDERED_SIGNALS:
            return
        bar = (
            self._scroll_area.verticalScrollBar() if shiboken6.isValid(self._scroll_area) else None
        )
        old_max = bar.maximum() if bar is not None else 0
        old_val = bar.value() if bar is not None else 0
        self._visible_limit = min(_MAX_RENDERED_SIGNALS, self._visible_limit + _SIGNAL_PAGE_SIZE)
        self._render_cards(scroll_to_bottom=False)
        if bar is not None:
            anchored = False

            def _anchor_scroll(prev_val: int = old_val, prev_max: int = old_max) -> None:
                nonlocal anchored
                if anchored or not shiboken6.isValid(self._scroll_area):
                    return
                self._rows_layout.activate()
                self._list_layout.activate()
                if hasattr(self, "_list_content") and shiboken6.isValid(self._list_content):
                    self._list_content.adjustSize()
                new_max = bar.maximum()
                if new_max <= prev_max:
                    return
                anchored = True
                self._suppress_auto_load_more = True
                try:
                    bar.setValue(prev_val + (new_max - prev_max))
                finally:
                    self._suppress_auto_load_more = False

            def _on_range_changed(_min_v: int, _max_v: int) -> None:
                _anchor_scroll()
                if anchored:
                    with contextlib.suppress(RuntimeError, TypeError):
                        bar.rangeChanged.disconnect(_on_range_changed)

            bar.rangeChanged.connect(_on_range_changed)
            QTimer.singleShot(0, _anchor_scroll)
            QTimer.singleShot(40, _anchor_scroll)
            QTimer.singleShot(120, _anchor_scroll)

    def _apply_config_summary(self, cfg: dict[str, Any]) -> None:
        mode = str(cfg.get("mode") or "shadow").lower()
        mode_text, tone = _MODE_LABELS.get(mode, (mode, "neutral"))
        prof = str(cfg.get("scan_profile") or "swing").lower()
        prof_label = _PROFILE_LABELS.get(prof, prof)
        tfs = "/".join(
            str(cfg.get(k) or d)
            for k, d in (
                ("trend_timeframe", "1d"),
                ("structure_timeframe", "4h"),
                ("trigger_timeframe", "1h"),
            )
        )
        min_score = cfg.get("min_score", 60)
        min_rr = cfg.get("min_rr", 2.0)
        next_ms = cfg.get("next_scan_ms")
        next_text = (
            f" · 下次 {datetime.fromtimestamp(int(next_ms) / 1000).strftime('%H:%M:%S')}"
            if next_ms
            else ""
        )
        self.mode_badge.set_status(f"{mode_text} · {prof_label} ({tfs})", tone)
        self.summary["engine"].set_value(
            f"{prof_label} ({tfs})",
            f"{mode_text} · 分≥{min_score} · RR≥{min_rr}{next_text}",
        )
        last_scan = cfg.get("last_scan")
        if isinstance(last_scan, dict):
            self._render_last_scan(last_scan)

    def _render_last_scan(self, scan: dict[str, Any]) -> None:
        """单行展示最近一次扫盘时间与计数，详细逐币种记录通过按钮弹窗查看。"""
        self._last_scan = dict(scan)
        ts_ms = int(scan.get("created_at_ms") or 0)
        ts_text = (
            datetime.fromtimestamp(ts_ms / 1000).strftime("%Y-%m-%d %H:%M:%S")
            if ts_ms > 0
            else datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        )
        src_text = "手动扫描" if scan.get("source") == "manual" else "定时扫盘"
        scanned = int(scan.get("scanned") or 0)
        created = int(scan.get("signals_created") or 0)
        candidates = int(scan.get("candidates") or 0)
        self.scan_summary_label.setText(
            f"最近{src_text}：{ts_text}（共 {scanned} 个币种 · 新增 {created} · 通过 {candidates}）"
        )
        self.scan_detail_btn.show()
        self.scan_bar.show()

    def _open_last_scan_detail(self) -> None:
        """打开最近一次扫盘的逐币种详细记录弹窗。"""
        if self._last_scan is None:
            return
        ScanDetailDialog(self._last_scan, self).exec()

    def _apply_perf(self, perf: dict[str, Any]) -> None:
        total = int(perf.get("total_evaluated") or 0)
        by_setup = perf.get("by_setup") if isinstance(perf.get("by_setup"), dict) else {}
        setup_parts: list[str] = []
        for name, st in by_setup.items():
            if isinstance(st, dict):
                short = SETUP_LABELS.get(name, name)
                setup_parts.append(
                    f"{short} {float(st.get('win_rate', 0)) * 100:.0f}% / {st.get('avg_simulated_r', 0)}R"
                )
        self.summary["perf"].set_value(
            f"{total} 笔",
            " · ".join(setup_parts) if setup_parts else "等待满 24h 窗口自动回填",
        )
        gate_avg = perf.get("gate_rejected_avg_r")
        veto_avg = perf.get("llm_vetoed_avg_r")
        gate_text = f"{gate_avg}R" if gate_avg is not None else "--"
        veto_text = f"{veto_avg}R" if veto_avg is not None else "--"
        self.summary["filter_eval"].set_value(
            f"{gate_text} / {veto_text}",
            "闸门拦截均值 / LLM 否决均值",
        )

    def _clear_rows(self) -> None:
        while self._rows_layout.count():
            child = self._rows_layout.takeAt(0)
            widget = child.widget() if child is not None else None
            if widget is not None and shiboken6.isValid(widget):
                widget.setParent(None)
                widget.deleteLater()
        self._row_cards.clear()

    def _render_cards(self, *, scroll_to_bottom: bool = False) -> None:
        query = self._query
        status = self._status
        filtered = [
            item
            for item in self._all_signals
            if (
                not status
                or (
                    str(item.get("status") or "") in {"expired", "invalidated"}
                    if status == "expired"
                    else str(item.get("status") or "") == status
                )
            )
            and (
                not query
                or query in str(item.get("symbol") or "").upper()
                or query in str(item.get("setup_type") or "").upper()
                or query in str(item.get("reject_code") or "").upper()
                or query in str(item.get("regime") or "").upper()
                or query in str(item.get("signal_id") or "").upper()
            )
        ]

        passed = sum(
            1
            for item in self._all_signals
            if str(item.get("status") or "")
            in {"candidate", "approved", "pending_entry", "filled", "shadow_logged"}
        )
        rejected = sum(
            1 for item in self._all_signals if str(item.get("status") or "") == "gate_rejected"
        )
        self.summary["signals"].set_value(
            f"{len(self._all_signals)} 条",
            f"通过/影子 {passed} · 闸门拦截 {rejected}",
        )

        filtered.sort(key=lambda item: int(item.get("created_at_ms") or 0))
        visible_limit = min(self._visible_limit, _MAX_RENDERED_SIGNALS)
        visible_items = filtered[-visible_limit:] if filtered else []
        has_more = len(filtered) > len(visible_items)
        self._has_more_signals = has_more
        at_cap = has_more and len(visible_items) >= _MAX_RENDERED_SIGNALS

        signature = repr(
            (
                status,
                query,
                self._selected_id,
                len(filtered),
                visible_limit,
                [
                    (
                        str(item.get("signal_id") or ""),
                        str(item.get("status") or ""),
                        str(item.get("reject_code") or ""),
                    )
                    for item in visible_items
                ],
            )
        )
        if signature == self._render_signature:
            if (scroll_to_bottom or not self._initial_scroll_done) and visible_items:
                self._initial_scroll_done = True
                self._schedule_scroll_to_bottom()
            return
        self._render_signature = signature

        self._clear_rows()
        if not visible_items:
            self.empty_state.show()
            return
        self.empty_state.hide()

        # 顶部控制区：支持按页向上加载更早信号，并限制单页最大渲染条数防卡顿。
        if has_more and not at_cap:
            header_widget = QWidget(self._list_content)
            header_row = QHBoxLayout(header_widget)
            header_row.setContentsMargins(0, 2, 0, 4)
            header_row.addStretch(1)
            load_more_btn = QPushButton(
                f"加载更早信号（还有 {len(filtered) - len(visible_items)} 条）",
                header_widget,
            )
            load_more_btn.setObjectName("Ghost")
            load_more_btn.setProperty("compact", "true")
            load_more_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            load_more_btn.clicked.connect(self._load_more_signals)
            header_row.addWidget(load_more_btn)
            header_row.addStretch(1)
            self._rows_layout.addWidget(header_widget)
        elif at_cap:
            cap_lbl = QLabel(
                f"已达到单页展示上限（{_MAX_RENDERED_SIGNALS} 条），请使用搜索或状态筛选缩小范围",
                self._list_content,
            )
            cap_lbl.setObjectName("FieldHint")
            cap_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._rows_layout.addWidget(cap_lbl)
        elif self._visible_limit > _SIGNAL_PAGE_SIZE and len(filtered) > _SIGNAL_PAGE_SIZE:
            end_lbl = QLabel("已加载全部更早匹配信号", self._list_content)
            end_lbl.setObjectName("FieldHint")
            end_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._rows_layout.addWidget(end_lbl)

        tokens = self.context.theme.tokens
        for item in visible_items:
            sid = str(item.get("signal_id") or "")
            card = SignalRowCard(item, tokens, self.panel)
            card.set_selected(sid == self._selected_id)
            card.selected.connect(self._on_select_card)
            card.detail_requested.connect(self._open_detail_for)
            card.copied.connect(
                lambda code: show_toast(
                    self, f"已复制信号 ID: {code}", self.context.theme.tokens, level="info"
                )
            )
            self._rows_layout.addWidget(card)
            if sid:
                self._row_cards[sid] = card

        if scroll_to_bottom or not self._initial_scroll_done:
            self._initial_scroll_done = True
            self._schedule_scroll_to_bottom()

    def _schedule_scroll_to_bottom(self) -> None:
        """在布局计算完成后延迟把滚动条定位到最底部。"""
        QTimer.singleShot(0, self._scroll_to_bottom)
        QTimer.singleShot(50, self._scroll_to_bottom)

    def _scroll_to_bottom(self) -> None:
        """渲染完成后自动滚动到列表最底部，方便直接看到最新信号。"""
        if not shiboken6.isValid(self._scroll_area):
            return
        self._rows_layout.activate()
        self._list_layout.activate()
        if hasattr(self, "_list_content") and shiboken6.isValid(self._list_content):
            self._list_content.adjustSize()
        bar = self._scroll_area.verticalScrollBar()
        if bar is not None:
            self._suppress_auto_load_more = True
            try:
                bar.setValue(bar.maximum())
            finally:
                self._suppress_auto_load_more = False

    def _on_select_card(self, signal_id: str) -> None:
        self._selected_id = signal_id
        for sid, card in self._row_cards.items():
            if shiboken6.isValid(card):
                card.set_selected(sid == signal_id)

    def _open_detail_for(self, signal_id: str) -> None:
        self._on_select_card(signal_id)
        item = next(
            (row for row in self._all_signals if str(row.get("signal_id") or "") == signal_id),
            None,
        )
        if item is None:
            return
        SignalDetailDialog(item, self).exec()


__all__ = ["ScanDetailDialog", "SignalDetailDialog", "SignalsPage"]
