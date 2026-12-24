"""跨模块提示词行为端口（``typing.Protocol``，零循环依赖）。"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any, Protocol


class PromptProvider(Protocol):
    """按目标/键组合与渲染提示词的行为端口。

    实现由 ``backend/modules/agent/prompts/prompt_service.py`` 提供，其他模块
    仅依赖本协议而不反向依赖 ``agent`` 模块。
    """

    def compose(
        self,
        target: str,
        *,
        reason: str = "scheduled",
        trade_mode: str = "AUTO",
        present_sections: Collection[str] = (),
        variables: Mapping[str, object] | None = None,
    ) -> Any:
        """按目标、场景与上下文条件组合提示词。"""
        ...

    def render(self, target: str, /, **variables: Any) -> str:
        """按目标（如 ``intel.summary``）编码渲染提示词。"""
        ...

    def get_section(self, key: str) -> Any:
        """按 key 返回原始提示词片段对象。"""
        ...


__all__ = ["PromptProvider"]
