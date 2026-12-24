"""策略列表复合行：浅灰摘要条 + 四列主体。"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication, QMouseEvent, QPainter, QPaintEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from astra_trade.desktop.components.common.status_badge import StatusBadge
from astra_trade.desktop.styles.tokens import ThemeTokens
from astra_trade.desktop.utils.formatting import decimal_text, time_text
from astra_trade.desktop.utils.labels import (
    AGENT_ACTION,
    DIRECTION,
    STRATEGY_MODE,
    STRATEGY_SOURCE,
    STRATEGY_STATUS,
    code_label,
)

_ROW_HEIGHT = 80
_SUMMARY_HEIGHT = 28
_BODY_HEIGHT = 50
_ACTION_WIDTH = 170
# 仅正常活跃状态允许平仓；草稿、异常、停止中、已停止/已过期等非正常状态不提供平仓入口。
_CLOSABLE_STATUSES = frozenset({"running", "starting", "pending_entry", "paused"})
_HEALTH_LABELS = {"healthy": "引擎健康", "error": "引擎异常", "unavailable": "引擎未加载"}
_OCCUPIED_PREFIX = {
    "position": "实际占用",
    "plan": "计划占用",
    "config": "预占",
    "none": "占用",
}


class ElidedLabel(QLabel):
    """超长文本以省略号绘制，悬停显示全文。"""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        """创建省略标签。"""
        super().__init__(text, parent)
        self._full_text = text
        self.setToolTip(text)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def setText(self, text: str) -> None:
        """更新全文与悬停提示。"""
        self._full_text = text
        self.setToolTip(text)
        super().setText(text)

    def paintEvent(self, event: QPaintEvent) -> None:
        """按当前宽度绘制省略文本。"""
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        text = self.fontMetrics().elidedText(
            self._full_text, Qt.TextElideMode.ElideRight, max(1, self.width())
        )
        painter.drawText(
            self.rect(),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            text,
        )


class StrategyRowCard(QFrame):
    """一条策略的复合行卡片。"""

    action_triggered = Signal(str)
    selected = Signal(str)
    copied = Signal(str)

    def __init__(
        self,
        item: dict[str, Any],
        tokens: ThemeTokens,
        parent: QWidget | None = None,
    ) -> None:
        """按策略数据创建卡片。"""
        super().__init__(parent)
        self.setObjectName("StrategyRowCard")
        self.setFixedHeight(_ROW_HEIGHT)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setProperty("selected", "false")
        self._item = item
        self._tokens = tokens
        self._strategy_id = str(item.get("strategy_id") or "")
        self.actions: dict[str, QPushButton] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_summary())
        outer.addWidget(self._build_body(), 1)

    # ------------------------------------------------------------------ 上层
    def _build_summary(self) -> QWidget:
        """浅灰摘要条：编码、来源、状态与引擎健康。"""
        bar = QWidget(self)
        bar.setObjectName("StrategySummaryBar")
        bar.setFixedHeight(_SUMMARY_HEIGHT)
        row = QHBoxLayout(bar)
        row.setContentsMargins(14, 0, 14, 0)
        row.setSpacing(8)

        self.code_label = QLabel(self._strategy_id or "--", bar)
        self.code_label.setObjectName("Muted")
        self.code_label.setToolTip(self._strategy_id)
        row.addWidget(self.code_label)

        self.copy_button = QPushButton("复制", bar)
        self.copy_button.setObjectName("MiniCopy")
        self.copy_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_button.setToolTip("复制完整策略编码")
        self.copy_button.clicked.connect(self._copy_code)
        row.addWidget(self.copy_button)

        source = str(self._item.get("source") or "MANUAL")
        self.source_chip = QLabel(f"来源: {code_label(STRATEGY_SOURCE, source)}", bar)
        self.source_chip.setObjectName("MiniChip")
        # 固定高度并垂直居中，避免边框贴到卡片上下边。
        self.source_chip.setFixedHeight(20)
        row.addWidget(self.source_chip, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addStretch(1)

        # 创建时间与编码同排，精确到分钟；悬停看创建/更新时间。
        created_at = self._item.get("created_at_ms")
        self.time_label = QLabel(f"创建 {_short_time(created_at)}", bar)
        self.time_label.setObjectName("StrategyRowMeta")
        self.time_label.setToolTip(
            f"创建 {time_text(created_at)} · 更新 {time_text(self._item.get('updated_at_ms'))}"
        )
        self.time_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.time_label.setFixedWidth(116)
        row.addWidget(self.time_label, 0, Qt.AlignmentFlag.AlignVCenter)

        dir_info = _strategy_direction(self._item)
        if dir_info is not None:
            dir_label, dir_tone = dir_info
            self.dir_badge = StatusBadge(dir_label, dir_tone, bar)
            self.dir_badge.setFixedWidth(58)
            self.dir_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            row.addWidget(self.dir_badge)
        else:
            self.dir_badge = StatusBadge("--", "neutral", bar)
            self.dir_badge.setFixedWidth(58)
            self.dir_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.dir_badge.hide()

        status = str(self._item.get("status") or "")
        status_label, status_tone = STRATEGY_STATUS.get(status, (status or "--", "neutral"))
        self.status_badge = StatusBadge(status_label, status_tone, bar, dot=True)
        self.status_badge.setFixedWidth(100)
        self.status_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(self.status_badge)

        health = str(self._item.get("health") or "")
        health_label = _HEALTH_LABELS.get(health, health or "引擎未知")
        health_tone = {"healthy": "success", "error": "danger", "unavailable": "warning"}.get(
            health, "neutral"
        )
        self.health_badge = StatusBadge(health_label, health_tone, bar)
        self.health_badge.setFixedWidth(78)
        self.health_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(self.health_badge)
        return bar

    # ------------------------------------------------------------------ 下层
    def _build_body(self) -> QWidget:
        """白色主体：策略、AI 决策、名义占用与操作。"""
        body = QWidget(self)
        body.setObjectName("StrategyRowBody")
        body.setFixedHeight(_BODY_HEIGHT)
        row = QHBoxLayout(body)
        row.setContentsMargins(14, 4, 14, 4)
        row.setSpacing(18)

        row.addWidget(self._build_identity(), 3)
        row.addWidget(self._build_decision(), 2)
        row.addWidget(self._build_exposure(), 3)
        row.addWidget(self._build_actions(), 0)
        return body

    def _build_identity(self) -> QWidget:
        """策略名称、交易对与模式。"""
        box = QWidget(self)
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(1)
        self.name_label = ElidedLabel(str(self._item.get("name") or "--"), box)
        self.name_label.setObjectName("StrategyRowName")
        self.meta_label = QLabel(
            f"{self._item.get('symbol') or '--'} · "
            f"{code_label(STRATEGY_MODE, self._item.get('mode'))}",
            box,
        )
        self.meta_label.setObjectName("StrategyRowMeta")
        column.addWidget(self.name_label)
        column.addWidget(self.meta_label)
        return box

    def _build_decision(self) -> QWidget:
        """最近一次 AI 决策摘要。"""
        box = QWidget(self)
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(1)
        decision = self._item.get("ai_decision")
        status = str(self._item.get("status") or "")
        text, trend, confidence = _decision_text(decision, strategy_status=status)
        self.decision_label = QLabel(text, box)
        self.decision_label.setObjectName("StrategyRowDecision")
        self.decision_label.setProperty("trend", trend)
        if (
            status in {"stopped", "expired"}
            and isinstance(decision, dict)
            and str(decision.get("action") or "") == "hold"
        ):
            self.decision_label.setToolTip(f"策略已结束；末次 AI 决策为“持有”（{confidence}）")
        self.confidence_label = QLabel(confidence, box)
        self.confidence_label.setObjectName("StrategyRowMeta")
        column.addWidget(self.decision_label)
        column.addWidget(self.confidence_label)
        return box

    def _build_exposure(self) -> QWidget:
        """名义占用、止损与止盈监控状态。"""
        box = QWidget(self)
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)
        occupied = decimal_text(self._item.get("occupied_notional"))
        source = str(self._item.get("occupied_source") or "none")
        prefix = _OCCUPIED_PREFIX.get(source, "占用")
        self.occupied_label = QLabel(f"{prefix} {occupied} USDT", box)
        self.occupied_label.setObjectName("StrategyRowBudget")
        tooltip = [
            f"名义占用 {occupied} USDT",
            f"预算 {decimal_text(self._item.get('budget'))} USDT",
        ]
        limit = decimal_text(self._item.get("risk_position_limit"))
        if limit != "--":
            tooltip.append(f"单币种上限 {limit} USDT")
        self.occupied_label.setToolTip("\n".join(tooltip))
        column.addWidget(self.occupied_label)

        chips = QHBoxLayout()
        chips.setContentsMargins(0, 0, 0, 0)
        chips.setSpacing(6)
        stop_enabled = bool(self._item.get("stop_loss_enabled"))
        status = str(self._item.get("status") or "")
        halted = status in {"stopped", "stopping"}
        ended = status in {"stopped", "expired"}
        stop_text = "止损: 已结束" if ended else f"止损: {'已启用' if stop_enabled else '缺失'}"
        self.stop_chip = QLabel(stop_text, box)
        self.stop_chip.setObjectName("MiniChip")
        self.stop_chip.setFixedHeight(18)
        if stop_enabled and not ended:
            self.stop_chip.setProperty("tone", "accent")
        chips.addWidget(self.stop_chip)

        monitored = _agent_monitored(self._item)
        # 已停止的策略不再进入 Agent 监控轮次，仅在展示层标识，不改 Worker 语义。
        text = "止盈: Agent 已停止" if halted else f"止盈: {'监控中' if monitored else '未监控'}"
        self.take_profit_chip = QLabel(text, box)
        self.take_profit_chip.setObjectName("MiniChip")
        self.take_profit_chip.setFixedHeight(18)
        if monitored and not halted:
            self.take_profit_chip.setProperty("tone", "accent")
        chips.addWidget(self.take_profit_chip)
        chips.addStretch(1)
        column.addLayout(chips)
        return box

    def _build_actions(self) -> QWidget:
        """行内操作按钮，固定宽度保证永不被裁切。"""
        box = QWidget(self)
        box.setFixedWidth(_ACTION_WIDTH)
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addStretch(1)

        status = str(self._item.get("status") or "")
        if status in {"stopped", "expired"}:
            # 已停止/已过期策略不再提供启动/编辑/平仓入口，只保留详情。
            self._add_action(row, "详情", "detail")
            return box
        if status in {"running", "starting"}:
            self._add_action(row, "暂停", "pause")
        else:
            self._add_action(row, "启动", "start")
        if status in {"draft", "error"}:
            self._add_action(row, "编辑", "edit")
        self._add_action(row, "详情", "detail")
        if status in _CLOSABLE_STATUSES:
            self._add_action(row, "平仓", "close", danger=True)
        return box

    def _add_action(
        self,
        layout: QHBoxLayout,
        text: str,
        action: str,
        *,
        danger: bool = False,
    ) -> None:
        """创建一个行内操作按钮。"""
        key = f"{action}|{self._strategy_id}"
        button = QPushButton(text, self)
        button.setObjectName("LinkButton")
        if danger:
            button.setProperty("tone", "danger")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(lambda _checked=False, value=key: self.action_triggered.emit(value))
        layout.addWidget(button)
        self.actions[key] = button

    # ------------------------------------------------------------------ 交互
    def button(self, key: str) -> QPushButton | None:
        """按 key 返回操作按钮。"""
        return self.actions.get(key)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """点击整行时发送选中事件。"""
        if event.button() == Qt.MouseButton.LeftButton:
            self.selected.emit(self._strategy_id)
        super().mousePressEvent(event)

    def _copy_code(self) -> None:
        """复制完整策略编码。"""
        QGuiApplication.clipboard().setText(self._strategy_id)
        self.copied.emit(self._strategy_id)


def _short_time(value: object) -> str:
    """创建时间精确到分钟，用于摘要条展示。"""
    text = time_text(value)
    return text.rsplit(":", 1)[0] if ":" in text else text


def _strategy_direction(item: dict[str, Any]) -> tuple[str, str] | None:
    """解析策略交易方向徽章（做多/做空/中性/AI 决定）。"""
    direct = item.get("direct")
    raw = ""
    if isinstance(direct, dict):
        raw = str(direct.get("direction") or "").strip().lower()
    if not raw:
        grid = item.get("grid")
        if isinstance(grid, dict):
            raw = str(grid.get("grid_mode") or "").strip().lower()
    if not raw:
        raw = str(item.get("direction") or "").strip().lower()
    if raw == "long":
        return "做多", "success"
    if raw == "short":
        return "做空", "danger"
    if raw == "neutral":
        return "中性", "info"
    if raw == "ai":
        return "AI 决定", "info"
    return None


def _agent_monitored(item: dict[str, Any]) -> bool:
    """判断策略是否纳入 Agent 监控；优先使用 Worker 显式字段。"""
    explicit = item.get("agent_monitored")
    if isinstance(explicit, bool):
        return explicit
    config = item.get("direct") or item.get("grid") or {}
    mode = str(config.get("take_profit_mode") or "").upper()
    return bool(mode) and mode != "NONE"


def _decision_text(decision: Any, *, strategy_status: str = "") -> tuple[str, str, str]:
    """生成 AI 决策两行文本、方向语义色与置信度。"""
    if not isinstance(decision, dict):
        return "暂无决策", "flat", "置信度 --"
    action_code = str(decision.get("action") or "")
    action = AGENT_ACTION.get(action_code, "观察")
    direction = decision.get("direction")
    trend = "up" if direction == "long" else "down" if direction == "short" else "flat"
    if strategy_status in {"stopped", "expired"} and action_code == "hold":
        # 策略已结束但末次巡检仍为 hold（如止损/追踪止损直接平仓），明确标注避免误读为“仍在持有”。
        action = "已结束（末次：持有）"
        trend = "flat"
    parts = [action]
    if direction in DIRECTION and not (
        strategy_status in {"stopped", "expired"} and action_code == "hold"
    ):
        parts.append(DIRECTION[str(direction)])
    try:
        confidence = float(decision.get("confidence") or 0) * 100
    except (TypeError, ValueError):
        confidence = 0
    confidence_text = f"置信度 {confidence:.0f}%" if confidence > 0 else "置信度 --"
    return " · ".join(parts), trend, confidence_text


__all__ = ["ElidedLabel", "StrategyRowCard"]
