"""Market service exports."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.market.engine.features import BarFrame as BarFrame
    from astra_trade.backend.modules.market.engine.features import DataBundle as DataBundle
    from astra_trade.backend.modules.market.engine.features import (
        FeatureRegistry as FeatureRegistry,
    )
    from astra_trade.backend.modules.market.engine.features import MarketRegime as MarketRegime
    from astra_trade.backend.modules.market.engine.features import ScanProfile as ScanProfile
    from astra_trade.backend.modules.market.engine.features import (
        build_default_feature_registry as build_default_feature_registry,
    )
    from astra_trade.backend.modules.market.engine.features import (
        classify_regime as classify_regime,
    )
    from astra_trade.backend.modules.market.engine.features import (
        normalize_timeframe as normalize_timeframe,
    )
    from astra_trade.backend.modules.market.engine.features import (
        resolve_scan_profile as resolve_scan_profile,
    )
    from astra_trade.backend.modules.market.engine.features import timeframe_ms as timeframe_ms
    from astra_trade.backend.modules.market.engine.indicators import (
        summarize_klines as summarize_klines,
    )
    from astra_trade.backend.modules.market.engine.setups import (
        GATE_ORDER_BY_CODE as GATE_ORDER_BY_CODE,
    )
    from astra_trade.backend.modules.market.engine.setups import (
        GATE_RULE_SPECS as GATE_RULE_SPECS,
    )
    from astra_trade.backend.modules.market.engine.setups import (
        GATE_SHARED_GLOBAL_KEYS as GATE_SHARED_GLOBAL_KEYS,
    )
    from astra_trade.backend.modules.market.engine.setups import (
        GATE_SPEC_MAP as GATE_SPEC_MAP,
    )
    from astra_trade.backend.modules.market.engine.setups import Direction as Direction
    from astra_trade.backend.modules.market.engine.setups import GateConfig as GateConfig
    from astra_trade.backend.modules.market.engine.setups import GateContext as GateContext
    from astra_trade.backend.modules.market.engine.setups import GateResult as GateResult
    from astra_trade.backend.modules.market.engine.setups import RuleScorer as RuleScorer
    from astra_trade.backend.modules.market.engine.setups import Scorer as Scorer
    from astra_trade.backend.modules.market.engine.setups import SetupCandidate as SetupCandidate
    from astra_trade.backend.modules.market.engine.setups import SetupContext as SetupContext
    from astra_trade.backend.modules.market.engine.setups import (
        build_default_detectors as build_default_detectors,
    )
    from astra_trade.backend.modules.market.engine.setups import (
        default_gate_params as default_gate_params,
    )
    from astra_trade.backend.modules.market.engine.setups import evaluate_gate as evaluate_gate
    from astra_trade.backend.modules.market.engine.setups import (
        get_gate_spec as get_gate_spec,
    )
    from astra_trade.backend.modules.market.engine.setups import (
        resolve_candidate_conflicts as resolve_candidate_conflicts,
    )
    from astra_trade.backend.modules.market.engine.setups import (
        validate_gate_params as validate_gate_params,
    )
    from astra_trade.backend.modules.market.service.derivative_service import (
        DerivativeQueryService as DerivativeQueryService,
    )
    from astra_trade.backend.modules.market.service.derivative_service import (
        derivative_service_for as derivative_service_for,
    )
    from astra_trade.backend.modules.market.service.market_query_service import (
        MarketDataError as MarketDataError,
    )
    from astra_trade.backend.modules.market.service.market_query_service import (
        MarketQueryState as MarketQueryState,
    )
    from astra_trade.backend.modules.market.service.market_query_service import (
        cleanup_market_state as cleanup_market_state,
    )
    from astra_trade.backend.modules.market.service.market_query_service import (
        market_contract as market_contract,
    )
    from astra_trade.backend.modules.market.service.market_query_service import (
        market_data as market_data,
    )
    from astra_trade.backend.modules.market.service.market_query_service import (
        market_derivatives as market_derivatives,
    )
    from astra_trade.backend.modules.market.service.market_query_service import (
        market_tickers as market_tickers,
    )
    from astra_trade.backend.modules.market.service.market_query_service import (
        set_kline_session_mode as set_kline_session_mode,
    )
    from astra_trade.backend.modules.market.service.market_service import (
        archive_closed_klines as archive_closed_klines,
    )
    from astra_trade.backend.modules.market.service.market_service import (
        build_derivative_collector as build_derivative_collector,
    )
    from astra_trade.backend.modules.market.service.market_service import (
        build_kline_store as build_kline_store,
    )
    from astra_trade.backend.modules.market.service.market_service import (
        build_market_stream_hub as build_market_stream_hub,
    )
    from astra_trade.backend.modules.market.service.market_service import (
        create_freshness_guard as create_freshness_guard,
    )
    from astra_trade.backend.modules.market.service.market_service import (
        prune_closed_klines as prune_closed_klines,
    )

_EXPORT_MODULES: dict[str, str] = {
    "BarFrame": "astra_trade.backend.modules.market.engine.features",
    "DataBundle": "astra_trade.backend.modules.market.engine.features",
    "DerivativeQueryService": "astra_trade.backend.modules.market.service.derivative_service",
    "Direction": "astra_trade.backend.modules.market.engine.setups",
    "FeatureRegistry": "astra_trade.backend.modules.market.engine.features",
    "GATE_ORDER_BY_CODE": "astra_trade.backend.modules.market.engine.setups",
    "GATE_RULE_SPECS": "astra_trade.backend.modules.market.engine.setups",
    "GATE_SHARED_GLOBAL_KEYS": "astra_trade.backend.modules.market.engine.setups",
    "GATE_SPEC_MAP": "astra_trade.backend.modules.market.engine.setups",
    "GateConfig": "astra_trade.backend.modules.market.engine.setups",
    "default_gate_params": "astra_trade.backend.modules.market.engine.setups",
    "get_gate_spec": "astra_trade.backend.modules.market.engine.setups",
    "validate_gate_params": "astra_trade.backend.modules.market.engine.setups",
    "GateContext": "astra_trade.backend.modules.market.engine.setups",
    "GateResult": "astra_trade.backend.modules.market.engine.setups",
    "MarketDataError": "astra_trade.backend.modules.market.service.market_query_service",
    "MarketQueryState": "astra_trade.backend.modules.market.service.market_query_service",
    "MarketRegime": "astra_trade.backend.modules.market.engine.features",
    "RuleScorer": "astra_trade.backend.modules.market.engine.setups",
    "ScanProfile": "astra_trade.backend.modules.market.engine.features",
    "Scorer": "astra_trade.backend.modules.market.engine.setups",
    "SetupCandidate": "astra_trade.backend.modules.market.engine.setups",
    "SetupContext": "astra_trade.backend.modules.market.engine.setups",
    "build_default_detectors": "astra_trade.backend.modules.market.engine.setups",
    "build_default_feature_registry": "astra_trade.backend.modules.market.engine.features",
    "build_derivative_collector": "astra_trade.backend.modules.market.service.market_service",
    "build_kline_store": "astra_trade.backend.modules.market.service.market_service",
    "build_market_stream_hub": "astra_trade.backend.modules.market.service.market_service",
    "classify_regime": "astra_trade.backend.modules.market.engine.features",
    "cleanup_market_state": "astra_trade.backend.modules.market.service.market_query_service",
    "create_freshness_guard": "astra_trade.backend.modules.market.service.market_service",
    "derivative_service_for": "astra_trade.backend.modules.market.service.derivative_service",
    "evaluate_gate": "astra_trade.backend.modules.market.engine.setups",
    "market_contract": "astra_trade.backend.modules.market.service.market_query_service",
    "market_data": "astra_trade.backend.modules.market.service.market_query_service",
    "market_derivatives": "astra_trade.backend.modules.market.service.market_query_service",
    "market_tickers": "astra_trade.backend.modules.market.service.market_query_service",
    "normalize_timeframe": "astra_trade.backend.modules.market.engine.features",
    "archive_closed_klines": "astra_trade.backend.modules.market.service.market_service",
    "prune_closed_klines": "astra_trade.backend.modules.market.service.market_service",
    "resolve_candidate_conflicts": "astra_trade.backend.modules.market.engine.setups",
    "resolve_scan_profile": "astra_trade.backend.modules.market.engine.features",
    "set_kline_session_mode": "astra_trade.backend.modules.market.service.market_query_service",
    "summarize_klines": "astra_trade.backend.modules.market.engine.indicators",
    "timeframe_ms": "astra_trade.backend.modules.market.engine.features",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出，避免跨包循环导入。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "GATE_ORDER_BY_CODE",
    "GATE_RULE_SPECS",
    "GATE_SHARED_GLOBAL_KEYS",
    "GATE_SPEC_MAP",
    "BarFrame",
    "DataBundle",
    "DerivativeQueryService",
    "Direction",
    "FeatureRegistry",
    "GateConfig",
    "GateContext",
    "GateResult",
    "MarketDataError",
    "MarketQueryState",
    "MarketRegime",
    "RuleScorer",
    "ScanProfile",
    "Scorer",
    "SetupCandidate",
    "SetupContext",
    "archive_closed_klines",
    "build_default_detectors",
    "build_default_feature_registry",
    "build_derivative_collector",
    "build_kline_store",
    "build_market_stream_hub",
    "classify_regime",
    "cleanup_market_state",
    "create_freshness_guard",
    "default_gate_params",
    "derivative_service_for",
    "evaluate_gate",
    "get_gate_spec",
    "market_contract",
    "market_data",
    "market_derivatives",
    "market_tickers",
    "normalize_timeframe",
    "prune_closed_klines",
    "resolve_candidate_conflicts",
    "resolve_scan_profile",
    "set_kline_session_mode",
    "summarize_klines",
    "timeframe_ms",
    "validate_gate_params",
]
