"""按任务选择模型的 LLM 路由器。

一个供应商可以提供多个模型，不同任务可以绑定不同模型；未绑定的任务回退到
默认模型。路由器同时携带模型级采样参数，调用方只需按任务发起请求。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from astra_trade.backend.modules.llm.adapters import LlmClient
from astra_trade.backend.modules.llm.errors import LlmUnavailable
from astra_trade.backend.modules.llm.models.dto import ModelResponse


@dataclass(frozen=True, slots=True)
class TaskRoute:
    """一个任务对应的模型客户端与采样参数。"""

    client: LlmClient
    temperature: float = 0.2
    max_tokens: int = 4096
    model_id: str = ""
    reasoning_effort: str = ""

    @property
    def model_name(self) -> str:
        """客户端使用的模型名称。"""
        return self.client.model


class LlmRouter:
    """任务 → 模型客户端的路由器。"""

    def __init__(
        self,
        routes: Mapping[str, TaskRoute],
        *,
        default: TaskRoute | None = None,
    ) -> None:
        """绑定任务路由与兜底路由。"""
        self._routes = dict(routes)
        self._default = default

    @classmethod
    def single(
        cls,
        client: LlmClient,
        *,
        temperature: float = 0.2,
        max_tokens: int = 4096,
        model_id: str = "",
        reasoning_effort: str = "",
    ) -> LlmRouter:
        """所有任务共用同一个客户端。"""
        route = TaskRoute(
            client=client,
            temperature=temperature,
            max_tokens=max_tokens,
            model_id=model_id,
            reasoning_effort=reasoning_effort,
        )
        return cls({}, default=route)

    @property
    def default(self) -> TaskRoute | None:
        """兜底路由。"""
        return self._default

    def route_for(self, task: str) -> TaskRoute:
        """返回任务对应的路由；未绑定时回退默认路由。

        Raises:
            LlmUnavailable: 任务未绑定模型且没有默认模型。
        """
        route = self._routes.get(task) or self._default
        if route is None:
            raise LlmUnavailable(f"未配置任务 {task} 的模型")
        return route

    def client_for(self, task: str) -> LlmClient:
        """返回任务对应的客户端。"""
        return self.route_for(task).client

    async def complete(
        self,
        task: str,
        messages: Sequence[Mapping[str, str]],
        *,
        max_tokens: int | None = None,
    ) -> ModelResponse:
        """按任务调用模型，并带上该模型的采样参数。"""
        route = self.route_for(task)
        effective_max_tokens = route.max_tokens if max_tokens is None else max_tokens
        if route.reasoning_effort:
            response = await route.client.complete(
                messages,
                temperature=route.temperature,
                max_tokens=effective_max_tokens,
                reasoning_effort=route.reasoning_effort,
            )
        else:
            response = await route.client.complete(
                messages,
                temperature=route.temperature,
                max_tokens=effective_max_tokens,
            )
        return replace(response, model_id=route.model_id)

    def describe(self) -> dict[str, str]:
        """返回任务 → 模型名称的映射，用于状态展示与审计。"""
        described: dict[str, str] = {}
        for task in set(self._routes) | ({"default"} if self._default else set()):
            route = self._routes.get(task) or self._default
            if route is not None:
                described[task] = route.model_name
        return described


__all__ = ["LlmRouter", "TaskRoute"]
