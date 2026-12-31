"""线性 Agent 工作流实现。

实现 AgentService 使用的工作流运行器契约。
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

import structlog
from pydantic import ValidationError

from astra_trade.backend.modules.agent.auto.common import (
    AgentContext,
    AgentDecision,
    format_decision_error,
)
from astra_trade.backend.modules.agent.auto.workflow.error import WorkflowError
from astra_trade.backend.modules.agent.auto.workflow.helpers import (
    _RETRY_MAX_TOKENS_CAP,
    FINAL_DECISION_HINT,
    _bumped_max_tokens,
    _fill_strategy_id,
    _fill_strategy_symbol,
    _is_truncated_response,
)
from astra_trade.backend.modules.agent.auto.workflow.invocation import ToolInvocation
from astra_trade.backend.modules.agent.auto.workflow.json_parser import parse_json_objects
from astra_trade.backend.modules.agent.auto.workflow.result import WorkflowResult
from astra_trade.backend.modules.agent.prompts import PromptComposer, context_prompt
from astra_trade.backend.modules.agent.tools.common import ToolError, ToolRegistry
from astra_trade.backend.modules.agent.tools.service import ToolService
from astra_trade.backend.modules.llm.adapters import LlmClient
from astra_trade.backend.modules.llm.models.dto import ModelResponse
from astra_trade.backend.modules.llm.service import (
    TASK_MARKET_ANALYSIS,
    TASK_STRATEGY_DECISION,
    TASK_TOOL_CALL,
    LlmError,
    LlmInvalidResponse,
    LlmRouter,
)

logger = structlog.get_logger(__name__)


class AgentWorkflow:
    """线性 Agent 工作流实现。

    实现 `WorkflowRunner`。
    """

    def __init__(
        self,
        client: LlmClient | LlmRouter,
        tools: Any,
        *,
        max_tool_calls: int = 8,
        on_call: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        composer: PromptComposer | None = None,
    ) -> None:
        """绑定模型路由器与工具注册表。"""
        self._router = client if isinstance(client, LlmRouter) else LlmRouter.single(client)
        self._tools = ToolService(tools) if isinstance(tools, ToolRegistry) else tools
        self._max_tool_calls = max_tool_calls
        self._on_call = on_call
        self._composer = composer or PromptComposer()
        self._execution_id = ""

    def set_execution(self, execution_id: str) -> None:
        """绑定当前运行 ID，供模型调用审计使用。"""
        self._execution_id = execution_id

    async def _audit_call(self, payload: dict[str, Any]) -> None:
        """记录模型调用；审计故障不得中断交易闭环。"""
        if self._on_call is None:
            return
        try:
            await self._on_call(payload)
        except Exception as exc:
            logger.warning("agent.call_audit_failed", error=str(exc))

    @property
    def router(self) -> LlmRouter:
        """任务路由器。"""
        return self._router

    async def run(self, context: AgentContext) -> WorkflowResult:
        """运行一次分析与决策。

        Raises:
            WorkflowError: 模型调用失败或最终输出不合法。
        """
        read_only_specs = json.dumps(
            self._tools.specs(max_risk_level="L1", scope="chat"),
            ensure_ascii=False,
            default=str,
        )
        reason = (
            "reverse_probe"
            if context.reverse_probe
            else str(context.trigger.get("reason") or "scheduled")
        )
        present_sections = [k for k, v in context.sections.items() if v is not None]
        composed = self._composer.compose(
            "agent.decision",
            reason=reason,
            trade_mode=context.trade_mode,
            present_sections=present_sections,
            variables={"tool_specs": read_only_specs},
        )
        system_content = composed.content
        messages: list[dict[str, str]] = [
            {"role": "system", "content": system_content},
            {
                "role": "user",
                "content": context_prompt(
                    json.dumps(context.model_dump(), ensure_ascii=False, default=str)
                ),
            },
        ]
        calls: list[ToolInvocation] = []
        prompt_tokens = 0
        completion_tokens = 0
        latency_ms = 0
        task_models: dict[str, str] = {}

        for step in range(self._max_tool_calls + 1):
            task = TASK_MARKET_ANALYSIS if step == 0 else TASK_TOOL_CALL
            response = await self._complete(task, messages)
            prompt_tokens += response.prompt_tokens
            completion_tokens += response.completion_tokens
            latency_ms += response.latency_ms
            task_models[task] = response.model
            payloads = parse_json_objects(response.content)
            if not payloads:
                response, payloads = await self._repair_json_response(task, messages, response)
                prompt_tokens += response.prompt_tokens
                completion_tokens += response.completion_tokens
                latency_ms += response.latency_ms
                task_models[task] = response.model
            if not payloads:
                raise WorkflowError("模型输出不包含 JSON 对象")
            # 只处理从首个对象开始的连续工具段：若首对象即为决策，则保留给
            # 决策分支，避免把模型已给出的决策连同后续工具一起误处理。
            tool_payloads: list[dict[str, Any]] = []
            for candidate in payloads:
                if isinstance(candidate.get("tool"), str):
                    tool_payloads.append(candidate)
                else:
                    break

            if tool_payloads:
                # 模型可能在一条消息里连续输出多个工具调用；按顺序全部执行并
                # 合并返回，避免只取第一个、其余被静默丢弃而白白浪费轮次。
                messages.append({"role": "assistant", "content": response.content})
                results: list[dict[str, Any]] = []
                for tool_payload in tool_payloads:
                    # max_tool_calls 语义为“工具调用总次数”，一轮多工具后不能突破，
                    # 否则实际消耗会远超配置上限。
                    if len(calls) >= self._max_tool_calls:
                        raise WorkflowError(f"工具调用次数超过上限 {self._max_tool_calls}")
                    tool_name = str(tool_payload["tool"])
                    arguments = tool_payload.get("arguments")
                    args = arguments if isinstance(arguments, dict) else {}
                    try:
                        if self._tools.get(tool_name).risk_level == "L2":
                            raise ToolError(
                                f"工具 {tool_name} 是写操作，必须通过最终决策执行，不能在工具循环中调用"
                            )
                        result = await self._tools.call(
                            tool_name, args, scope="chat", max_risk_level="L1"
                        )
                        calls.append(ToolInvocation(tool_name, args, result))
                    except ToolError as exc:
                        calls.append(ToolInvocation(tool_name, args, error=str(exc)))
                        result = {"error": str(exc)}
                    results.append(result)
                merged = results[0] if len(results) == 1 else results
                messages.append(
                    {
                        "role": "user",
                        "content": "工具结果："
                        + json.dumps(merged, ensure_ascii=False, default=str),
                    }
                )
                continue

            # 非工具输出即候选决策：最终决策必须由策略决策模型产出。
            payload = payloads[0]
            decision_task = task
            decision_messages: Sequence[Mapping[str, str]] = messages
            if self._router.client_for(TASK_STRATEGY_DECISION) is not self._router.client_for(task):
                decision_task = TASK_STRATEGY_DECISION
                decision_messages = [*messages, {"role": "user", "content": FINAL_DECISION_HINT}]
                for _ in range(2):
                    response = await self._complete(TASK_STRATEGY_DECISION, decision_messages)
                    prompt_tokens += response.prompt_tokens
                    completion_tokens += response.completion_tokens
                    latency_ms += response.latency_ms
                    task_models[TASK_STRATEGY_DECISION] = response.model
                    payloads = parse_json_objects(response.content)
                    if not payloads:
                        response, payloads = await self._repair_json_response(
                            TASK_STRATEGY_DECISION, decision_messages, response
                        )
                        prompt_tokens += response.prompt_tokens
                        completion_tokens += response.completion_tokens
                        latency_ms += response.latency_ms
                        task_models[TASK_STRATEGY_DECISION] = response.model
                    decision_tools = [p for p in payloads if isinstance(p.get("tool"), str)]
                    if decision_tools and len(calls) < self._max_tool_calls:
                        # 决策模型补充请求工具且仍在额度内：代为执行后再强制收敛到最终决策。
                        decision_messages = [
                            *decision_messages,
                            {"role": "assistant", "content": response.content},
                        ]
                        extra_results: list[dict[str, Any]] = []
                        for tp in decision_tools:
                            if len(calls) >= self._max_tool_calls:
                                break
                            tname = str(tp["tool"])
                            targs = tp.get("arguments")
                            args = targs if isinstance(targs, dict) else {}
                            try:
                                if self._tools.get(tname).risk_level == "L2":
                                    raise ToolError(
                                        f"工具 {tname} 是写操作，必须通过最终决策执行，不能在工具循环中调用"
                                    )
                                res = await self._tools.call(
                                    tname, args, scope="chat", max_risk_level="L1"
                                )
                                calls.append(ToolInvocation(tname, args, res))
                            except ToolError as exc:
                                calls.append(ToolInvocation(tname, args, error=str(exc)))
                                res = {"error": str(exc)}
                            extra_results.append(res)
                        merged_extra = (
                            extra_results[0] if len(extra_results) == 1 else extra_results
                        )
                        decision_messages = [
                            *decision_messages,
                            {
                                "role": "user",
                                "content": "工具结果："
                                + json.dumps(merged_extra, ensure_ascii=False, default=str)
                                + "\n请基于以上全部信息直接输出最终 JSON 决策，禁止再调用任何工具。",
                            },
                        ]
                        continue
                    break
                if any(isinstance(p.get("tool"), str) for p in payloads):
                    raise WorkflowError("策略决策模型仍请求工具调用，未输出决策")
                if not payloads:
                    raise WorkflowError("模型输出不包含 JSON 对象")
                payload = payloads[0]

            payload = _fill_strategy_id(payload, context.strategies)
            payload = _fill_strategy_symbol(payload, context.strategies)
            try:
                decision = AgentDecision.model_validate(payload)
            except ValidationError as exc:
                response, payload = await self._repair_decision_response(
                    decision_task, decision_messages, response, exc
                )
                prompt_tokens += response.prompt_tokens
                completion_tokens += response.completion_tokens
                latency_ms += response.latency_ms
                task_models[decision_task] = response.model
                payload = _fill_strategy_id(payload, context.strategies)
                payload = _fill_strategy_symbol(payload, context.strategies)
                try:
                    decision = AgentDecision.model_validate(payload)
                except ValidationError as retry_exc:
                    raise WorkflowError(
                        f"AI 决策不合法：{format_decision_error(retry_exc)}"
                    ) from retry_exc
            return WorkflowResult(
                decision=decision,
                tool_calls=tuple(calls),
                model=response.model,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                latency_ms=latency_ms,
                raw_content=response.content,
                task_models=task_models,
                model_id=response.model_id,
                prompt_hash=composed.prompt_hash,
                prompt_versions=composed.versions,
            )

        raise WorkflowError(f"工具循环轮次超过上限 {self._max_tool_calls}")

    async def _repair_json_response(
        self,
        task: str,
        messages: Sequence[Mapping[str, str]],
        response: ModelResponse,
    ) -> tuple[ModelResponse, list[dict[str, Any]]]:
        """当模型输出缺少完整 JSON（纯文本或长度截断）时补发一轮纠偏请求。"""
        route = self._router.route_for(task)
        truncated = _is_truncated_response(response, route.max_tokens)
        if truncated:
            hint = (
                "你的上一条 JSON 输出因长度上限被截断，结构不完整。"
                "请大幅精简 analysis 和 reason（各控制在 80 字以内），"
                "严格只输出一个完整、合法的 JSON 对象，不要输出多余解释。"
            )
            retry_max_tokens: int | None = _bumped_max_tokens(route.max_tokens)
            repair_messages = [*messages, {"role": "user", "content": hint}]
        else:
            hint = (
                "你的上一条回复未包含合法 JSON 对象。"
                "请严格只输出一个合法 JSON 对象（工具调用或最终决策），不要输出多余解释。"
            )
            retry_max_tokens = None
            repair_messages = [
                *messages,
                {"role": "assistant", "content": response.content},
                {"role": "user", "content": hint},
            ]
        retried = await self._complete(task, repair_messages, max_tokens=retry_max_tokens)
        return retried, parse_json_objects(retried.content)

    async def _repair_decision_response(
        self,
        task: str,
        messages: Sequence[Mapping[str, str]],
        response: ModelResponse,
        exc: ValidationError,
    ) -> tuple[ModelResponse, dict[str, Any]]:
        """当模型输出了 JSON 但字段校验不通过时，把具体错误反馈给模型做一次纠错重试。"""
        err_text = format_decision_error(exc)
        hint = (
            f"你的上一条决策 JSON 校验失败：{err_text}。"
            "请删除不允许的多余字段（如 stop_loss_price、timeframe、period 等），"
            "补全当前动作必需字段，只输出一个合法 JSON 决策对象，不要输出多余解释。"
        )
        repair_messages = [
            *messages,
            {"role": "assistant", "content": response.content},
            {"role": "user", "content": hint},
        ]
        retried = await self._complete(task, repair_messages)
        payloads = parse_json_objects(retried.content)
        if not payloads:
            raise WorkflowError(f"AI 决策不合法：{err_text}") from exc
        return retried, payloads[0]

    async def _complete(
        self,
        task: str,
        messages: Sequence[Mapping[str, str]],
        *,
        max_tokens: int | None = None,
    ) -> ModelResponse:
        """按任务调用模型，并把模型异常转换为工作流异常。"""
        route = self._router.route_for(task)
        effective_max_tokens = route.max_tokens if max_tokens is None else max_tokens
        try:
            response = await self._router.complete(
                task,
                messages,
                max_tokens=max_tokens,
            )
        except LlmInvalidResponse as exc:
            await self._audit_call(
                {
                    "execution_id": self._execution_id,
                    "model_id": route.model_id,
                    "model": route.model_name,
                    "task": task,
                    "status": "error",
                    "error": str(exc),
                    "request": {
                        "messages": list(messages),
                        "temperature": route.temperature,
                        "max_tokens": effective_max_tokens,
                    },
                }
            )
            # 推理模型在较低 max_tokens 下可能把预算全部消耗在思考过程而返回空正文；
            # 仅自动放大输出上限并补试一次，避免单次截断直接中断决策。
            if (
                max_tokens is None
                and "缺少 content" in str(exc)
                and effective_max_tokens < _RETRY_MAX_TOKENS_CAP
            ):
                bumped = _bumped_max_tokens(effective_max_tokens)
                logger.warning(
                    "agent.empty_content_retry",
                    task=task,
                    model=route.model_name,
                    previous_max_tokens=effective_max_tokens,
                    retry_max_tokens=bumped,
                )
                return await self._complete(task, messages, max_tokens=bumped)
            raise WorkflowError(str(exc)) from exc
        except LlmError as exc:
            await self._audit_call(
                {
                    "execution_id": self._execution_id,
                    "model_id": route.model_id,
                    "model": route.model_name,
                    "task": task,
                    "status": "error",
                    "error": str(exc),
                    "request": {
                        "messages": list(messages),
                        "temperature": route.temperature,
                        "max_tokens": effective_max_tokens,
                    },
                }
            )
            raise WorkflowError(str(exc)) from exc
        await self._audit_call(
            {
                "execution_id": self._execution_id,
                "model_id": response.model_id,
                "model": response.model,
                "task": task,
                "status": "ok",
                "request": {
                    "messages": list(messages),
                    "temperature": route.temperature,
                    "max_tokens": effective_max_tokens,
                },
                "response": response.content,
                "prompt_tokens": response.prompt_tokens,
                "completion_tokens": response.completion_tokens,
                "latency_ms": response.latency_ms,
            }
        )
        return response
