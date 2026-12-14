"""Workflow errors."""

from __future__ import annotations


class WorkflowError(RuntimeError):
    """Agent workflow execution failed."""


__all__ = ["WorkflowError"]
