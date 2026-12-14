"""Agent 工作流：行情上下文 → 分析 → 工具调用 → 结构化决策。

LangGraph 为可选依赖。安装时使用 StateGraph 组织循环；未安装时退化为
等价的线性状态机，保证核心交易能力不依赖 AI 依赖是否齐全。

模型按任务路由：首轮使用「行情分析」模型，工具循环使用「工具调用」模型，
最终决策使用「策略决策」模型；未单独绑定时全部回退到默认模型。
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import structlog
from pydantic import ValidationError

from astra_trade.agent.config.models import (
    TASK_MARKET_ANALYSIS,
    TASK_STRATEGY_DECISION,
    TASK_TOOL_CALL,
)
from astra_trade.agent.contracts.context import AgentContext
from astra_trade.agent.contracts.decision import AgentDecision, format_decision_error
from astra_trade.agent.llm.client import LlmClient, LlmError, LlmInvalidResponse, ModelResponse
from astra_trade.agent.prompts import REVERSE_PROBE_PROMPT, SYSTEM_PROMPT, context_prompt
from astra_trade.agent.llm.router import LlmRouter
from astra_trade.agent.tools.registry import ToolError, ToolRegistry

logger = structlog.get_logger(__name__)

# 换用策略决策模型补一次调用时的提示语。
FINAL_DECISION_HINT = "请基于以上信息直接输出最终决策 JSON，不要再请求工具。"

# 推理模型在低 max_tokens 下可能把预算全部消耗在 reasoning_content 或截断 JSON；
# 自动补救重试时把输出上限提高到至少 4096（上限 8192）。
_RETRY_MAX_TOKENS_FLOOR = 4096
_RETRY_MAX_TOKENS_CAP = 8192


def _bumped_max_tokens(current: int) -> int:
    """计算截断或空正文重试时的输出上限。"""
    return min(max(current * 2, _RETRY_MAX_TOKENS_FLOOR), _RETRY_MAX_TOKENS_CAP)


def _is_truncated_response(response: ModelResponse, max_tokens: int) -> bool:
    """判断模型响应是否因长度上限被截断。"""
    choices = response.raw.get("choices") if isinstance(response.raw, Mapping) else None
    if (
        isinstance(choices, list)
        and choices
        and isinstance(choices[0], Mapping)
        and str(choices[0].get("finish_reason") or "").lower() == "length"
    ):
        return True
    if max_tokens > 0 and response.completion_tokens >= max_tokens:
        return True
    stripped = response.content.lstrip()
    return stripped.startswith("{") and not stripped.rstrip().endswith("}")


def _fill_strategy_symbol(
    payload: dict[str, Any], strategies: Sequence[Mapping[str, object]]
) -> dict[str, Any]:
    """当决策指定了 strategy_id 但漏填 symbol 时，从上下文策略列表中自动回填。"""
    strategy_id = str(payload.get("strategy_id") or "").strip()
    if not strategy_id or str(payload.get("symbol") or "").strip():
        return payload
    for item in strategies:
        if str(item.get("strategy_id") or "").strip() == strategy_id:
            symbol = str(item.get("symbol") or "").strip()
            if symbol:
                return {**payload, "symbol": symbol}
            break
    return payload


# 策略类动作：执行层要求必须带 strategy_id。
_STRATEGY_ACTIONS = frozenset({"update_strategy", "close_position", "stop_strategy", "early_exit"})

# 模型照抄提示词模板时可能把示例 ID 原样输出，这类值等同于未填写。
_STRATEGY_ID_PLACEHOLDERS = frozenset(
    {"str_xxx", "str_xx", "str_x", "strxxx", "str_id", "strategy_id", "your_strategy_id"}
)


def _is_missing_strategy_id(value: object) -> bool:
    """判断 strategy_id 是否等同于未填写（空值或模板占位符）。"""
    text = str(value or "").strip()
    if not text:
        return True
    return text.lower() in _STRATEGY_ID_PLACEHOLDERS


def _fill_strategy_id(
    payload: dict[str, Any], strategies: Sequence[Mapping[str, object]]
) -> dict[str, Any]:
    """策略类动作漏填 strategy_id 时，按上下文回填唯一候选策略。

    模型经常在 ``close_position`` / ``early_exit`` 中只写 symbol 而漏掉
    ``strategy_id``，直接校验会让整轮研判失败（``close_position 需要
    strategy_id``）。这里只在候选唯一时回填，避免多策略场景下猜错标的：

    1. 候选池优先取 ``agent_monitored`` 为真的策略（监控类动作的合法对象）；
    2. 决策带了 symbol 时再按交易对收敛；
    3. 仅当候选恰好剩一个才回填，否则保持原样，交给校验层报错让模型自行补齐。
    """
    action = str(payload.get("action") or "").strip().lower()
    if action not in _STRATEGY_ACTIONS or not _is_missing_strategy_id(payload.get("strategy_id")):
        return payload
    monitored = [item for item in strategies if item.get("agent_monitored")]
    pool = monitored or list(strategies)
    symbol = str(payload.get("symbol") or "").strip().upper()
    if symbol:
        pool = [item for item in pool if str(item.get("symbol") or "").strip().upper() == symbol]
    candidates = [
        str(item.get("strategy_id") or "").strip()
        for item in pool
        if str(item.get("strategy_id") or "").strip()
    ]
    if len(candidates) != 1:
        return payload
    return {**payload, "strategy_id": candidates[0]}


class WorkflowError(RuntimeError):
    """Agent 工作流失败。"""


@dataclass(frozen=True, slots=True)
class ToolInvocation:
    """一次工具调用。"""

    name: str
    arguments: dict[str, Any]
    result: dict[str, Any] = field(default_factory=dict)
    error: str = ""


@dataclass(frozen=True, slots=True)
class WorkflowResult:
    """工作流结果。"""

    decision: AgentDecision
    tool_calls: tuple[ToolInvocation, ...] = ()
    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0
    raw_content: str = ""
    task_models: Mapping[str, str] = field(default_factory=dict)
    # 产出最终决策的模型配置 ID，供决策记录按模型回溯。
    model_id: str = ""


class AgentWorkflow:
    """线性 Agent 工作流（无 LangGraph 时的实现）。"""

    def __init__(
        self,
        client: LlmClient | LlmRouter,
        tools: ToolRegistry,
        *,
        max_tool_calls: int = 8,
        on_call: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    ) -> None:
        """绑定模型路由器与工具注册表。"""
        self._router = client if isinstance(client, LlmRouter) else LlmRouter.single(client)
        self._tools = tools
        self._max_tool_calls = max_tool_calls
        self._on_call = on_call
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
            self._tools.specs(write=False), ensure_ascii=False, default=str
        )
        system_content = (
            SYSTEM_PROMPT
            + "\n\n只读工具说明（JSON Schema）：\n"
            + read_only_specs
            + "\n\n工具循环只允许调用上述只读工具。创建、调整、停止策略和平仓"
            "必须输出对应的最终决策，由执行层统一完成；不得请求写工具。"
        )
        if context.reverse_probe:
            # 反向研判轮次只允许反手开仓或观望，追加专用约束。
            system_content += "\n\n" + REVERSE_PROBE_PROMPT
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
                        if self._tools.get(tool_name).write:
                            raise ToolError(
                                f"工具 {tool_name} 是写操作，必须通过最终决策执行，不能在工具循环中调用"
                            )
                        result = await self._tools.call(tool_name, args)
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
            if self._router.client_for(TASK_STRATEGY_DECISION) is not self._router.client_for(task):
                decision_messages = [*messages, {"role": "user", "content": FINAL_DECISION_HINT}]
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
                raise WorkflowError(f"AI 决策不合法：{format_decision_error(exc)}") from exc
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


class LangGraphAgentWorkflow:
    """LangGraph 工作流封装；缺少依赖时自动使用线性实现。"""

    def __init__(
        self,
        client: LlmClient | LlmRouter,
        tools: ToolRegistry,
        *,
        max_tool_calls: int = 8,
        on_call: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    ) -> None:
        """创建底层线性实现，并尝试构建 LangGraph。"""
        self._fallback = AgentWorkflow(
            client, tools, max_tool_calls=max_tool_calls, on_call=on_call
        )
        self._router = self._fallback.router
        self._tools = tools
        self._max_tool_calls = max_tool_calls
        self._graph: Any | None = self._build_graph()

    @property
    def uses_langgraph(self) -> bool:
        """是否成功构建 LangGraph。"""
        return self._graph is not None

    async def run(self, context: AgentContext) -> WorkflowResult:
        """运行工作流。"""
        self.set_execution(self._execution_id)
        if self._graph is None:
            return await self._fallback.run(context)
        state = await self._graph.ainvoke({"context": context})
        result = state.get("result")
        if not isinstance(result, WorkflowResult):
            raise WorkflowError("LangGraph 工作流未返回有效结果")
        return result

    def set_execution(self, execution_id: str) -> None:
        """绑定当前运行 ID。"""
        self._execution_id = execution_id
        self._fallback.set_execution(execution_id)

    def _build_graph(self) -> Any | None:
        """构建包含决策节点的 LangGraph。

        工具调用循环仍在 :class:`AgentWorkflow` 内完成；LangGraph 负责状态图
        编排，便于后续扩展分析、风控、执行、观察等独立节点。
        """
        try:
            from langgraph.graph import END, StateGraph

            graph: Any = StateGraph(dict)
            graph.add_node("decide", self._decide_node)
            graph.set_entry_point("decide")
            graph.add_edge("decide", END)
            return graph.compile()
        except Exception as exc:  # pragma: no cover - 依赖版本差异
            logger.warning("agent.langgraph_build_failed", error=str(exc))
            return None

    async def _decide_node(self, state: dict[str, Any]) -> dict[str, Any]:  # pragma: no cover
        """执行分析→工具→决策，并把结果写入图状态。"""
        context = state.get("context")
        if not isinstance(context, AgentContext):
            raise WorkflowError("LangGraph 状态缺少 AgentContext")
        result = await self._fallback.run(context)
        return {"result": result}


def parse_json_object(content: str) -> dict[str, Any]:
    """从模型输出中提取首个完整 JSON 对象。

    模型常在 JSON 之后继续输出说明文字、工具结果或第二个对象，整段解析会报
    ``Extra data``。这里只解析第一个完整 JSON 值，多余内容一律忽略。

    Args:
        content: 模型文本，可能包含 Markdown 代码块。

    Returns:
        解析后的字典。

    Raises:
        WorkflowError: 无法解析或不是 JSON 对象。
    """
    text = content.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    start = text.find("{")
    if start < 0:
        raise WorkflowError("模型输出不包含 JSON 对象")
    try:
        payload, _ = json.JSONDecoder().raw_decode(text[start:])
    except json.JSONDecodeError as exc:
        raise WorkflowError(f"模型输出 JSON 解析失败: {exc}") from exc
    if not isinstance(payload, dict):
        raise WorkflowError("模型输出必须是 JSON 对象")
    return payload


def parse_json_objects(content: str) -> list[dict[str, Any]]:
    """从模型输出中按出现顺序提取全部顶层 JSON 对象。

    模型偶尔会在一条消息里连续输出多个 ``{"tool": ...}`` 调用。若只取首个，
    其余会被静默丢弃，白白多烧一轮。这里从每个 ``{`` 起反复 ``raw_decode``，
    跳过对象之间的说明文字与 Markdown 代码围栏，收集所有合法对象；无法解析
    的片段直接跳过，保证不会因一段噪声而整体失败。

    Args:
        content: 模型文本，可能包含 Markdown 代码块与对象间的说明文字。

    Returns:
        按出现顺序排列的 JSON 对象列表；无合法对象时为空列表。
    """
    decoder = json.JSONDecoder()
    payloads: list[dict[str, Any]] = []
    text = content
    length = len(text)
    idx = 0
    while idx < length:
        start = text.find("{", idx)
        if start < 0:
            break
        try:
            payload, end = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            # 该 ``{`` 不是合法对象起点，从其后继续寻找下一个。
            idx = start + 1
            continue
        if isinstance(payload, dict):
            payloads.append(payload)
        idx = max(end, start + 1)
    return payloads


def collect_workflow_metadata(result: WorkflowResult) -> Mapping[str, Any]:
    """把工作流元数据整理为可持久化字典。

    注：``tool_calls`` 为总工具执行次数（一轮多工具会全部计入），并非模型往返
    轮次，与配置项 ``max_tool_calls`` 的“总次数”语义对齐。
    """
    return {
        "model": result.model,
        "task_models": dict(result.task_models),
        "prompt_tokens": result.prompt_tokens,
        "completion_tokens": result.completion_tokens,
        "latency_ms": result.latency_ms,
        "tool_calls": len(result.tool_calls),
    }


__all__ = [
    "AgentWorkflow",
    "LangGraphAgentWorkflow",
    "ToolInvocation",
    "WorkflowError",
    "WorkflowResult",
    "collect_workflow_metadata",
    "parse_json_object",
    "parse_json_objects",
]
