"""Package."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.agent.common.limits import (
        _ACTIVE_STRATEGY_STATUSES as _ACTIVE_STRATEGY_STATUSES,
    )
    from astra_trade.backend.modules.agent.common.limits import (
        _GRID_DEFAULT_LEVERAGE as _GRID_DEFAULT_LEVERAGE,
    )
    from astra_trade.backend.modules.agent.common.limits import (
        _GRID_MAX_QUANTITY as _GRID_MAX_QUANTITY,
    )
    from astra_trade.backend.modules.agent.common.limits import (
        _GRID_PLAN_BUDGET as _GRID_PLAN_BUDGET,
    )
    from astra_trade.backend.modules.agent.common.limits import (
        _agent_idempotency_key as _agent_idempotency_key,
    )
    from astra_trade.backend.modules.agent.common.limits import _agent_monitored as _agent_monitored
    from astra_trade.backend.modules.agent.common.limits import (
        _apply_adjusted_params as _apply_adjusted_params,
    )
    from astra_trade.backend.modules.agent.common.limits import (
        _clamp_direct_amount as _clamp_direct_amount,
    )
    from astra_trade.backend.modules.agent.common.limits import _decimal_or_none as _decimal_or_none
    from astra_trade.backend.modules.agent.common.limits import _margin_hint as _margin_hint
    from astra_trade.backend.modules.agent.common.limits import (
        _margin_limits_context as _margin_limits_context,
    )
    from astra_trade.backend.modules.agent.common.limits import (
        _occupied_by_symbol as _occupied_by_symbol,
    )
    from astra_trade.backend.modules.agent.common.limits import (
        _reverse_rejection as _reverse_rejection,
    )
    from astra_trade.backend.modules.agent.common.limits import _to_bool as _to_bool
    from astra_trade.backend.modules.agent.common.limits import (
        compute_risk_position_size as compute_risk_position_size,
    )
    from astra_trade.backend.modules.agent.common.request_queue import (
        AnalysisRequest as AnalysisRequest,
    )
    from astra_trade.backend.modules.agent.common.request_queue import (
        AnalysisRequestQueue as AnalysisRequestQueue,
    )
    from astra_trade.backend.modules.agent.common.request_queue import (
        TriggerSubmitResult as TriggerSubmitResult,
    )
    from astra_trade.backend.modules.agent.common.write_whitelist import (
        is_allowed_write_execution as is_allowed_write_execution,
    )

_EXPORT_MODULES: dict[str, str] = {
    "AnalysisRequest": "astra_trade.backend.modules.agent.common.request_queue",
    "AnalysisRequestQueue": "astra_trade.backend.modules.agent.common.request_queue",
    "TriggerSubmitResult": "astra_trade.backend.modules.agent.common.request_queue",
    "_ACTIVE_STRATEGY_STATUSES": "astra_trade.backend.modules.agent.common.limits",
    "_GRID_DEFAULT_LEVERAGE": "astra_trade.backend.modules.agent.common.limits",
    "_GRID_MAX_QUANTITY": "astra_trade.backend.modules.agent.common.limits",
    "_GRID_PLAN_BUDGET": "astra_trade.backend.modules.agent.common.limits",
    "_agent_idempotency_key": "astra_trade.backend.modules.agent.common.limits",
    "_agent_monitored": "astra_trade.backend.modules.agent.common.limits",
    "_apply_adjusted_params": "astra_trade.backend.modules.agent.common.limits",
    "_clamp_direct_amount": "astra_trade.backend.modules.agent.common.limits",
    "_decimal_or_none": "astra_trade.backend.modules.agent.common.limits",
    "_margin_hint": "astra_trade.backend.modules.agent.common.limits",
    "_margin_limits_context": "astra_trade.backend.modules.agent.common.limits",
    "_occupied_by_symbol": "astra_trade.backend.modules.agent.common.limits",
    "_reverse_rejection": "astra_trade.backend.modules.agent.common.limits",
    "_to_bool": "astra_trade.backend.modules.agent.common.limits",
    "compute_risk_position_size": "astra_trade.backend.modules.agent.common.limits",
    "is_allowed_write_execution": "astra_trade.backend.modules.agent.common.write_whitelist",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "_ACTIVE_STRATEGY_STATUSES",
    "_GRID_DEFAULT_LEVERAGE",
    "_GRID_MAX_QUANTITY",
    "_GRID_PLAN_BUDGET",
    "AnalysisRequest",
    "AnalysisRequestQueue",
    "TriggerSubmitResult",
    "_agent_idempotency_key",
    "_agent_monitored",
    "_apply_adjusted_params",
    "_clamp_direct_amount",
    "_decimal_or_none",
    "_margin_hint",
    "_margin_limits_context",
    "_occupied_by_symbol",
    "_reverse_rejection",
    "_to_bool",
    "compute_risk_position_size",
    "is_allowed_write_execution",
]
