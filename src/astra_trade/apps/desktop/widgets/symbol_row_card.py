"""按交易对盈亏行：浅灰摘要条 + 多列主体。

与策略管理页的 ``StrategyRowCard`` 同构：摘要条放交易对、成交笔数、
胜率与已实现盈亏，主体按列放成交笔数、未实现盈亏、手续费、胜率与
盈亏占比。用行卡片替代固定列宽的宽表格，窄窗口下自动收缩而不是被裁切。
"""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QLabel, QWidget

from astra_trade.apps.desktop.viewmodels.formatting import (
    decimal_text,
    is_positive,
    signed_text,
)
from astra_trade.apps.desktop.widgets.structured_row_card import RowColumn, StructuredRowCard

_SUMMARY_HEIGHT = 28
_BODY_HEIGHT = 52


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


def is_position_only(item: dict[str, Any]) -> bool:
    """是否为「只有持仓、区间内无成交」的补充行。

    Args:
        item: 单个交易对的明细数据。

    Returns:
        仅持仓行返回 ``True``，成交口径的字段一律留空。
    """
    return bool(item.get("unrealized_only"))


def fill_count(item: dict[str, Any]) -> int:
    """成交笔数；仅持仓行按 0 计。"""
    if is_position_only(item):
        return 0
    try:
        return int(item.get("fill_count") or 0)
    except (TypeError, ValueError):
        return 0


def win_rate_text(item: dict[str, Any]) -> str:
    """胜率文案；仅持仓行没有成交，返回 ``--``。"""
    if is_position_only(item):
        return "--"
    try:
        rate = float(item.get("win_rate") or 0.0)
    except (TypeError, ValueError):
        rate = 0.0
    return f"{rate * 100:.0f}%"


def realized_text(item: dict[str, Any]) -> str:
    """已实现盈亏文案；仅持仓行补 ``0.00``，与导出保持一致。"""
    if is_position_only(item):
        return "0.00"
    return signed_text(item.get("realized_pnl"))


def fees_text(item: dict[str, Any]) -> str:
    """手续费文案；仅持仓行没有成交，返回 ``--``。"""
    return "--" if is_position_only(item) else decimal_text(item.get("fees"))


def share_text(item: dict[str, Any], share: float) -> str:
    """盈亏占比文案；仅持仓行不参与占比，返回 ``--``。"""
    return "--" if is_position_only(item) else f"{share * 100:.1f}%"


def pnl_trend(item: dict[str, Any]) -> str:
    """已实现盈亏的趋势属性（红涨绿跌）。"""
    if is_position_only(item):
        return "flat"
    positive = is_positive(item.get("realized_pnl"))
    return "up" if positive else "down" if positive is False else "flat"


class SymbolRowCard(StructuredRowCard):
    """一个交易对的盈亏复合行卡片。

    Attributes:
        symbol_label: 交易对标题。
        fills_chip: 摘要条上的成交笔数。
        win_chip: 摘要条上的胜率。
        realized_label: 摘要条右侧的已实现盈亏（带趋势色）。
        share_label: 盈亏占比。
        fills_label: 成交笔数（主体区）。
        unrealized_label: 未实现盈亏（来自实时持仓）。
        fees_label: 手续费。
        win_rate_label: 胜率（主体区）。
    """

    def __init__(
        self,
        item: dict[str, Any],
        *,
        share: float = 0.0,
        unrealized: str = "--",
        parent: QWidget | None = None,
    ) -> None:
        """按交易对明细创建卡片。

        Args:
            item: Worker ``/api/pnl`` 返回的单个交易对汇总。
            share: 该交易对已实现盈亏在区间内的占比（0~1）。
            unrealized: 未实现盈亏文案，没有对应持仓时为 ``--``。
            parent: 父控件。
        """
        symbol = str(item.get("symbol") or "--")
        only_position = is_position_only(item)
        fills = fill_count(item)
        rate = win_rate_text(item)
        realized = realized_text(item)
        share_value = share_text(item, share)

        symbol_label = QLabel(symbol)
        symbol_label.setObjectName("StructuredTitle")

        fills_chip = _chip(f"{fills} 笔")
        win_chip = _chip("仅持仓" if only_position else f"胜率 {rate}")

        realized_label = QLabel("--" if only_position or realized == "--" else f"{realized} USDT")
        realized_label.setObjectName("SymbolPnl")
        realized_label.setProperty("trend", pnl_trend(item))
        if only_position:
            realized_label.setToolTip(f"区间内无成交，仅有持仓\n未实现盈亏 {unrealized} USDT")
        else:
            realized_label.setToolTip(
                f"已实现盈亏 {realized} USDT\n"
                f"手续费 {fees_text(item)} USDT\n"
                f"成交 {fills} 笔 · 胜率 {rate}\n"
                f"盈亏占比 {share_value}"
            )

        share_label = QLabel(f"占比 {share_value}")
        share_label.setObjectName("MasterMeta")

        fills_label = _value(str(fills), "区间内成交笔数")
        unrealized_label = _value(unrealized, "实时持仓的未实现盈亏（USDT）")
        fees_label = _value(fees_text(item), "区间内手续费（USDT）")
        win_rate_label = _value(rate, "区间内盈利成交占比")
        share_label_value = _value(share_value, "该交易对占区间已实现盈亏绝对值的比例")

        columns = [
            RowColumn("成交笔数", fills_label, 2),
            RowColumn("未实现盈亏", unrealized_label, 2),
            RowColumn("手续费", fees_label, 2),
            RowColumn("胜率", win_rate_label, 1),
            RowColumn("盈亏占比", share_label_value, 2),
        ]

        super().__init__(
            [symbol_label, fills_chip, win_chip],
            [share_label, realized_label],
            columns,
            None,
            parent=parent,
            summary_height=_SUMMARY_HEIGHT,
            body_height=_BODY_HEIGHT,
        )
        self.symbol_label = symbol_label
        self.fills_chip = fills_chip
        self.win_chip = win_chip
        self.realized_label = realized_label
        self.share_label = share_label
        self.fills_label = fills_label
        self.unrealized_label = unrealized_label
        self.fees_label = fees_label
        self.win_rate_label = win_rate_label
        self.share_value_label = share_label_value


__all__ = [
    "SymbolRowCard",
    "fees_text",
    "fill_count",
    "is_position_only",
    "pnl_trend",
    "realized_text",
    "share_text",
    "win_rate_text",
]
