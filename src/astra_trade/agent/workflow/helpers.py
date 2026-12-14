"""Workflow parsing and repair helpers."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from astra_trade.agent.llm.model_response import ModelResponse

FINAL_DECISION_HINT = "If the information above is sufficient, return the final decision JSON; do not request more tools."

_RETRY_MAX_TOKENS_FLOOR = 4096
_RETRY_MAX_TOKENS_CAP = 8192

_STRATEGY_ACTIONS = frozenset({"update_strategy", "close_position", "stop_strategy", "early_exit"})
_STRATEGY_ID_PLACEHOLDERS = frozenset(
    {"str_xxx", "str_xx", "str_x", "strxxx", "str_id", "strategy_id", "your_strategy_id"}
)


def _bumped_max_tokens(current: int) -> int:
    """Raise the max token limit within bounds for truncated outputs."""
    return min(max(current * 2, _RETRY_MAX_TOKENS_FLOOR), _RETRY_MAX_TOKENS_CAP)


def _is_truncated_response(response: ModelResponse, max_tokens: int) -> bool:
    """Return True when a model response looks truncated by length."""
    choices = response.raw.get("choices") if isinstance(response.raw, Mapping) else None
    if (
        isinstance(choices, list)
        and choices
        and isinstance(choices[0], Mapping)
        and str(choices[0].get("finish_reason") or "").lower() == "length"
    ):
        return True
    if max_tokens > 0 and response.completion_tokens >= max_tokens:
        return True
    stripped = response.content.lstrip()
    return stripped.startswith("{") and not stripped.rstrip().endswith("}")


def _fill_strategy_symbol(
    payload: dict[str, Any], strategies: Sequence[Mapping[str, object]]
) -> dict[str, Any]:
    """Fill a missing symbol from a strategy_id when possible."""
    strategy_id = str(payload.get("strategy_id") or "").strip()
    if not strategy_id or str(payload.get("symbol") or "").strip():
        return payload
    for item in strategies:
        if str(item.get("strategy_id") or "").strip() == strategy_id:
            symbol = str(item.get("symbol") or "").strip()
            if symbol:
                return {**payload, "symbol": symbol}
            break
    return payload


def _is_missing_strategy_id(value: object) -> bool:
    """Return True for missing or placeholder strategy ids."""
    text = str(value or "").strip()
    if not text:
        return True
    return text.lower() in _STRATEGY_ID_PLACEHOLDERS


def _fill_strategy_id(
    payload: dict[str, Any], strategies: Sequence[Mapping[str, object]]
) -> dict[str, Any]:
    """Fill a missing strategy_id when only one candidate remains."""
    action = str(payload.get("action") or "").strip().lower()
    if action not in _STRATEGY_ACTIONS or not _is_missing_strategy_id(payload.get("strategy_id")):
        return payload
    monitored = [item for item in strategies if item.get("agent_monitored")]
    pool = monitored or list(strategies)
    symbol = str(payload.get("symbol") or "").strip().upper()
    if symbol:
        pool = [item for item in pool if str(item.get("symbol") or "").strip().upper() == symbol]
    candidates = [
        str(item.get("strategy_id") or "").strip()
        for item in pool
        if str(item.get("strategy_id") or "").strip()
    ]
    if len(candidates) != 1:
        return payload
    return {**payload, "strategy_id": candidates[0]}


__all__ = [
    "FINAL_DECISION_HINT",
    "_bumped_max_tokens",
    "_fill_strategy_id",
    "_fill_strategy_symbol",
    "_is_missing_strategy_id",
    "_is_truncated_response",
]
