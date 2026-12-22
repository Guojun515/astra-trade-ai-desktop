"""按交易对盈亏行卡片无头冒烟测试。"""

from __future__ import annotations

import importlib.util

import pytest

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None,
    reason="未安装 PySide6（uv sync --extra ui）",
)


def _app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _row(**overrides: object) -> dict[str, object]:
    """构造一条完整交易对汇总；用例可覆盖任意字段。"""
    item: dict[str, object] = {
        "symbol": "BTC-USDT",
        "realized_pnl": "175.5",
        "fees": "1.2",
        "fill_count": 2,
        "win_count": 1,
        "loss_count": 1,
        "win_rate": 0.5,
    }
    item.update(overrides)
    return item


def test_symbol_row_card_layout_and_values() -> None:
    """摘要条与主体列按交易对汇总渲染，盈亏带趋势属性。"""
    from astra_trade.desktop.components.trading.symbol_row_card import SymbolRowCard

    app = _app()
    card = SymbolRowCard(_row(), share=0.75, unrealized="+10.00")
    assert card.objectName() == "StructuredRowCard"
    assert card.height() == 80
    assert card.symbol_label.text() == "BTC-USDT"
    assert card.fills_chip.text() == "2 笔"
    assert card.win_chip.text() == "胜率 50%"
    assert card.realized_label.text() == "+175.50 USDT"
    assert card.realized_label.property("trend") == "up"
    assert card.share_label.text() == "占比 75.0%"
    assert [column.title for column in card.columns] == [
        "成交笔数",
        "未实现盈亏",
        "手续费",
        "胜率",
        "盈亏占比",
    ]
    assert card.fills_label.text() == "2"
    assert card.unrealized_label.text() == "+10.00"
    assert card.fees_label.text() == "1.20"
    assert card.win_rate_label.text() == "50%"
    assert card.share_value_label.text() == "75.0%"
    card.deleteLater()
    app.processEvents()


def test_symbol_row_card_position_only_row() -> None:
    """只有持仓、区间无成交的交易对：成交口径字段留空。"""
    from astra_trade.desktop.components.trading.symbol_row_card import SymbolRowCard

    app = _app()
    card = SymbolRowCard(_row(unrealized_only=True), unrealized="+5.00")
    assert card.symbol_label.text() == "BTC-USDT"
    assert card.fills_chip.text() == "0 笔"
    assert card.win_chip.text() == "仅持仓"
    assert card.realized_label.text() == "--"
    assert card.realized_label.property("trend") == "flat"
    assert card.fills_label.text() == "0"
    assert card.fees_label.text() == "--"
    assert card.win_rate_label.text() == "--"
    assert card.share_value_label.text() == "--"
    assert card.unrealized_label.text() == "+5.00"
    card.deleteLater()
    app.processEvents()


def test_symbol_row_card_missing_fields() -> None:
    """字段缺失时逐项降级，不出现拼接残渣。"""
    from astra_trade.desktop.components.trading.symbol_row_card import SymbolRowCard

    app = _app()
    card = SymbolRowCard({})
    assert card.symbol_label.text() == "--"
    assert card.fills_label.text() == "0"
    assert card.realized_label.text() == "--"
    assert card.realized_label.property("trend") == "flat"
    assert card.win_rate_label.text() == "0%"
    card.deleteLater()
    app.processEvents()


def test_symbol_helpers() -> None:
    """辅助函数把接口字段格式化为界面文案。"""
    from astra_trade.desktop.components.trading.symbol_row_card import (
        fees_text,
        fill_count,
        is_position_only,
        pnl_trend,
        realized_text,
        share_text,
        win_rate_text,
    )

    row = _row()
    assert is_position_only(row) is False
    assert fill_count(row) == 2
    assert win_rate_text(row) == "50%"
    assert realized_text(row) == "+175.50"
    assert fees_text(row) == "1.20"
    assert share_text(row, 0.25) == "25.0%"
    assert pnl_trend(row) == "up"
    assert pnl_trend(_row(realized_pnl="-1")) == "down"
    assert pnl_trend(_row(realized_pnl="0")) == "flat"

    only = _row(unrealized_only=True)
    assert is_position_only(only) is True
    assert fill_count(only) == 0
    assert win_rate_text(only) == "--"
    assert realized_text(only) == "0.00"
    assert fees_text(only) == "--"
    assert share_text(only, 0.25) == "--"
    assert pnl_trend(only) == "flat"

    # 脏数据不抛异常。
    assert fill_count({"fill_count": "bad"}) == 0
    assert win_rate_text({"win_rate": "bad"}) == "0%"
