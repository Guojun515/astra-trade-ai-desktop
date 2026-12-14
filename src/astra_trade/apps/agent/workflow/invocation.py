"""工作流工具调用记录。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class ToolInvocation:
    """工作流执行期间的一次工具调用。"""

    name: str
    arguments: dict[str, Any]
    result: dict[str, Any] = field(default_factory=dict)
    error: str = ""


__all__ = ["ToolInvocation"]
