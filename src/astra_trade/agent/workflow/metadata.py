"""Workflow metadata collection."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from astra_trade.agent.workflow.result import WorkflowResult


def collect_workflow_metadata(result: WorkflowResult) -> Mapping[str, Any]:
    """Convert workflow usage metadata to a persistable dict."""
    return {
        "model": result.model,
        "task_models": dict(result.task_models),
        "prompt_tokens": result.prompt_tokens,
        "completion_tokens": result.completion_tokens,
        "latency_ms": result.latency_ms,
        "tool_calls": len(result.tool_calls),
    }


__all__ = ["collect_workflow_metadata"]
