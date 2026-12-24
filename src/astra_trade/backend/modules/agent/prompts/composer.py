"""提示词条件组合器。"""

from __future__ import annotations

import hashlib
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from string import Template
from typing import Any

from astra_trade.backend.modules.agent.prompts.registry import PromptRegistry
from astra_trade.backend.modules.agent.prompts.section import (
    KIND_PRIORITY,
    PromptSection,
    matches_when,
)


@dataclass(frozen=True, slots=True)
class ComposedPrompt:
    """组合后的最终提示词与版本审计信息。"""

    content: str
    prompt_hash: str
    versions: tuple[dict[str, Any], ...]


class PromptComposer:
    """按目标、场景与上下文条件组装系统提示词。"""

    def __init__(self, registry: PromptRegistry | None = None) -> None:
        """绑定提示词注册表；省略时自动加载内置片段。"""
        self._registry = registry or PromptRegistry()

    @property
    def registry(self) -> PromptRegistry:
        """返回底层提示词注册表。"""
        return self._registry

    def compose(
        self,
        target: str,
        *,
        reason: str = "scheduled",
        trade_mode: str = "AUTO",
        present_sections: Collection[str] = (),
        variables: Mapping[str, object] | None = None,
    ) -> ComposedPrompt:
        """筛选、排序并渲染匹配 ``target`` 的全部片段。"""
        matched: list[PromptSection] = [
            section
            for section in self._registry.all_sections(target=target)
            if matches_when(
                section.when,
                reason=reason,
                trade_mode=trade_mode,
                present_sections=present_sections,
            )
        ]
        matched.sort(key=lambda item: (KIND_PRIORITY[item.kind], item.order, item.key))

        safe_vars = {k: str(v) for k, v in (variables or {}).items()}
        rendered_parts: list[str] = []
        versions: list[dict[str, Any]] = []
        for section in matched:
            rendered = Template(section.template).safe_substitute(safe_vars).strip()
            if rendered:
                rendered_parts.append(rendered)
            versions.append(
                {
                    "key": section.key,
                    "version": section.version,
                    "hash": section.content_hash,
                    "customized": section.customized,
                }
            )

        content = "\n\n".join(rendered_parts)
        prompt_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]
        return ComposedPrompt(
            content=content,
            prompt_hash=prompt_hash,
            versions=tuple(versions),
        )


__all__ = ["ComposedPrompt", "PromptComposer"]
