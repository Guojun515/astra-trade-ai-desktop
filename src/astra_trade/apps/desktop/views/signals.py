"""桌面端「机会信号」记录与复盘看板（配置项统一归口至「Agent 配置」）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from astra_trade.apps.desktop.views.base import BasePage
from astra_trade.apps.desktop.widgets.toast import show_toast

_REGIME_LABELS: dict[str, str] = {
    "TREND_UP": "上升趋势(TREND_UP)",
    "TREND_DOWN": "下降趋势(TREND_DOWN)",
    "RANGE": "区间震荡(RANGE)",
    "TRANSITION": "过渡观望(TRANSITION)",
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


class SignalsPage(BasePage):
    """纯记录与复盘视图：展示信号流水、12 项硬闸门明细与 24h 形态归因统计。"""

    def __init__(self, context: Any, parent: QWidget | None = None) -> None:
        """构建机会信号记录与复盘看板。"""
        super().__init__(
            "机会信号",
            "查看确定性结构扫描记录、12 项硬闸门逐项明细与 24h 复盘归因统计",
            context,
            parent,
        )
        self._signals: list[dict[str, Any]] = []
        root = self.content

        # 1. 顶部只读状态条 + 筛选 + 跳转「Agent 配置」按钮。
        bar = QWidget(self)
        bar_layout = QHBoxLayout(bar)
        bar_layout.setContentsMargins(0, 0, 0, 0)
        bar_layout.setSpacing(8)

        self.mode_badge = QLabel("引擎状态: 加载中…", bar)
        bar_layout.addWidget(self.mode_badge)

        self.goto_config_btn = QPushButton("去配置", bar)
        self.goto_config_btn.setObjectName("Ghost")
        self.goto_config_btn.clicked.connect(lambda: self.navigation_requested.emit("agent_config"))
        bar_layout.addWidget(self.goto_config_btn)

        bar_layout.addStretch(1)

        bar_layout.addWidget(QLabel("状态筛选:", bar))
        self.status_filter = QComboBox(bar)
        self.status_filter.addItem("全部状态", "")
        self.status_filter.addItem("影子记录 (shadow_logged)", "shadow_logged")
        self.status_filter.addItem("待复核 (candidate)", "candidate")
        self.status_filter.addItem("闸门拦截 (gate_rejected)", "gate_rejected")
        self.status_filter.addItem("LLM 否决 (vetoed)", "vetoed")
        self.status_filter.addItem("限价挂单中 (pending_entry)", "pending_entry")
        self.status_filter.addItem("已成交 (filled)", "filled")
        self.status_filter.addItem("已过期/失效 (expired)", "expired")
        self.status_filter.currentIndexChanged.connect(self.refresh_data)
        bar_layout.addWidget(self.status_filter)

        self.scan_btn = QPushButton("立即扫描", bar)
        self.scan_btn.setObjectName("Primary")
        self.scan_btn.clicked.connect(self.trigger_manual_scan)
        bar_layout.addWidget(self.scan_btn)

        self.refresh_btn = QPushButton("刷新", bar)
        self.refresh_btn.clicked.connect(self.refresh_data)
        bar_layout.addWidget(self.refresh_btn)
        root.addWidget(bar)

        # 2. 形态与复核归因统计摘要 + 最近一次手动扫描逐币种结果。
        self.stats_label = QLabel("统计加载中…", self)
        self.stats_label.setWordWrap(True)
        root.addWidget(self.stats_label)

        self.scan_summary_label = QLabel("", self)
        self.scan_summary_label.setObjectName("Muted")
        self.scan_summary_label.setWordWrap(True)
        self.scan_summary_label.hide()
        root.addWidget(self.scan_summary_label)

        # 3. 信号流水表。
        self.table = QTableWidget(0, 10, self)
        self.table.setHorizontalHeaderLabels(
            [
                "时间",
                "币种",
                "形态",
                "方向",
                "状态",
                "Regime",
                "评分",
                "建议入场",
                "止损 / T1",
                "净RR / 拒绝码",
            ]
        )
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.itemSelectionChanged.connect(self._on_row_selected)
        root.addWidget(self.table, stretch=3)

        # 4. 选中信号的 12 项闸门明细与理由。
        self.detail_box = QPlainTextEdit(self)
        self.detail_box.setReadOnly(True)
        self.detail_box.setPlaceholderText("点击上方信号行查看 12 项硬闸门逐项明细、打分拆解与命中理由…")
        root.addWidget(self.detail_box, stretch=2)

    def refresh_data(self) -> None:
        """拉取只读配置摘要、信号流水与 24h 归因统计。"""
        selected_status = str(self.status_filter.currentData() or "") or None

        def fetch(client: Any) -> dict[str, Any]:
            return {
                "config": client.setup_config(),
                "signals": client.signals(status=selected_status, limit=100),
                "perf": client.signals_performance(horizon="24h"),
            }

        def done(data: dict[str, Any]) -> None:
            self._apply_status_badge(data.get("config") or {})
            self._apply_perf(data.get("perf") or {})
            self._apply_signals(data.get("signals") or [])

        self.context.fetch_async(
            fetch, done, lambda msg: self.stats_label.setText(f"加载失败: {msg}")
        )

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
                self.stats_label.setText(msg)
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
            items = [it for it in raw_items if isinstance(it, dict)] if isinstance(raw_items, list) else []
            now_text = datetime.now().strftime("%H:%M:%S")
            if items:
                formatted = [_format_scan_item(it) for it in items]
                self.scan_summary_label.setText(f"最近扫描 [{now_text}]： " + "  |  ".join(formatted))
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
            self.refresh_data()

        def fail(msg: str) -> None:
            self.scan_btn.setEnabled(True)
            self.scan_btn.setText("立即扫描")
            err = f"手动扫描失败: {msg}"
            self.stats_label.setText(err)
            if hasattr(self.context, "theme"):
                show_toast(self, err, self.context.theme.tokens, level="error")

        self.context.fetch_async(run, done, fail)

    def _apply_status_badge(self, cfg: dict[str, Any]) -> None:
        mode = str(cfg.get("mode") or "shadow")
        prof = str(cfg.get("scan_profile") or "swing")
        tfs = "/".join(
            str(cfg.get(k) or d)
            for k, d in (
                ("trend_timeframe", "1d"),
                ("structure_timeframe", "4h"),
                ("trigger_timeframe", "1h"),
            )
        )
        self.mode_badge.setText(f"当前模式: {mode}  |  扫盘预设: {prof} ({tfs})")

    def _apply_perf(self, perf: dict[str, Any]) -> None:
        total = int(perf.get("total_evaluated") or 0)
        veto_avg = perf.get("llm_vetoed_avg_r")
        gate_avg = perf.get("gate_rejected_avg_r")
        parts = [f"24h 已评估样本: {total}"]
        for name, st in (perf.get("by_setup") or {}).items():
            parts.append(
                f"{name}: 胜率 {float(st.get('win_rate', 0)) * 100:.1f}% / 均值 {st.get('avg_simulated_r', 0)}R"
            )
        if veto_avg is not None:
            parts.append(f"LLM 否决均值: {veto_avg}R")
        if gate_avg is not None:
            parts.append(f"闸门拦截均值: {gate_avg}R")
        self.stats_label.setText("  |  ".join(parts))

    def _apply_signals(self, rows: list[dict[str, Any]]) -> None:
        self._signals = list(rows)
        self.table.setRowCount(len(rows))
        for r, item in enumerate(rows):
            ts_ms = int(item.get("created_at_ms") or 0)
            ts_text = datetime.fromtimestamp(ts_ms / 1000).strftime("%m-%d %H:%M") if ts_ms else "-"
            rr_or_rej = str(item.get("reject_code") or f"{item.get('rr_t1', '')}R")
            cells = [
                ts_text,
                str(item.get("symbol") or ""),
                str(item.get("setup_type") or ""),
                str(item.get("direction") or ""),
                str(item.get("status") or ""),
                str(item.get("regime") or ""),
                str(item.get("score") or 0),
                str(item.get("suggested_entry") or ""),
                f"{item.get('stop_price', '')} / {item.get('target1', '')}",
                rr_or_rej,
            ]
            for c, text in enumerate(cells):
                self.table.setItem(r, c, QTableWidgetItem(text))

    def _on_row_selected(self) -> None:
        row = self.table.currentRow()
        if not (0 <= row < len(self._signals)):
            return
        sig = self._signals[row]
        lines = [
            f"信号 ID: {sig.get('signal_id')}  |  {sig.get('symbol')} {sig.get('setup_type')} ({sig.get('direction')})",
            f"状态: {sig.get('status')}  |  Regime: {sig.get('regime')}  |  评分: {sig.get('score')}  |  因子版本: {sig.get('feature_set')}",
            "命中理由:",
            *[f"  - {r}" for r in (sig.get("reasons") or [])],
            "12 项硬闸门明细:",
        ]
        for chk in sig.get("gate") or []:
            mark = "PASS" if chk.get("passed") else "FAIL"
            lines.append(
                f"  [{mark}] {chk.get('code')}: 实际={chk.get('actual')} 阈值={chk.get('threshold')} ({chk.get('message')})"
            )
        self.detail_box.setPlainText("\n".join(lines))


__all__ = ["SignalsPage"]
