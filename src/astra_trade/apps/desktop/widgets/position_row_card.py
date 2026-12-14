"""持仓列表复合行：浅灰摘要条 + 多列主体。

与策略管理页的 ``StrategyRowCard`` 同构：上层摘要条放交易对、方向、
保证金模式与浮动盈亏，下层主体按列放张数、名义价值、保证金、保证金率
与三档价格，最右侧固定宽度的「平仓」操作区。
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QLabel, QWidget

from astra_trade.apps.desktop.viewmodels.formatting import (
    decimal_text,
    is_positive,
    percent_text,
    price_text,
    signed_text,
)
from astra_trade.apps.desktop.viewmodels.labels import MARGIN_MODE
from astra_trade.apps.desktop.widgets.inline_actions import InlineAction, InlineActionsCell
from astra_trade.apps.desktop.widgets.status_badge import StatusBadge
from astra_trade.apps.desktop.widgets.structured_row_card import RowColumn, StructuredRowCard

_SUMMARY_HEIGHT = 28
_BODY_HEIGHT = 52
_ACTION_WIDTH = 76
# 交易约定红涨绿跌：做多与做空沿用仪表盘持仓徽章的语义色。
_SIDE_BADGES: dict[str, tuple[str, str]] = {
    "long": ("做多", "danger"),
    "short": ("做空", "success"),
}


def _chip(text: str) -> QLabel:
    """创建摘要条上的浅色小标签。"""
    label = QLabel(text)
    label.setObjectName("MiniChip")
    label.setFixedHeight(20)
    return label


def _value(text: str, tooltip: str = "") -> QLabel:
    """创建主体区数值标签。"""
    label = QLabel(text)
    label.setObjectName("StructuredValue")
    if tooltip:
        label.setToolTip(tooltip)
    return label


def mode_text(item: dict[str, Any]) -> str:
    """保证金模式与杠杆，合并展示（如 ``全仓 10x``）。

    Args:
        item: 单条持仓数据。

    Returns:
        模式文案；杠杆缺失时只返回模式。
    """
    mode = MARGIN_MODE.get(str(item.get("margin_mode") or ""), "--")
    try:
        leverage = int(item.get("leverage") or 0)
    except (TypeError, ValueError):
        leverage = 0
    if leverage <= 0:
        return mode
    # 部分模拟/历史数据没有保证金模式，只展示杠杆，避免出现「-- 10x」。
    return f"{mode} {leverage}x" if mode != "--" else f"{leverage}x"


def pnl_text(item: dict[str, Any]) -> tuple[str, str]:
    """浮动盈亏文案与趋势属性。

    Args:
        item: 单条持仓数据。

    Returns:
        ``("+10.00 USDT · +15.38%", "up")`` 形式的文本与趋势；
        盈亏缺失时文本为 ``--``、趋势为 ``flat``。
    """
    pnl = signed_text(item.get("unrealized_pnl"))
    if pnl == "--":
        return "--", "flat"
    rate = percent_text(item.get("profit_rate"), 2, signed=True)
    positive = is_positive(item.get("unrealized_pnl"))
    trend = "up" if positive else "down" if positive is False else "flat"
    return (f"{pnl} USDT" if rate == "--" else f"{pnl} USDT · {rate}"), trend


def close_key(item: dict[str, Any]) -> str:
    """平仓动作 key，格式为 ``close|交易对|方向|张数``。

    Args:
        item: 单条持仓数据。

    Returns:
        供页面分发的动作字符串。
    """
    return "|".join(
        (
            "close",
            str(item.get("symbol") or ""),
            str(item.get("position_side") or ""),
            str(item.get("volume") or ""),
        )
    )


class PositionRowCard(StructuredRowCard):
    """一条持仓的复合行卡片。

    Attributes:
        symbol_label: 交易对标题。
        side_badge: 做多/做空徽章。
        mode_chip: 保证金模式与杠杆。
        pnl_label: 浮动盈亏与收益率。
        action_cell: 右侧操作区，含「平仓」按钮。
    """

    action_triggered = Signal(str)

    def __init__(self, item: dict[str, Any], parent: QWidget | None = None) -> None:
        """按持仓数据创建卡片。

        Args:
            item: Worker ``/api/positions`` 返回的单条持仓。
            parent: 父控件。
        """
        symbol = str(item.get("symbol") or "--")
        side = str(item.get("position_side") or "")

        symbol_label = QLabel(symbol)
        symbol_label.setObjectName("StructuredTitle")

        side_text, side_tone = _SIDE_BADGES.get(side, (side or "--", "neutral"))
        side_badge = StatusBadge(side_text, side_tone)

        mode_chip = _chip(mode_text(item))

        pnl, trend = pnl_text(item)
        pnl_label = QLabel(pnl)
        pnl_label.setObjectName("PositionPnl")
        pnl_label.setProperty("trend", trend)
        pnl_label.setToolTip(
            f"未实现盈亏 {signed_text(item.get('unrealized_pnl'))} USDT\n"
            f"收益率 {percent_text(item.get('profit_rate'), 2, signed=True)}"
        )

        available = decimal_text(item.get("available"))
        columns = [
            RowColumn("张数", _value(decimal_text(item.get("volume")), f"可用 {available} 张"), 2),
            RowColumn("持仓量 (USDT)", _value(decimal_text(item.get("notional"))), 2),
            RowColumn("保证金 (USDT)", _value(decimal_text(item.get("initial_margin"))), 2),
            RowColumn("保证金率", _value(percent_text(item.get("margin_rate"), 4)), 1),
            RowColumn("开仓均价", _value(price_text(item.get("entry_price"))), 2),
            RowColumn("标记价", _value(price_text(item.get("mark_price"))), 2),
            RowColumn("强平价", _value(price_text(item.get("liquidation_price"))), 2),
        ]

        action_cell = InlineActionsCell([InlineAction("平仓", close_key(item), "danger")])
        super().__init__(
            [side_badge, symbol_label, mode_chip],
            [pnl_label],
            columns,
            action_cell,
            actions_width=_ACTION_WIDTH,
            parent=parent,
            summary_height=_SUMMARY_HEIGHT,
            body_height=_BODY_HEIGHT,
        )
        self.symbol_label = symbol_label
        self.side_badge = side_badge
        self.mode_chip = mode_chip
        self.pnl_label = pnl_label
        self.action_cell = action_cell
        action_cell.action_triggered.connect(self.action_triggered)


__all__ = ["PositionRowCard", "close_key", "mode_text", "pnl_text"]
