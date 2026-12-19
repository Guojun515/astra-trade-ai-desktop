"""机会信号复合行卡片：浅灰摘要条 + 四列主体（对齐 StrategyRowCard 视觉规范）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication, QMouseEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from astra_trade.apps.desktop.theme.tokens import ThemeTokens
from astra_trade.apps.desktop.viewmodels.formatting import time_text
from astra_trade.apps.desktop.widgets.status_badge import StatusBadge
from astra_trade.apps.desktop.widgets.strategy_row_card import ElidedLabel

_ROW_HEIGHT = 80
_SUMMARY_HEIGHT = 28
_BODY_HEIGHT = 50
_ACTION_WIDTH = 96

REGIME_LABELS: dict[str, str] = {
    "TREND_UP": "上升趋势(TREND_UP)",
    "TREND_DOWN": "下降趋势(TREND_DOWN)",
    "RANGE": "区间震荡(RANGE)",
    "TRANSITION": "过渡观望(TRANSITION)",
}

SETUP_LABELS: dict[str, str] = {
    "trend_pullback": "S1 趋势回调",
    "breakout_retest": "S2 突破回踩",
    "range_reversion": "S3 区间反转",
}

STATUS_LABELS: dict[str, tuple[str, str]] = {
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
    "superseded": ("已被替代", "neutral"),
}


def _short_time(value: Any) -> str:
    try:
        ms = int(value or 0)
    except (TypeError, ValueError):
        return "--"
    if ms <= 0:
        return "--"
    return datetime.fromtimestamp(ms / 1000).strftime("%m-%d %H:%M")


class SignalRowCard(QFrame):
    """一条机会信号的复合行卡片（与 StrategyRowCard 共享样式规范）。"""

    detail_requested = Signal(str)
    selected = Signal(str)
    copied = Signal(str)

    def __init__(
        self,
        item: dict[str, Any],
        tokens: ThemeTokens,
        parent: QWidget | None = None,
    ) -> None:
        """按信号数据创建复合行卡片。"""
        super().__init__(parent)
        self.setObjectName("StrategyRowCard")
        self.setFixedHeight(_ROW_HEIGHT)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setProperty("selected", "false")
        self._item = item
        self._tokens = tokens
        self._signal_id = str(item.get("signal_id") or "")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_summary())
        outer.addWidget(self._build_body(), 1)

    def _build_summary(self) -> QWidget:
        """上层浅灰摘要条：信号编码、市场状态、时间、方向与状态徽章。"""
        bar = QWidget(self)
        bar.setObjectName("StrategySummaryBar")
        bar.setFixedHeight(_SUMMARY_HEIGHT)
        row = QHBoxLayout(bar)
        row.setContentsMargins(14, 0, 14, 0)
        row.setSpacing(8)

        self.code_label = QLabel(self._signal_id or "--", bar)
        self.code_label.setObjectName("Muted")
        self.code_label.setToolTip(self._signal_id)
        row.addWidget(self.code_label)

        self.copy_button = QPushButton("复制", bar)
        self.copy_button.setObjectName("MiniCopy")
        self.copy_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_button.setToolTip("复制信号 ID")
        self.copy_button.clicked.connect(self._copy_code)
        row.addWidget(self.copy_button)

        regime_raw = str(self._item.get("regime") or "TRANSITION")
        self.regime_chip = QLabel(REGIME_LABELS.get(regime_raw, regime_raw), bar)
        self.regime_chip.setObjectName("MiniChip")
        self.regime_chip.setFixedHeight(20)
        row.addWidget(self.regime_chip, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addStretch(1)

        created_at = self._item.get("created_at_ms")
        self.time_label = QLabel(f"发现 {_short_time(created_at)}", bar)
        self.time_label.setObjectName("StrategyRowMeta")
        self.time_label.setToolTip(f"发现时间 {time_text(created_at)}")
        row.addWidget(self.time_label, 0, Qt.AlignmentFlag.AlignVCenter)

        direction = str(self._item.get("direction") or "").lower()
        dir_label = "做多" if direction == "long" else ("做空" if direction == "short" else "--")
        dir_tone = (
            "success" if direction == "long" else ("danger" if direction == "short" else "neutral")
        )
        self.dir_badge = StatusBadge(dir_label, dir_tone, bar)
        row.addWidget(self.dir_badge)

        status_raw = str(self._item.get("status") or "")
        st_label, st_tone = STATUS_LABELS.get(status_raw, (status_raw or "--", "neutral"))
        self.status_badge = StatusBadge(st_label, st_tone, bar, dot=True)
        row.addWidget(self.status_badge)
        return bar

    def _build_body(self) -> QWidget:
        """下层白色四列主体：币种形态、入场区间、止损目标、详情按钮。"""
        body = QWidget(self)
        body.setObjectName("StrategyRowBody")
        body.setFixedHeight(_BODY_HEIGHT)
        row = QHBoxLayout(body)
        row.setContentsMargins(14, 4, 14, 4)
        row.setSpacing(18)

        row.addWidget(self._build_identity(), 3)
        row.addWidget(self._build_entry(), 3)
        row.addWidget(self._build_targets(), 3)
        row.addWidget(self._build_actions(), 0)
        return body

    def _build_identity(self) -> QWidget:
        box = QWidget(self)
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(1)
        symbol = str(self._item.get("symbol") or "--")
        setup_raw = str(self._item.get("setup_type") or "")
        setup_text = SETUP_LABELS.get(setup_raw, setup_raw or "--")
        name = ElidedLabel(f"{symbol} · {setup_text}", box)
        name.setObjectName("StrategyRowName")
        score = self._item.get("score")
        reject_code = str(self._item.get("reject_code") or "")
        rr_text = f"净RR {self._item.get('rr_t1', '--')}R"
        tail = f"拒绝: {reject_code}" if reject_code else rr_text
        meta = ElidedLabel(f"评分 {score if score is not None else '--'} 分 · {tail}", box)
        meta.setObjectName("StrategyRowMeta")
        column.addWidget(name)
        column.addWidget(meta)
        return box

    def _build_entry(self) -> QWidget:
        box = QWidget(self)
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(1)
        entry = self._item.get("suggested_entry") or "--"
        low = self._item.get("entry_low") or "--"
        high = self._item.get("entry_high") or "--"
        top = ElidedLabel(f"建议入场 {entry}", box)
        top.setObjectName("StrategyRowBudget")
        sub = ElidedLabel(f"回踩区间 [{low}, {high}]", box)
        sub.setObjectName("StrategyRowMeta")
        column.addWidget(top)
        column.addWidget(sub)
        return box

    def _build_targets(self) -> QWidget:
        box = QWidget(self)
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(1)
        stop = self._item.get("stop_price") or "--"
        t1 = self._item.get("target1") or "--"
        t2 = self._item.get("target2")
        top = ElidedLabel(f"止损 {stop} · T1 {t1}", box)
        top.setObjectName("StrategyRowBudget")
        sub_text = f"T2 {t2}" if t2 else f"净盈亏比 {self._item.get('rr_t1', '--')}R"
        checks = self._item.get("gate") or self._item.get("gate_checks")
        if isinstance(checks, list) and checks:
            passed = sum(1 for c in checks if isinstance(c, dict) and c.get("passed"))
            sub_text = f"{sub_text} · 闸门 {passed}/{len(checks)}"
        sub = ElidedLabel(sub_text, box)
        sub.setObjectName("StrategyRowMeta")
        column.addWidget(top)
        column.addWidget(sub)
        return box

    def _build_actions(self) -> QWidget:
        box = QWidget(self)
        box.setFixedWidth(_ACTION_WIDTH)
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addStretch(1)
        btn = QPushButton("闸门详情", box)
        btn.setObjectName("InlineAction")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(lambda: self.detail_requested.emit(self._signal_id))
        row.addWidget(btn)
        return box

    def _copy_code(self) -> None:
        if self._signal_id:
            QGuiApplication.clipboard().setText(self._signal_id)
            self.copied.emit(self._signal_id)

    def set_selected(self, value: bool) -> None:
        """切换选中态边框高亮。"""
        self.setProperty("selected", "true" if value else "false")
        style = self.style()
        if style is not None:
            style.unpolish(self)
            style.polish(self)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """单击整行高亮选中。"""
        if event.button() == Qt.MouseButton.LeftButton:
            self.selected.emit(self._signal_id)
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        """双击整行打开 12 项闸门详情弹窗。"""
        if event.button() == Qt.MouseButton.LeftButton:
            self.detail_requested.emit(self._signal_id)
        super().mouseDoubleClickEvent(event)


__all__ = ["REGIME_LABELS", "SETUP_LABELS", "STATUS_LABELS", "SignalRowCard"]
