"""交易域。

包含领域模型、订单/持仓/账户管理器、交易引擎与适配器协议。
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.trading.common.attribution import (
        ExcursionTracker as ExcursionTracker,
    )
    from astra_trade.backend.modules.trading.common.attribution import (
        build_excursion_fields as build_excursion_fields,
    )
    from astra_trade.backend.modules.trading.common.attribution import (
        classify_exit_cause as classify_exit_cause,
    )
    from astra_trade.backend.modules.trading.common.attribution import (
        summarize_fills as summarize_fills,
    )
    from astra_trade.backend.modules.trading.common.attribution import (
        summarize_strategy_totals as summarize_strategy_totals,
    )
    from astra_trade.backend.modules.trading.common.profiles import (
        DEFAULT_TRADING_PROFILES as DEFAULT_TRADING_PROFILES,
    )
    from astra_trade.backend.modules.trading.common.profiles import (
        FORBIDDEN_SAFETY_KEYS as FORBIDDEN_SAFETY_KEYS,
    )
    from astra_trade.backend.modules.trading.common.profiles import (
        default_profile_for_cycle as default_profile_for_cycle,
    )
    from astra_trade.backend.modules.trading.common.profiles import (
        default_profile_for_id as default_profile_for_id,
    )
    from astra_trade.backend.modules.trading.common.profiles import (
        matches_profile as matches_profile,
    )
    from astra_trade.backend.modules.trading.common.profiles import (
        sanitize_risk_params as sanitize_risk_params,
    )
    from astra_trade.backend.modules.trading.common.profiles import (
        sanitize_setup_params as sanitize_setup_params,
    )
    from astra_trade.backend.modules.trading.common.risk_helpers import (
        _grid_overall_stop as _grid_overall_stop,
    )
    from astra_trade.backend.modules.trading.common.risk_helpers import (
        _occupied_maps as _occupied_maps,
    )
    from astra_trade.backend.modules.trading.common.risk_helpers import (
        _position_notional as _position_notional,
    )
    from astra_trade.backend.modules.trading.common.risk_helpers import (
        _request_notional as _request_notional,
    )
    from astra_trade.backend.modules.trading.common.risk_helpers import (
        _required_margin as _required_margin,
    )
    from astra_trade.backend.modules.trading.common.risk_helpers import (
        _strategy_notional as _strategy_notional,
    )
    from astra_trade.backend.modules.trading.common.risk_helpers import (
        stop_distance_for_config as stop_distance_for_config,
    )
    from astra_trade.backend.modules.trading.common.risk_helpers import (
        total_occupied_notional as total_occupied_notional,
    )
    from astra_trade.common.domain.trading import AccountSnapshot as AccountSnapshot
    from astra_trade.common.domain.trading import CancelOutcome as CancelOutcome
    from astra_trade.common.domain.trading import ExchangeOrder as ExchangeOrder
    from astra_trade.common.domain.trading import FillSnapshot as FillSnapshot
    from astra_trade.common.domain.trading import OrderRequest as OrderRequest
    from astra_trade.common.domain.trading import OrderSide as OrderSide
    from astra_trade.common.domain.trading import OrderSnapshot as OrderSnapshot
    from astra_trade.common.domain.trading import OrderStatus as OrderStatus
    from astra_trade.common.domain.trading import OrderType as OrderType
    from astra_trade.common.domain.trading import PositionSide as PositionSide
    from astra_trade.common.domain.trading import PositionSnapshot as PositionSnapshot
    from astra_trade.common.domain.trading import ReconcileReport as ReconcileReport
    from astra_trade.common.domain.trading import TimeInForce as TimeInForce
    from astra_trade.common.domain.trading import TradeEventType as TradeEventType

_EXPORT_MODULES: dict[str, str] = {
    "ExcursionTracker": "astra_trade.backend.modules.trading.common.attribution",
    "build_excursion_fields": "astra_trade.backend.modules.trading.common.attribution",
    "classify_exit_cause": "astra_trade.backend.modules.trading.common.attribution",
    "summarize_fills": "astra_trade.backend.modules.trading.common.attribution",
    "summarize_strategy_totals": "astra_trade.backend.modules.trading.common.attribution",
    "DEFAULT_TRADING_PROFILES": "astra_trade.backend.modules.trading.common.profiles",
    "FORBIDDEN_SAFETY_KEYS": "astra_trade.backend.modules.trading.common.profiles",
    "default_profile_for_cycle": "astra_trade.backend.modules.trading.common.profiles",
    "default_profile_for_id": "astra_trade.backend.modules.trading.common.profiles",
    "matches_profile": "astra_trade.backend.modules.trading.common.profiles",
    "sanitize_risk_params": "astra_trade.backend.modules.trading.common.profiles",
    "sanitize_setup_params": "astra_trade.backend.modules.trading.common.profiles",
    "AccountSnapshot": "astra_trade.common.domain.trading",
    "CancelOutcome": "astra_trade.common.domain.trading",
    "ExchangeOrder": "astra_trade.common.domain.trading",
    "FillSnapshot": "astra_trade.common.domain.trading",
    "OrderRequest": "astra_trade.common.domain.trading",
    "OrderSide": "astra_trade.common.domain.trading",
    "OrderSnapshot": "astra_trade.common.domain.trading",
    "OrderStatus": "astra_trade.common.domain.trading",
    "OrderType": "astra_trade.common.domain.trading",
    "PositionSide": "astra_trade.common.domain.trading",
    "PositionSnapshot": "astra_trade.common.domain.trading",
    "ReconcileReport": "astra_trade.common.domain.trading",
    "TimeInForce": "astra_trade.common.domain.trading",
    "TradeEventType": "astra_trade.common.domain.trading",
    "_grid_overall_stop": "astra_trade.backend.modules.trading.common.risk_helpers",
    "_occupied_maps": "astra_trade.backend.modules.trading.common.risk_helpers",
    "_position_notional": "astra_trade.backend.modules.trading.common.risk_helpers",
    "_request_notional": "astra_trade.backend.modules.trading.common.risk_helpers",
    "_required_margin": "astra_trade.backend.modules.trading.common.risk_helpers",
    "_strategy_notional": "astra_trade.backend.modules.trading.common.risk_helpers",
    "stop_distance_for_config": "astra_trade.backend.modules.trading.common.risk_helpers",
    "total_occupied_notional": "astra_trade.backend.modules.trading.common.risk_helpers",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "DEFAULT_TRADING_PROFILES",
    "FORBIDDEN_SAFETY_KEYS",
    "AccountSnapshot",
    "CancelOutcome",
    "ExchangeOrder",
    "ExcursionTracker",
    "FillSnapshot",
    "OrderRequest",
    "OrderSide",
    "OrderSnapshot",
    "OrderStatus",
    "OrderType",
    "PositionSide",
    "PositionSnapshot",
    "ReconcileReport",
    "TimeInForce",
    "TradeEventType",
    "_grid_overall_stop",
    "_occupied_maps",
    "_position_notional",
    "_request_notional",
    "_required_margin",
    "_strategy_notional",
    "build_excursion_fields",
    "classify_exit_cause",
    "default_profile_for_cycle",
    "default_profile_for_id",
    "matches_profile",
    "sanitize_risk_params",
    "sanitize_setup_params",
    "stop_distance_for_config",
    "summarize_fills",
    "summarize_strategy_totals",
    "total_occupied_notional",
]
