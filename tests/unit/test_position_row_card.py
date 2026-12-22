"""持仓复合行卡片无头冒烟测试。"""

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


def _position(**overrides: object) -> dict[str, object]:
    """构造一条完整持仓；用例可覆盖任意字段。"""
    item: dict[str, object] = {
        "symbol": "BTC-USDT",
        "position_side": "long",
        "margin_mode": "cross",
        "volume": "0.01",
        "available": "0.008",
        "notional": "650",
        "initial_margin": "65",
        "entry_price": "64000",
        "mark_price": "65000",
        "unrealized_pnl": "-10",
        "profit_rate": "-0.1538",
        "margin_rate": "0.0093",
        "leverage": 10,
        "liquidation_price": "58000",
    }
    item.update(overrides)
    return item


def test_position_row_card_layout_and_values() -> None:
    """摘要条、主体列与平仓动作按持仓字段渲染。"""
    from astra_trade.desktop.components.trading.position_row_card import PositionRowCard

    app = _app()
    card = PositionRowCard(_position())
    assert card.objectName() == "StructuredRowCard"
    assert card.height() == 80
    assert card.symbol_label.text() == "BTC-USDT"
    assert card.side_badge.text() == "做多"
    assert card.side_badge.property("tone") == "danger"
    assert card.mode_chip.text() == "全仓 10x"
    assert [column.title for column in card.columns] == [
        "张数",
        "持仓量 (USDT)",
        "保证金 (USDT)",
        "保证金率",
        "开仓均价",
        "标记价",
        "强平价",
    ]
    # 亏损按绿跌着色，金额与收益率合并成一句。
    assert card.pnl_label.text() == "-10.00 USDT · -15.38%"
    assert card.pnl_label.property("trend") == "down"
    assert card.action_cell.button("close|BTC-USDT|long|0.01") is not None
    card.deleteLater()
    app.processEvents()


def test_position_row_card_missing_fields() -> None:
    """缺杠杆/保证金率/强平价时逐项降级，不出现拼接残渣。"""
    from astra_trade.desktop.components.trading.position_row_card import PositionRowCard

    app = _app()
    card = PositionRowCard(
        _position(
            position_side="short",
            margin_mode=None,
            leverage=None,
            margin_rate=None,
            liquidation_price=None,
            profit_rate=None,
            unrealized_pnl="0",
        )
    )
    assert card.side_badge.text() == "做空"
    assert card.side_badge.property("tone") == "success"
    assert card.mode_chip.text() == "--"
    assert card.pnl_label.text() == "0.00 USDT"
    assert card.pnl_label.property("trend") == "flat"
    values = [column.content.text() for column in card.columns]
    assert values[3] == "--"
    assert values[6] == "--"

    # 没有保证金模式但有杠杆时只显示杠杆。
    leveraged = PositionRowCard(_position(margin_mode=None, leverage=5))
    assert leveraged.mode_chip.text() == "5x"
    leveraged.deleteLater()
    card.deleteLater()
    app.processEvents()


def test_position_row_card_emits_close_action() -> None:
    """点击平仓按钮向外发出动作 key。"""
    from astra_trade.desktop.components.trading.position_row_card import PositionRowCard

    app = _app()
    card = PositionRowCard(_position())
    received: list[str] = []
    card.action_triggered.connect(received.append)
    button = card.action_cell.button("close|BTC-USDT|long|0.01")
    assert button is not None
    button.click()
    assert received == ["close|BTC-USDT|long|0.01"]
    card.deleteLater()
    app.processEvents()


def test_mode_and_pnl_text_helpers() -> None:
    """辅助函数把交易所字段格式化为界面文案。"""
    from astra_trade.desktop.components.trading.position_row_card import (
        close_key,
        mode_text,
        pnl_text,
    )

    assert mode_text(_position()) == "全仓 10x"
    assert mode_text(_position(margin_mode="isolated", leverage=3)) == "逐仓 3x"
    assert mode_text(_position(leverage="bad")) == "全仓"
    assert pnl_text(_position(unrealized_pnl="12", profit_rate="0.5")) == (
        "+12.00 USDT · +50.00%",
        "up",
    )
    assert pnl_text(_position(unrealized_pnl=None)) == ("--", "flat")
    assert close_key(_position()) == "close|BTC-USDT|long|0.01"
