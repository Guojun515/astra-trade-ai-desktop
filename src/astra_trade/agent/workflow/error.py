"""工作流异常。"""

from __future__ import annotations


class WorkflowError(RuntimeError):
    """Agent 工作流执行失败。"""


__all__ = ["WorkflowError"]
