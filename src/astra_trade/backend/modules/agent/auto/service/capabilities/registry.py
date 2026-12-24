"""Agent 能力模块注册表与上下文收集器。"""

from __future__ import annotations

import asyncio

import structlog

from astra_trade.backend.modules.agent.auto.service.capabilities.base import (
    Capability,
    ContextProvider,
)
from astra_trade.backend.modules.agent.prompts import PromptRegistry
from astra_trade.common.config import Settings
from astra_trade.common.domain.ai_tasks import register_ai_task

logger = structlog.get_logger(__name__)


class CapabilityRegistry:
    """汇总并调度所有已启用的能力模块。"""

    def __init__(self) -> None:
        """初始化空能力注册表。"""
        self._capabilities: dict[str, Capability] = {}

    def register(self, capability: Capability) -> None:
        """注册一个能力模块。"""
        if capability.name in self._capabilities:
            raise ValueError(f"能力模块重复注册: {capability.name}")
        self._capabilities[capability.name] = capability

    def enabled_capabilities(self, settings: Settings) -> list[Capability]:
        """返回当前配置下已启用的全部能力模块。"""
        return [cap for cap in self._capabilities.values() if cap.is_enabled(settings)]

    def register_ai_tasks(self, settings: Settings) -> None:
        """将已启用能力的模型任务追加到全局任务表。"""
        for cap in self.enabled_capabilities(settings):
            for task in cap.ai_tasks:
                register_ai_task(task.code, task.label)

    def register_prompts(self, prompt_registry: PromptRegistry, settings: Settings) -> None:
        """将已启用能力的提示词片段注册到提示词注册表。"""
        for cap in self.enabled_capabilities(settings):
            if cap.prompt_sections:
                prompt_registry.register_many(cap.prompt_sections)

    async def collect_sections(self, symbols: list[str], settings: Settings) -> dict[str, object]:
        """并发执行已启用能力的上下文提供者，并执行分项超时与降级。"""
        providers: list[ContextProvider] = []
        for cap in self.enabled_capabilities(settings):
            providers.extend(cap.context_providers)
        if not providers:
            return {}

        async def _run_one(provider: ContextProvider) -> tuple[str, object]:
            try:
                value = await asyncio.wait_for(
                    provider.fetch(symbols),
                    timeout=provider.timeout_seconds,
                )
                return provider.name, value
            except Exception as exc:
                if not provider.optional:
                    raise
                logger.warning(
                    "agent.context_provider_degraded",
                    provider=provider.name,
                    error=str(exc),
                )
                return provider.name, {"available": False, "error": str(exc)}

        results = await asyncio.gather(*(_run_one(p) for p in providers))
        return {name: value for name, value in results if value is not None}


__all__ = ["CapabilityRegistry"]
