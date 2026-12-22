"""提示词中心服务：实现跨模块 ``PromptProvider`` 端口。"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

import structlog

from astra_trade.backend.modules.agent.prompts.composer import ComposedPrompt, PromptComposer
from astra_trade.backend.modules.agent.prompts.registry import PromptRegistry
from astra_trade.backend.modules.agent.prompts.section import PromptSection

logger = structlog.get_logger(__name__)


class PromptService:
    """提示词注册、组合与渲染的统一服务门面。"""

    def __init__(self, registry: PromptRegistry | None = None) -> None:
        """绑定提示词注册表与组合器。"""
        self._registry = registry or PromptRegistry()
        self._composer = PromptComposer(self._registry)

    @property
    def registry(self) -> PromptRegistry:
        """返回底层提示词注册表。"""
        return self._registry

    @property
    def composer(self) -> PromptComposer:
        """返回底层提示词组合器。"""
        return self._composer

    async def refresh_overrides(self) -> None:
        """从主库重新加载用户提示词覆盖并重建注册表与组合器。"""
        from astra_trade.backend.infra.db import get_sessionmaker
        from astra_trade.backend.modules.agent.repository import PromptRepository

        registry = PromptRegistry()
        overrides = await PromptRepository(get_sessionmaker()).list_overrides()
        for key, reason in registry.apply_overrides(overrides):
            logger.warning("agent.prompt_override_invalid", key=key, error=reason)
        self._registry = registry
        self._composer = PromptComposer(registry)

    def compose(
        self,
        target: str,
        *,
        reason: str = "scheduled",
        trade_mode: str = "AUTO",
        present_sections: Collection[str] = (),
        variables: Mapping[str, object] | None = None,
    ) -> ComposedPrompt:
        """按目标、场景与上下文条件组合提示词。"""
        return self._composer.compose(
            target,
            reason=reason,
            trade_mode=trade_mode,
            present_sections=present_sections,
            variables=variables,
        )

    def render(self, target: str, /, **variables: Any) -> str:
        """按目标编码渲染提示词文本。"""
        return self.compose(target, variables=variables).content

    def get_section(self, key: str) -> PromptSection:
        """按 key 返回原始提示词片段。"""
        return self._registry.get(key)


__all__ = ["PromptService"]
