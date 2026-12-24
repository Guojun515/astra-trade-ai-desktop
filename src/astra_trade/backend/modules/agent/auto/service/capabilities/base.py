"""Agent 可插拔能力模块协议定义。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from astra_trade.backend.modules.agent.prompts import PromptSection
from astra_trade.common.config import Settings


@dataclass(frozen=True, slots=True)
class ContextProvider:
    """单个上下文扩展片段提供者。"""

    name: str
    fetch: Callable[[list[str]], Awaitable[object]]
    timeout_seconds: float = 2.0
    optional: bool = True


@dataclass(frozen=True, slots=True)
class AiTaskSpec:
    """能力模块附带的模型任务绑定声明。"""

    code: str
    label: str


@dataclass(frozen=True, slots=True)
class Capability:
    """可注册的 Agent 能力模块。

    将一个业务能力所需的后台服务、上下文提供者、提示词片段、模型任务
    以及触发原因收口在一起。未启用时，上述扩展均不生效。
    """

    name: str
    service: str
    context_providers: tuple[ContextProvider, ...] = ()
    prompt_sections: tuple[PromptSection, ...] = ()
    ai_tasks: tuple[AiTaskSpec, ...] = ()
    trigger_reasons: tuple[str, ...] = ()
    enabled_when: Callable[[Settings], bool] | None = None

    def is_enabled(self, settings: Settings) -> bool:
        """判断当前配置下该能力是否启用。"""
        if self.enabled_when is None:
            return True
        return bool(self.enabled_when(settings))


__all__ = ["AiTaskSpec", "Capability", "ContextProvider"]
