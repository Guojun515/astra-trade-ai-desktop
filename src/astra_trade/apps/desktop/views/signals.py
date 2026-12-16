"""桌面端「机会信号」记录与复盘看板（对齐策略管理页面视觉与表格规范）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QWidget,
)

from astra_trade.apps.desktop.services.api_client import SupervisorApiClient
from astra_trade.apps.desktop.theme.icons import make_icon
from astra_trade.apps.desktop.viewmodels.context import DesktopContext
from astra_trade.apps.desktop.views.base import BasePage
from astra_trade.apps.desktop.widgets.combo import ComboBox, current_value
from astra_trade.apps.desktop.widgets.data_table import Column, DataTable
from astra_trade.apps.desktop.widgets.loading import LoadingButton
from astra_trade.apps.desktop.widgets.panel import Panel
from astra_trade.apps.desktop.widgets.status_badge import StatusBadge
from astra_trade.apps.desktop.widgets.summary_card import SummaryCard
from astra_trade.apps.desktop.widgets.toast import show_toast

_REGIME_LABELS: dict[str, str] = {
    "TREND_UP": "上升趋势(TREND_UP)",
    "TREND_DOWN": "下降趋势(TREND_DOWN)",
    "RANGE": "区间震荡(RANGE)",
    "TRANSITION": "过渡观望(TRANSITION)",
}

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

_SETUP_LABELS: dict[str, str] = {
    "trend_pullback": "S1 趋势回调",
    "breakout_retest": "S2 突破回踩",
    "range_reversion": "S3 区间反转",
}

_STATUS_LABELS: dict[str, tuple[str, str]] = {
    "shadow_logged": ("影子记录", "info"),
    "candidate": ("待复核", "info"),
    "gate_rejected": ("闸门拦截", "warning"),
    "vetoed": ("LLM 否决", "warning"),
    "approved": ("已批准", "success"),
    "pending_entry": ("限价挂单中", "info"),
    "filled": ("已成交", "success"),
    "expired": ("已过期", "neutral"),
    "invalidated": ("已失效", "neutral"),
    "closed": ("已平仓", "neutral"),
}


def _format_scan_item(item: dict[str, Any]) -> str:
    """将单币种扫描结果格式化为可读文本。"""
    symbol = str(item.get("symbol") or "-")
    regime_raw = str(item.get("regime") or "TRANSITION")
    regime = _REGIME_LABELS.get(regime_raw, regime_raw)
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


def _badge_cell(text: str, tone: str, parent: QWidget) -> QWidget:
    """构造表格单元格内居左对齐的状态徽章容器。"""
    holder = QWidget(parent)
    layout = QHBoxLayout(holder)
    layout.setContentsMargins(6, 0, 6, 0)
    layout.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    layout.addWidget(StatusBadge(text, tone, holder))
    return holder


class SignalsPage(BasePage):
    """纯记录与复盘视图：对齐策略管理页面的汇总卡、卡片面板与 DataTable 规范。"""

    def __init__(self, context: DesktopContext, parent: QWidget | None = None) -> None:
        """构建机会信号记录与复盘看板。"""
        super().__init__(
            "机会信号",
            "查看确定性结构扫描记录、12 项硬闸门逐项明细与 24h 复盘归因统计；扫盘参数在「Agent 配置」修改。",
            context,
            parent,
        )
        tokens = context.theme.tokens
        self._all_signals: list[dict[str, Any]] = []
        self._visible_signals: list[dict[str, Any]] = []
        self._query = ""

        # 页头操作区（与策略管理页面一致）。
        self.mode_badge = StatusBadge("引擎加载中…", "neutral", self, dot=True)
        self.goto_config_btn = QPushButton("去配置", self)
        self.goto_config_btn.setObjectName("Ghost")
        self.goto_config_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.goto_config_btn.clicked.connect(lambda: self.navigation_requested.emit("agent_config"))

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

        self.add_header_action(self.mode_badge)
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

        # 2. 主表格卡片：信号流水（搜索框 + 状态筛选置于 Panel 标题栏右侧）。
        self.panel = Panel(
            "信号流水",
            "按时间倒序展示结构扫描记录，点击行查看 12 项硬闸门逐项明细",
            self,
            spacing=8,
            header_gap=8,
        )
        self.search = QLineEdit(self.panel)
        self.search.setPlaceholderText("搜索币种 / 形态 / 拒绝码")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(210)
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
        self.status_filter.addItem("已过期/失效 (expired)", "expired")
        self.status_filter.currentIndexChanged.connect(self._on_status_changed)

        self.panel.add_header_action(self.search)
        self.panel.add_header_action(self.status_filter)

        self.scan_summary_label = QLabel("", self.panel)
        self.scan_summary_label.setObjectName("Muted")
        self.scan_summary_label.setWordWrap(True)
        self.scan_summary_label.hide()
        self.panel.add_widget(self.scan_summary_label)

        self.table = DataTable(
            [
                Column("时间", resize=QHeaderView.ResizeMode.Fixed, width=106),
                Column("币种", resize=QHeaderView.ResizeMode.Fixed, width=104),
                Column("形态", resize=QHeaderView.ResizeMode.Fixed, width=116),
                Column("方向", resize=QHeaderView.ResizeMode.Fixed, width=76),
                Column("状态", resize=QHeaderView.ResizeMode.Fixed, width=106),
                Column("市场状态", resize=QHeaderView.ResizeMode.Fixed, width=112),
                Column("评分", resize=QHeaderView.ResizeMode.Fixed, width=66),
                Column("建议入场", resize=QHeaderView.ResizeMode.Stretch),
                Column("止损 / T1", resize=QHeaderView.ResizeMode.Stretch),
                Column("净RR / 拒绝码", resize=QHeaderView.ResizeMode.Stretch),
            ],
            self.panel,
            sortable=False,
            row_height=38,
        )
        self.table.set_empty_state(
            "暂无机会信号",
            "等待 K 线收盘自动扫盘，或点击「立即扫描」手动检查当前结构",
            action_text="立即扫描",
            action=self.trigger_manual_scan,
        )
        self.table.itemSelectionChanged.connect(self._on_row_selected)
        self.panel.add_widget(self.table, 1)
        self.content.addWidget(self.panel, 3)

        # 3. 底部详情卡片：12 项闸门明细与命中理由。
        self.detail_panel = Panel(
            "信号明细与 12 项硬闸门",
            "选中上方信号行查看逐项闸门检查结果、打分拆解与命中理由",
            self,
            spacing=6,
            header_gap=6,
        )
        self.detail_box = QPlainTextEdit(self.detail_panel)
        self.detail_box.setReadOnly(True)
        self.detail_box.setPlaceholderText(
            "点击上方信号行查看 12 项硬闸门逐项明细、打分拆解与命中理由；手动扫描后也会在此显示逐币种状态…"
        )
        self.detail_panel.add_widget(self.detail_box, 1)
        self.content.addWidget(self.detail_panel, 2)

    def _refresh_with_loading(self) -> None:
        """手动点击刷新时显示加载态。"""
        self.refresh(force=True, show_loading=True)

    def refresh_data(self) -> None:
        """兼容旧调用入口，转发至 BasePage.refresh。"""
        self.refresh(force=True)

    def fetch_data(self, client: SupervisorApiClient) -> dict[str, Any]:
        """后台并发拉取扫盘配置摘要、信号流水与 24h 归因统计。"""
        selected_status = str(current_value(self.status_filter) or "") or None
        return {
            "config": client.setup_config(),
            "signals": client.signals(status=selected_status, limit=100),
            "perf": client.signals_performance(horizon="24h"),
        }

    def apply_data(self, data: Any) -> None:
        """渲染配置摘要、指标卡与信号表格。"""
        if not isinstance(data, dict):
            return
        self._apply_config_summary(data.get("config") or {})
        self._apply_perf(data.get("perf") or {})
        raw_signals = data.get("signals")
        self._all_signals = (
            [item for item in raw_signals if isinstance(item, dict)]
            if isinstance(raw_signals, list)
            else []
        )
        self._render_table()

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
                self.scan_summary_label.show()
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
            raw_items = result.get("items")
            items = (
                [it for it in raw_items if isinstance(it, dict)]
                if isinstance(raw_items, list)
                else []
            )
            now_text = datetime.now().strftime("%H:%M:%S")
            if items:
                formatted = [_format_scan_item(it) for it in items]
                self.scan_summary_label.setText(
                    f"最近扫描 [{now_text}]： " + "  |  ".join(formatted)
                )
                self.scan_summary_label.show()
                if not self.table.selectedItems():
                    lines = [f"[{now_text}] {msg}", ""]
                    lines.extend(f"- {line}" for line in formatted)
                    self.detail_box.setPlainText("\n".join(lines))
            else:
                self.scan_summary_label.setText(f"最近扫描 [{now_text}]：{msg}")
                self.scan_summary_label.show()
            if hasattr(self.context, "theme"):
                show_toast(self, msg, self.context.theme.tokens, level="success")
            self.refresh(force=True)

        def fail(msg: str) -> None:
            self.scan_btn.setEnabled(True)
            self.scan_btn.setText("立即扫描")
            err = f"手动扫描失败: {msg}"
            self.scan_summary_label.setText(err)
            self.scan_summary_label.show()
            if hasattr(self.context, "theme"):
                show_toast(self, err, self.context.theme.tokens, level="error")

        self.context.fetch_async(run, done, fail)

    def _on_search_changed(self, text: str) -> None:
        self._query = text.strip().upper()
        self._render_table()

    def _on_status_changed(self) -> None:
        self.refresh(force=True)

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
        self.mode_badge.set_status(f"{mode_text} · {prof_label} ({tfs})", tone)
        self.summary["engine"].set_value(
            f"{prof_label} ({tfs})",
            f"{mode_text} · 评分≥{min_score} · 净RR≥{min_rr}",
        )

    def _apply_perf(self, perf: dict[str, Any]) -> None:
        total = int(perf.get("total_evaluated") or 0)
        by_setup = perf.get("by_setup") if isinstance(perf.get("by_setup"), dict) else {}
        setup_parts: list[str] = []
        for name, st in by_setup.items():
            if isinstance(st, dict):
                short = _SETUP_LABELS.get(name, name)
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

    def _render_table(self) -> None:
        query = self._query
        filtered = [
            item
            for item in self._all_signals
            if not query
            or query in str(item.get("symbol") or "").upper()
            or query in str(item.get("setup_type") or "").upper()
            or query in str(item.get("reject_code") or "").upper()
            or query in str(item.get("regime") or "").upper()
        ]
        self._visible_signals = filtered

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

        rows: list[list[str]] = []
        for item in filtered:
            ts_ms = int(item.get("created_at_ms") or 0)
            ts_text = datetime.fromtimestamp(ts_ms / 1000).strftime("%m-%d %H:%M") if ts_ms else "-"
            setup_raw = str(item.get("setup_type") or "")
            setup_text = _SETUP_LABELS.get(setup_raw, setup_raw)
            direction = str(item.get("direction") or "").lower()
            dir_text = "做多" if direction == "long" else ("做空" if direction == "short" else "-")
            status_raw = str(item.get("status") or "")
            status_text = _STATUS_LABELS.get(status_raw, (status_raw, "neutral"))[0]
            rr_or_rej = str(item.get("reject_code") or f"{item.get('rr_t1', '')}R")
            rows.append(
                [
                    ts_text,
                    str(item.get("symbol") or ""),
                    setup_text,
                    dir_text,
                    status_text,
                    str(item.get("regime") or ""),
                    str(item.get("score") or ""),
                    str(item.get("suggested_entry") or ""),
                    f"{item.get('stop_price', '')} / {item.get('target1', '')}",
                    rr_or_rej,
                ]
            )
        self.table.set_rows(rows)

        for idx, item in enumerate(filtered):
            direction = str(item.get("direction") or "").lower()
            dir_label = "做多" if direction == "long" else ("做空" if direction == "short" else "-")
            dir_tone = (
                "success" if direction == "long" else ("danger" if direction == "short" else "neutral")
            )
            self.table.set_cell_widget(
                idx, 3, _badge_cell(dir_label, dir_tone, self.table), text=dir_label
            )

            status_raw = str(item.get("status") or "")
            st_label, st_tone = _STATUS_LABELS.get(status_raw, (status_raw, "neutral"))
            self.table.set_cell_widget(
                idx, 4, _badge_cell(st_label, st_tone, self.table), text=st_label
            )

    def _on_row_selected(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        idx = rows[0].row()
        if idx < 0 or idx >= len(self._visible_signals):
            return
        item = self._visible_signals[idx]
        lines = [
            f"信号 ID: {item.get('signal_id')}  |  {item.get('symbol')}  "
            f"{item.get('setup_type')} ({item.get('direction')})  状态={item.get('status')}",
            f"入场区间: [{item.get('entry_low')}, {item.get('entry_high')}]  "
            f"建议入场: {item.get('suggested_entry')}  止损: {item.get('stop_price')}  "
            f"T1: {item.get('target1')}  T2: {item.get('target2')}  净RR: {item.get('rr_t1')}",
            f"形态理由: {', '.join(item.get('reasons') or [])}",
            f"打分拆解: {item.get('score_breakdown')}",
            "",
            "--- 12 项硬闸门逐项明细 ---",
        ]
        for chk in item.get("gate_checks") or []:
            mark = "✅" if chk.get("passed") else "❌"
            lines.append(f"{mark} {chk.get('name')}: {chk.get('detail')}")
        self.detail_box.setPlainText("\n".join(lines))


__all__ = ["SignalsPage"]
