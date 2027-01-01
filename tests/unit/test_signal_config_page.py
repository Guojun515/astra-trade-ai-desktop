"""独立「信号配置」页面与菜单接线单元测试。"""

from __future__ import annotations

import os
from typing import Any

import pytest


def _qt_app() -> Any:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_sidebar_includes_signal_config_in_config_group() -> None:
    """侧栏「配置」分组应在「Agent 配置」与「风控配置」之间注册「信号配置」。"""
    _qt_app()
    from astra_trade.desktop.components.layout.sidebar import Sidebar

    config_group = dict(Sidebar.GROUPS)["配置"]
    assert "signal_config" in config_group
    assert (
        config_group.index("agent_config")
        < config_group.index("signal_config")
        < config_group.index("risk")
    )
    assert "signal_config" in Sidebar.ICONS


def test_signal_config_page_scoped_load_and_save(monkeypatch: pytest.MonkeyPatch) -> None:
    """独立 SignalConfigPage 应按账户作用域读写 setup_config 并持久化形态/闸门/以损定仓。"""
    _qt_app()
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.config.signal_config import SignalConfigPage

    captured: dict[str, Any] = {}

    class _FakeClient:
        def setup_config(
            self, *, exchange_id: int | None = None, account_id: int | None = None
        ) -> dict[str, Any]:
            captured["load_scope"] = (exchange_id, account_id)
            return {
                "mode": "live",
                "scan_profile": "intraday",
                "min_score": 55,
                "min_rr": 1.5,
                "max_same_direction": 2,
                "symbols": ["BTC-USDT"],
                "enabled_setups": ["trend_pullback", "range_reversion"],
                "gate_overrides": {
                    "min_headroom_r": 1.2,
                    "risk_per_trade_pct": 0.015,
                    "enabled_gates": ["G0_SCORE", "G1_POSITION", "G3_NET_RR"],
                },
            }

        def update_setup_config(
            self,
            payload: dict[str, Any],
            *,
            exchange_id: int | None = None,
            account_id: int | None = None,
        ) -> dict[str, Any]:
            captured["save_scope"] = (exchange_id, account_id)
            captured["save_payload"] = payload
            return dict(payload)

        def update_gate(
            self,
            gate_code: str,
            payload: dict[str, Any],
            *,
            exchange_id: int | None = None,
            account_id: int | None = None,
        ) -> dict[str, Any]:
            captured.setdefault("gate_updates", {})[gate_code] = payload
            return {"gate_code": gate_code, **payload}

        def exchanges(self) -> list[dict[str, Any]]:
            return [
                {
                    "exchange_id": 1,
                    "is_default": True,
                    "symbols": ["BTC-USDT", "ETH-USDT"],
                }
            ]

    ctx = DesktopContext()
    ctx.exchange_id = 1
    ctx.account_id = 2

    def _fake_fetch(fetcher: Any, on_ok: Any, _on_err: Any) -> None:
        on_ok(fetcher(_FakeClient()))

    monkeypatch.setattr(ctx, "fetch_async", _fake_fetch)

    page = SignalConfigPage(ctx)
    assert page.account_scoped is True
    assert page.requires_account is True

    page.refresh(force=True)
    assert captured["load_scope"] == (1, 2)
    assert page.mode_combo.currentData() == "live"
    assert page.profile_combo.currentData() == "intraday"
    assert page.min_score_spin.value() == 55
    assert abs(page.risk_pct_spin.value() - 1.5) < 1e-6
    assert page.symbols_input.values() == ["BTC-USDT"]
    assert page.setup_boxes["trend_pullback"].isChecked() is True
    assert page.setup_boxes["breakout_retest"].isChecked() is False
    assert page.gate_boxes["G1_POSITION"].isChecked() is True
    assert page.gate_boxes["G8_NEWS_COOL"].isChecked() is False

    # 勾选 G8 并新增监控币种保存：闸门直写独立 gate_config，币池按账户随 setup_config 保存
    page.gate_boxes["G8_NEWS_COOL"].setChecked(True)
    page.symbol_combo.setCurrentText("ETH-USDT")
    page.add_symbol_btn.click()
    page.save()
    assert captured["save_scope"] == (1, 2)
    assert "gate_overrides" not in captured["save_payload"]
    assert captured["save_payload"]["enabled_setups"] == ["trend_pullback", "range_reversion"]
    assert captured["save_payload"]["symbols"] == ["BTC-USDT", "ETH-USDT"]
    assert captured["gate_updates"]["G8_NEWS_COOL"]["enabled"] is True
    assert captured["gate_updates"]["G12_MIN_LOT_RISK"]["params"]["risk_per_trade_pct"] == "0.015"


def test_signals_page_goto_config_targets_signal_config() -> None:
    """机会信号页「去配置」应跳转至独立的 signal_config 菜单。"""
    _qt_app()
    from astra_trade.desktop.stores.context import DesktopContext
    from astra_trade.desktop.views.trading.signals import SignalsPage

    ctx = DesktopContext()
    page = SignalsPage(ctx)
    routes: list[str] = []
    page.navigation_requested.connect(routes.append)
    page.goto_config_btn.click()
    assert routes == ["signal_config"]
