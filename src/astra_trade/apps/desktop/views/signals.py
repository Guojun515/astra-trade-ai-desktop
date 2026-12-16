"""桌面端「机会信号」与扫盘风格配置视图。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from astra_trade.apps.desktop.views.base import BasePage

_PROFILE_TIMEFRAMES: dict[str, tuple[str, str, str]] = {
    "intraday": ("4h", "1h", "15m"),
    "swing": ("1d", "4h", "1h"),
    "position": ("1w", "1d", "4h"),
}


class SignalsPage(BasePage):
    """展示候选与被拦截信号流水、12 项闸门明细、形态归因统计与扫盘配置。"""

    def __init__(self, context: Any, parent: QWidget | None = None) -> None:
        """构建机会信号与扫盘配置界面。"""
        super().__init__(
            "机会信号",
            "确定性波段/多周期形态扫描、12 项闸门明细与复盘统计",
            context,
            parent,
        )
        self._signals: list[dict[str, Any]] = []
        root = self.content

        # 1. 顶部扫盘模式与周期预设配置栏。
        cfg_row = QWidget(self)
        cfg_layout = QHBoxLayout(cfg_row)
        cfg_layout.setContentsMargins(0, 0, 0, 0)
        cfg_layout.setSpacing(8)

        cfg_layout.addWidget(QLabel("引擎模式:"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("影子观察 (shadow)", "shadow")
        self.mode_combo.addItem("实盘复核 (live)", "live")
        self.mode_combo.addItem("关闭 (off)", "off")
        cfg_layout.addWidget(self.mode_combo)

        cfg_layout.addWidget(QLabel("扫盘预设:"))
        self.profile_combo = QComboBox()
        self.profile_combo.addItem("波段 (1d/4h/1h)", "swing")
        self.profile_combo.addItem("日内 (4h/1h/15m)", "intraday")
        self.profile_combo.addItem("中长线 (1w/1d/4h)", "position")
        cfg_layout.addWidget(self.profile_combo)

        cfg_layout.addWidget(QLabel("最低分:"))
        self.min_score_spin = QSpinBox()
        self.min_score_spin.setRange(0, 100)
        self.min_score_spin.setValue(60)
        cfg_layout.addWidget(self.min_score_spin)

        cfg_layout.addWidget(QLabel("最低净RR:"))
        self.min_rr_spin = QDoubleSpinBox()
        self.min_rr_spin.setRange(1.0, 10.0)
        self.min_rr_spin.setSingleStep(0.1)
        self.min_rr_spin.setValue(2.0)
        cfg_layout.addWidget(self.min_rr_spin)

        self.save_cfg_btn = QPushButton("保存配置")
        self.save_cfg_btn.clicked.connect(self.save_setup_config)
        cfg_layout.addWidget(self.save_cfg_btn)

        self.refresh_btn = QPushButton("刷新")
        self.refresh_btn.clicked.connect(self.refresh_data)
        cfg_layout.addWidget(self.refresh_btn)
        cfg_layout.addStretch(1)
        root.addWidget(cfg_row)

        # 2. 形态与复核归因统计摘要。
        self.stats_label = QLabel("统计加载中…")
        self.stats_label.setWordWrap(True)
        root.addWidget(self.stats_label)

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
        """拉取配置、信号流水与 24h 归因统计。"""

        def fetch(client: Any) -> dict[str, Any]:
            return {
                "config": client.setup_config(),
                "signals": client.signals(limit=100),
                "perf": client.signals_performance(horizon="24h"),
            }

        def done(data: dict[str, Any]) -> None:
            self._apply_config(data.get("config") or {})
            self._apply_perf(data.get("perf") or {})
            self._apply_signals(data.get("signals") or [])

        self.context.fetch_async(fetch, done, lambda msg: self.stats_label.setText(f"加载失败: {msg}"))

    def save_setup_config(self) -> None:
        """保存机会引擎模式与扫盘预设。"""
        profile = str(self.profile_combo.currentData() or "swing")
        trend_tf, struct_tf, trig_tf = _PROFILE_TIMEFRAMES.get(profile, ("1d", "4h", "1h"))
        payload = {
            "mode": str(self.mode_combo.currentData() or "shadow"),
            "scan_profile": profile,
            "trend_timeframe": trend_tf,
            "structure_timeframe": struct_tf,
            "trigger_timeframe": trig_tf,
            "min_score": int(self.min_score_spin.value()),
            "min_rr": f"{self.min_rr_spin.value():.2f}",
        }
        self.context.fetch_async(
            lambda client: client.update_setup_config(payload),
            lambda res: self._apply_config(res),
            lambda msg: self.stats_label.setText(f"保存失败: {msg}"),
        )

    def _apply_config(self, cfg: dict[str, Any]) -> None:
        mode = str(cfg.get("mode") or "shadow")
        idx = self.mode_combo.findData(mode)
        if idx >= 0:
            self.mode_combo.setCurrentIndex(idx)
        prof = str(cfg.get("scan_profile") or "swing")
        p_idx = self.profile_combo.findData(prof)
        if p_idx >= 0:
            self.profile_combo.setCurrentIndex(p_idx)
        if cfg.get("min_score") is not None:
            self.min_score_spin.setValue(int(cfg["min_score"]))
        if cfg.get("min_rr") is not None:
            self.min_rr_spin.setValue(float(cfg["min_rr"]))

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
