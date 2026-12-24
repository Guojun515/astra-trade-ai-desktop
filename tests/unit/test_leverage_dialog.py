"""账户杠杆对话框测试。"""

from __future__ import annotations

from typing import Any


def _app() -> Any:
    """复用或创建 QApplication。"""
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _payload() -> dict[str, Any]:
    """构造杠杆接口返回。"""
    return {
        "account_id": 2,
        "exchange_id": 2,
        "margin_mode": "cross",
        "position_mode": "single_side",
        "trading_enabled": True,
        "items": [
            {
                "symbol": "BTC-USDT",
                "lever_rate": 5,
                "actual_lever_rate": 3,
                "sync_status": "pending",
                "sync_message": "",
            },
            {
                "symbol": "ETH-USDT",
                "lever_rate": 3,
                "actual_lever_rate": 10,
                "sync_status": "failed",
                "sync_message": "外部改高",
            },
        ],
    }


def test_leverage_dialog_collects_items_and_bulk_apply() -> None:
    """表格展示状态，统一设置会写入每一行。"""
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS
    from astra_trade.desktop.views.config.exchange.account_leverage_dialog import (
        AccountLeverageDialog,
    )

    app = _app()
    dialog = AccountLeverageDialog({"account_name": "测试账户"}, _payload(), LIGHT_TOKENS)

    assert dialog.table.rowCount() == 2
    assert dialog.table.item(1, 3).text().startswith("同步失败")
    dialog.bulk.setValue(7)
    dialog._apply_bulk()
    assert [item["lever_rate"] for item in dialog.items()] == [7, 7]
    dialog.deleteLater()
    app.processEvents()


def test_leverage_dialog_marks_sync_and_force() -> None:
    """「保存并同步」会带上强制标记，供父页面二次确认。"""
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS
    from astra_trade.desktop.views.config.exchange.account_leverage_dialog import (
        AccountLeverageDialog,
    )

    app = _app()
    dialog = AccountLeverageDialog({"account_name": "测试账户"}, _payload(), LIGHT_TOKENS)

    dialog.force_check.setChecked(True)
    dialog._accept_sync()

    assert dialog.sync_requested is True
    assert dialog.force is True
    assert [item["symbol"] for item in dialog.items()] == ["BTC-USDT", "ETH-USDT"]
    dialog.deleteLater()
    app.processEvents()


def test_leverage_dialog_applies_actual_rates_in_background() -> None:
    """交易所实际值异步回填时只更新对应列，并提示刷新结果。"""
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS
    from astra_trade.desktop.views.config.exchange.account_leverage_dialog import (
        AccountLeverageDialog,
    )

    app = _app()
    dialog = AccountLeverageDialog({"account_name": "测试账户"}, _payload(), LIGHT_TOKENS)
    assert dialog.table.item(0, 1).text() == "3 x"

    dialog.apply_actuals(
        {
            "items": [
                {"symbol": "BTC-USDT", "actual_lever_rate": 10, "actual_error": ""},
                {"symbol": "ETH-USDT", "actual_lever_rate": None, "actual_error": "超时"},
            ]
        }
    )

    assert dialog.table.item(0, 1).text() == "10 x"
    assert dialog.table.item(1, 1).text() == "—"
    assert "刷新失败" in dialog.refresh_hint.text()
    dialog.deleteLater()
    app.processEvents()


def test_leverage_dialog_empty_items_disables_buttons() -> None:
    """没有币种时禁用保存与同步，避免提交空配置。"""
    from astra_trade.desktop.styles.tokens import LIGHT_TOKENS
    from astra_trade.desktop.views.config.exchange.account_leverage_dialog import (
        AccountLeverageDialog,
    )

    app = _app()
    dialog = AccountLeverageDialog({"account_name": "空账户"}, {"items": []}, LIGHT_TOKENS)

    assert dialog.table.rowCount() == 0
    assert dialog.save_button.isEnabled() is False
    assert dialog.sync_button.isEnabled() is False
    dialog.deleteLater()
    app.processEvents()
