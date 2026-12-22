"""通用两段式行卡片无头冒烟测试。"""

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


def test_structured_row_card_layout() -> None:
    """验证摘要条插槽、多列主体与固定宽度操作区。"""
    from PySide6.QtWidgets import QLabel, QPushButton, QWidget

    from astra_trade.desktop.components.common.structured_row_card import (
        RowColumn,
        StructuredRowCard,
    )

    app = _app()
    card = StructuredRowCard(
        [QLabel("主名称"), QLabel("类型")],
        [QLabel("状态")],
        [
            RowColumn("模式", QLabel("全仓 · 单向持仓"), 2),
            RowColumn("余额", QLabel("10,000.00 USDT"), 2),
        ],
        QPushButton("编辑"),
        actions_width=200,
    )
    assert card.objectName() == "StructuredRowCard"
    assert card.height() == 80
    # 浅灰摘要条与白色主体区由 QSS 按 objectName 上色，不能被改名。
    assert card.findChild(QWidget, "StructuredSummaryBar") is not None
    assert card.findChild(QWidget, "StructuredBody") is not None
    assert len(card.summary_left) == 2
    assert len(card.summary_right) == 1
    assert [item.title for item in card.columns] == ["模式", "余额"]
    assert card.columns[0].content.text() == "全仓 · 单向持仓"
    assert card.actions is not None
    assert card.actions.width() == 200
    card.deleteLater()
    app.processEvents()


def test_structured_row_card_fixed_column_and_heights() -> None:
    """验证固定宽度列与自定义摘要/主体高度。"""
    from PySide6.QtWidgets import QLabel

    from astra_trade.desktop.components.common.structured_row_card import (
        RowColumn,
        StructuredRowCard,
    )

    app = _app()
    card = StructuredRowCard(
        [QLabel("deepseek-flash")],
        None,
        [
            RowColumn("最大 Tokens", QLabel("10,240")),
            RowColumn("Temperature", QLabel("0.2"), width=160),
        ],
        summary_height=28,
        body_height=46,
    )
    assert card.height() == 74
    assert card.columns[1].width == 160
    assert card.actions is None
    card.deleteLater()
    app.processEvents()
