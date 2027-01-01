"""Package."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.trading.service.account_runtime import (
        AccountRuntime as AccountRuntime,
    )
    from astra_trade.backend.modules.trading.service.account_service import (
        AccountManager as AccountManager,
    )
    from astra_trade.backend.modules.trading.service.order_service import (
        OrderManager as OrderManager,
    )
    from astra_trade.backend.modules.trading.service.position_service import (
        PositionManager as PositionManager,
    )
    from astra_trade.backend.modules.trading.service.profile_service import (
        FORBIDDEN_SAFETY_KEYS as FORBIDDEN_SAFETY_KEYS,
    )
    from astra_trade.backend.modules.trading.service.profile_service import (
        create_trading_profile as create_trading_profile,
    )
    from astra_trade.backend.modules.trading.service.profile_service import (
        delete_trading_profile as delete_trading_profile,
    )
    from astra_trade.backend.modules.trading.service.profile_service import (
        get_trading_profile as get_trading_profile,
    )
    from astra_trade.backend.modules.trading.service.profile_service import (
        list_trading_profiles as list_trading_profiles,
    )
    from astra_trade.backend.modules.trading.service.profile_service import (
        matches_profile as matches_profile,
    )
    from astra_trade.backend.modules.trading.service.profile_service import (
        reset_trading_profile as reset_trading_profile,
    )
    from astra_trade.backend.modules.trading.service.profile_service import (
        resolve_profile_session_factory as resolve_profile_session_factory,
    )
    from astra_trade.backend.modules.trading.service.profile_service import (
        update_trading_profile as update_trading_profile,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        UnknownStrategyAction as UnknownStrategyAction,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        cancel_order as cancel_order,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        close_position as close_position,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        create_strategy_from_runtime as create_strategy_from_runtime,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        delete_risk_override as delete_risk_override,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        edit_strategy_from_runtime as edit_strategy_from_runtime,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        get_account_pnl as get_account_pnl,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        get_account_snapshot as get_account_snapshot,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        get_pnl_analysis as get_pnl_analysis,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        get_risk_config as get_risk_config,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        get_strategy_detail as get_strategy_detail,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        list_accounts as list_accounts,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        list_events as list_events,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        list_leverage as list_leverage,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        list_orders as list_orders,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        list_positions as list_positions,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        list_risk_records as list_risk_records,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        list_strategies as list_strategies,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        migrate_strategy_from_runtime as migrate_strategy_from_runtime,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        reload_runtime as reload_runtime,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        run_strategy_action as run_strategy_action,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        runtime_state as runtime_state,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        save_leverage as save_leverage,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        save_risk_override as save_risk_override,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        set_kill_switch as set_kill_switch,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        strategy_payload as strategy_payload,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        sync_leverage as sync_leverage,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        test_exchange as test_exchange,
    )
    from astra_trade.backend.modules.trading.service.query_service import (
        update_risk_config as update_risk_config,
    )
    from astra_trade.backend.modules.trading.service.risk_service import RiskManager as RiskManager
    from astra_trade.backend.modules.trading.service.runtime import (
        TradingWorkerRuntime as TradingWorkerRuntime,
    )
    from astra_trade.backend.modules.trading.service.runtime import (
        build_default_runtime as build_default_runtime,
    )
    from astra_trade.backend.modules.trading.service.runtime import (
        runtime_summary as runtime_summary,
    )
    from astra_trade.backend.modules.trading.service.strategy_service import (
        StrategyCommandBackend as StrategyCommandBackend,
    )
    from astra_trade.backend.modules.trading.service.strategy_service import (
        create_strategy as create_strategy,
    )
    from astra_trade.backend.modules.trading.service.strategy_service import (
        edit_strategy as edit_strategy,
    )
    from astra_trade.backend.modules.trading.service.strategy_service import (
        migrate_strategy as migrate_strategy,
    )
    from astra_trade.backend.modules.trading.service.trading_account_service import (
        TradingAccountService as TradingAccountService,
    )

_EXPORT_MODULES: dict[str, str] = {
    "AccountManager": "astra_trade.backend.modules.trading.service.account_service",
    "AccountRuntime": "astra_trade.backend.modules.trading.service.account_runtime",
    "OrderManager": "astra_trade.backend.modules.trading.service.order_service",
    "PositionManager": "astra_trade.backend.modules.trading.service.position_service",
    "RiskManager": "astra_trade.backend.modules.trading.service.risk_service",
    "StrategyCommandBackend": "astra_trade.backend.modules.trading.service.strategy_service",
    "TradingAccountService": "astra_trade.backend.modules.trading.service.trading_account_service",
    "TradingWorkerRuntime": "astra_trade.backend.modules.trading.service.runtime",
    "UnknownStrategyAction": "astra_trade.backend.modules.trading.service.query_service",
    "build_default_runtime": "astra_trade.backend.modules.trading.service.runtime",
    "cancel_order": "astra_trade.backend.modules.trading.service.query_service",
    "close_position": "astra_trade.backend.modules.trading.service.query_service",
    "create_strategy": "astra_trade.backend.modules.trading.service.strategy_service",
    "create_strategy_from_runtime": "astra_trade.backend.modules.trading.service.query_service",
    "delete_risk_override": "astra_trade.backend.modules.trading.service.query_service",
    "edit_strategy": "astra_trade.backend.modules.trading.service.strategy_service",
    "edit_strategy_from_runtime": "astra_trade.backend.modules.trading.service.query_service",
    "get_account_pnl": "astra_trade.backend.modules.trading.service.query_service",
    "get_account_snapshot": "astra_trade.backend.modules.trading.service.query_service",
    "get_pnl_analysis": "astra_trade.backend.modules.trading.service.query_service",
    "get_risk_config": "astra_trade.backend.modules.trading.service.query_service",
    "get_strategy_detail": "astra_trade.backend.modules.trading.service.query_service",
    "list_accounts": "astra_trade.backend.modules.trading.service.query_service",
    "list_events": "astra_trade.backend.modules.trading.service.query_service",
    "list_leverage": "astra_trade.backend.modules.trading.service.query_service",
    "list_orders": "astra_trade.backend.modules.trading.service.query_service",
    "list_positions": "astra_trade.backend.modules.trading.service.query_service",
    "list_risk_records": "astra_trade.backend.modules.trading.service.query_service",
    "list_strategies": "astra_trade.backend.modules.trading.service.query_service",
    "migrate_strategy": "astra_trade.backend.modules.trading.service.strategy_service",
    "migrate_strategy_from_runtime": "astra_trade.backend.modules.trading.service.query_service",
    "reload_runtime": "astra_trade.backend.modules.trading.service.query_service",
    "run_strategy_action": "astra_trade.backend.modules.trading.service.query_service",
    "runtime_state": "astra_trade.backend.modules.trading.service.query_service",
    "save_leverage": "astra_trade.backend.modules.trading.service.query_service",
    "save_risk_override": "astra_trade.backend.modules.trading.service.query_service",
    "set_kill_switch": "astra_trade.backend.modules.trading.service.query_service",
    "strategy_payload": "astra_trade.backend.modules.trading.service.query_service",
    "sync_leverage": "astra_trade.backend.modules.trading.service.query_service",
    "test_exchange": "astra_trade.backend.modules.trading.service.query_service",
    "FORBIDDEN_SAFETY_KEYS": "astra_trade.backend.modules.trading.service.profile_service",
    "create_trading_profile": "astra_trade.backend.modules.trading.service.profile_service",
    "delete_trading_profile": "astra_trade.backend.modules.trading.service.profile_service",
    "get_trading_profile": "astra_trade.backend.modules.trading.service.profile_service",
    "list_trading_profiles": "astra_trade.backend.modules.trading.service.profile_service",
    "matches_profile": "astra_trade.backend.modules.trading.service.profile_service",
    "reset_trading_profile": "astra_trade.backend.modules.trading.service.profile_service",
    "resolve_profile_session_factory": (
        "astra_trade.backend.modules.trading.service.profile_service"
    ),
    "update_trading_profile": "astra_trade.backend.modules.trading.service.profile_service",
    "update_risk_config": "astra_trade.backend.modules.trading.service.query_service",
    "runtime_summary": "astra_trade.backend.modules.trading.service.runtime",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "FORBIDDEN_SAFETY_KEYS",
    "AccountManager",
    "AccountRuntime",
    "OrderManager",
    "PositionManager",
    "RiskManager",
    "StrategyCommandBackend",
    "TradingAccountService",
    "TradingWorkerRuntime",
    "UnknownStrategyAction",
    "build_default_runtime",
    "cancel_order",
    "close_position",
    "create_strategy",
    "create_strategy_from_runtime",
    "create_trading_profile",
    "delete_risk_override",
    "delete_trading_profile",
    "edit_strategy",
    "edit_strategy_from_runtime",
    "get_account_pnl",
    "get_account_snapshot",
    "get_pnl_analysis",
    "get_risk_config",
    "get_strategy_detail",
    "get_trading_profile",
    "list_accounts",
    "list_events",
    "list_leverage",
    "list_orders",
    "list_positions",
    "list_risk_records",
    "list_strategies",
    "list_trading_profiles",
    "matches_profile",
    "migrate_strategy",
    "migrate_strategy_from_runtime",
    "reload_runtime",
    "reset_trading_profile",
    "resolve_profile_session_factory",
    "run_strategy_action",
    "runtime_state",
    "runtime_summary",
    "save_leverage",
    "save_risk_override",
    "set_kill_switch",
    "strategy_payload",
    "sync_leverage",
    "test_exchange",
    "update_risk_config",
    "update_trading_profile",
]
