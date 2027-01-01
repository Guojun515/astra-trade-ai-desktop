"""LangGraph 只读对话执行图（P0 阶段严格禁注写工具）。"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Annotated, Any, TypedDict

import structlog
from langgraph.graph import END, START, StateGraph

from astra_trade.backend.modules.agent.tools.common import ToolError
from astra_trade.backend.modules.agent.tools.service import ToolService
from astra_trade.backend.modules.llm.adapters import ChatLlmClient, ToolCallRequest
from astra_trade.backend.modules.llm.service import TASK_CHAT

EventEmitter = Callable[[dict[str, Any]], Awaitable[None]]
ModelCallAudit = Callable[[dict[str, Any]], Awaitable[None]]

logger = structlog.get_logger(__name__)


def _append_messages(
    left: list[dict[str, Any]], right: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    return [*left, *right]


def _sanitize_messages_for_llm(messages: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """严格确保 OpenAI/DeepSeek 协议中每条 ``assistant.tool_calls`` 都有对应的 ``tool`` 响应。

    清除未配对的 ``tool_calls`` 与孤立的 ``role='tool'`` 消息，杜绝 HTTP 400。
    """
    raw = [dict(m) for m in messages]
    cleaned: list[dict[str, Any]] = []
    idx = 0
    total = len(raw)
    while idx < total:
        msg = raw[idx]
        role = str(msg.get("role") or "")
        if role == "tool":
            # 孤立 tool 消息直接丢弃
            idx += 1
            continue
        if role == "assistant" and msg.get("tool_calls"):
            tcs = list(msg.get("tool_calls") or [])
            # 收集紧随其后的连续 tool 消息
            j = idx + 1
            tool_replies: dict[str, dict[str, Any]] = {}
            while j < total and str(raw[j].get("role") or "") == "tool":
                tid = str(raw[j].get("tool_call_id") or "")
                if tid:
                    tool_replies[tid] = raw[j]
                j += 1
            matched_tcs = [tc for tc in tcs if str(tc.get("id") or "") in tool_replies]
            if matched_tcs:
                fixed = dict(msg)
                fixed["tool_calls"] = matched_tcs
                cleaned.append(fixed)
                for tc in matched_tcs:
                    cleaned.append(tool_replies[str(tc.get("id") or "")])
            else:
                # 没有任何 tool 响应时剥离 tool_calls，若正文非空保留纯文本
                content = str(msg.get("content") or "")
                if content.strip():
                    cleaned.append({"role": "assistant", "content": content})
            idx = j
            continue
        cleaned.append(msg)
        idx += 1
    return cleaned


class ChatGraphState(TypedDict):
    """LangGraph 对话图状态。"""

    messages: Annotated[list[dict[str, Any]], _append_messages]
    pending_tool_calls: list[dict[str, Any]]
    content: str
    reasoning: str
    tool_records: list[dict[str, Any]]
    cards: list[dict[str, Any]]
    prompt_tokens: int
    completion_tokens: int
    model: str
    step_count: int
    tool_call_count: int
    cancelled: bool


def _to_openai_tools(
    tool_service: ToolService,
    *,
    allow_write: bool = False,
) -> list[dict[str, Any]]:
    """按权限档位导出对 ``chat`` 可见的工具（只读档仅导出 ``L0/L1``）。"""
    specs = (
        tool_service.specs(scope="chat")
        if allow_write
        else tool_service.specs(max_risk_level="L1", scope="chat")
    )
    return [
        {
            "type": "function",
            "function": {
                "name": str(spec["name"]),
                "description": str(spec.get("description") or ""),
                "parameters": dict(spec.get("parameters") or {"type": "object", "properties": {}}),
            },
        }
        for spec in specs
    ]


class ReadonlyChatGraph:
    """基于 LangGraph ``StateGraph`` 的三档权限对话循环（read_only / ask / auto）。"""

    def __init__(
        self,
        *,
        client: ChatLlmClient,
        tool_service: ToolService,
        permission_mode: str = "read_only",
        max_tool_calls: int = 8,
        max_steps: int = 8,
        temperature: float = 0.2,
        max_tokens: int = 4096,
        supports_tools: bool = True,
        supports_stream: bool = True,
        reasoning_effort: str = "",
        checkpointer: Any | None = None,
        emit: EventEmitter | None = None,
        cancel_event: asyncio.Event | None = None,
        model_id: str = "",
        on_model_call: ModelCallAudit | None = None,
    ) -> None:
        """创建对话图实例（默认 ``read_only`` 保持历史安全行为）。"""
        self._client = client
        self._tools = tool_service
        norm_mode = (permission_mode or "read_only").strip().lower()
        self._permission_mode = (
            norm_mode if norm_mode in {"read_only", "ask", "auto"} else "read_only"
        )
        self._allow_write = self._permission_mode in {"ask", "auto"}
        self._max_tool_calls = max(0, int(max_tool_calls))
        self._max_steps = max(0, int(max_steps))
        self._temperature = temperature
        self._max_tokens = max_tokens
        self._supports_tools = supports_tools
        self._supports_stream = supports_stream
        self._reasoning_effort = str(reasoning_effort or "").strip().lower()
        self._emit = emit
        self._cancel = cancel_event or asyncio.Event()
        self._model_id = model_id
        self._on_model_call = on_model_call
        self._execution_id = ""
        self._last_finish_reason = ""
        self._openai_tools = _to_openai_tools(tool_service, allow_write=self._allow_write)
        self._compiled = self._build(checkpointer)

    async def _send(self, event: dict[str, Any]) -> None:
        if self._emit is not None:
            await self._emit(event)

    async def _audit_model_call(
        self,
        *,
        messages: Sequence[Mapping[str, Any]],
        model_name: str,
        response_text: str,
        prompt_tokens: int,
        completion_tokens: int,
        latency_ms: int,
        status: str = "ok",
        error: str = "",
        tools: Sequence[Mapping[str, Any]] | None = None,
    ) -> None:
        """持久化一次对话模型调用；审计失败只告警，不中断对话。"""
        if self._on_model_call is None:
            return
        tool_names = [
            str((item.get("function") or {}).get("name") or "")
            for item in (tools or [])
            if isinstance(item, Mapping)
        ]
        payload = {
            "execution_id": self._execution_id,
            "model_id": self._model_id,
            "model": model_name or self._client.model,
            "task": TASK_CHAT,
            "status": status,
            "request": {
                "messages": list(messages),
                "temperature": self._temperature,
                "max_tokens": self._max_tokens,
                "stream": self._supports_stream,
                "tools": [name for name in tool_names if name],
                **({"reasoning_effort": self._reasoning_effort} if self._reasoning_effort else {}),
            },
            "response": response_text,
            "prompt_tokens": int(prompt_tokens or 0),
            "completion_tokens": int(completion_tokens or 0),
            "latency_ms": int(latency_ms or 0),
            "error": error,
        }
        try:
            await self._on_model_call(payload)
        except Exception as exc:
            logger.warning(
                "chat.model_call_audit_failed",
                execution_id=self._execution_id,
                model=payload["model"],
                error=str(exc),
            )

    def _build(self, checkpointer: Any | None) -> Any:
        graph = StateGraph(ChatGraphState)
        graph.add_node("model", self._model_node)
        graph.add_node("tools", self._tools_node)
        graph.add_edge(START, "model")
        graph.add_conditional_edges(
            "model",
            self._route_after_model,
            {"tools": "tools", "end": END},
        )
        graph.add_edge("tools", "model")
        return graph.compile(checkpointer=checkpointer)

    def _route_after_model(self, state: ChatGraphState) -> str:
        if state.get("cancelled"):
            return "end"
        if not state.get("pending_tool_calls"):
            return "end"
        if self._max_steps > 0 and state.get("step_count", 0) >= self._max_steps:
            return "end"
        if self._max_tool_calls > 0 and state.get("tool_call_count", 0) >= self._max_tool_calls:
            return "end"
        return "tools"

    async def _model_node(self, state: ChatGraphState) -> dict[str, Any]:
        if self._cancel.is_set():
            return {"pending_tool_calls": [], "cancelled": True}

        started = time.perf_counter()
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        tool_calls: list[ToolCallRequest] = []
        pt = 0
        ct = 0
        model_name = self._client.model
        cancelled = False

        safe_messages = _sanitize_messages_for_llm(state["messages"])
        try:
            effort_kwargs = (
                {"reasoning_effort": self._reasoning_effort} if self._reasoning_effort else {}
            )
            async for event in self._client.stream_chat(
                safe_messages,
                tools=self._openai_tools or None,
                temperature=self._temperature,
                max_tokens=self._max_tokens,
                supports_tools=self._supports_tools,
                supports_stream=self._supports_stream,
                **effort_kwargs,
            ):
                if self._cancel.is_set():
                    cancelled = True
                    break
                if event.model:
                    model_name = event.model
                if event.type == "reasoning" and event.text:
                    reasoning_parts.append(event.text)
                    await self._send({"type": "reasoning", "text": event.text})
                elif event.type == "delta" and event.text:
                    content_parts.append(event.text)
                    await self._send({"type": "delta", "text": event.text})
                elif event.type == "tool_call" and event.tool_call is not None:
                    tool_calls.append(event.tool_call)
                elif event.type in {"usage", "done"}:
                    if event.prompt_tokens:
                        pt = event.prompt_tokens
                    if event.completion_tokens:
                        ct = event.completion_tokens
                    if event.type == "done" and event.finish_reason:
                        self._last_finish_reason = event.finish_reason
        except Exception as exc:
            await self._audit_model_call(
                messages=safe_messages,
                model_name=model_name,
                response_text="".join(content_parts),
                prompt_tokens=pt,
                completion_tokens=ct,
                latency_ms=int((time.perf_counter() - started) * 1000),
                status="error",
                error=str(exc),
                tools=self._openai_tools,
            )
            raise

        turn_content = "".join(content_parts)
        turn_reasoning = "".join(reasoning_parts)
        pending = [
            {
                "id": tc.id,
                "name": tc.name,
                "arguments": tc.arguments,
                "raw_arguments": tc.raw_arguments or json.dumps(tc.arguments, ensure_ascii=False),
            }
            for tc in tool_calls
        ]
        response_text = turn_content
        if pending:
            tool_summary = json.dumps(
                [{"name": item["name"], "arguments": item["arguments"]} for item in pending],
                ensure_ascii=False,
                default=str,
            )
            response_text = (
                f"{turn_content}\n[tool_calls] {tool_summary}".strip()
                if turn_content
                else tool_summary
            )
        await self._audit_model_call(
            messages=safe_messages,
            model_name=model_name,
            response_text=response_text,
            prompt_tokens=pt,
            completion_tokens=ct,
            latency_ms=int((time.perf_counter() - started) * 1000),
            status="cancelled" if cancelled else "ok",
            tools=self._openai_tools,
        )
        if cancelled:
            return {
                "content": state.get("content", "") + turn_content,
                "reasoning": state.get("reasoning", "") + turn_reasoning,
                "pending_tool_calls": [],
                "prompt_tokens": state.get("prompt_tokens", 0) + pt,
                "completion_tokens": state.get("completion_tokens", 0) + ct,
                "model": model_name,
                "cancelled": True,
            }

        assistant_msg: dict[str, Any] = {"role": "assistant", "content": turn_content}
        if pending and self._supports_tools:
            assistant_msg["tool_calls"] = [
                {
                    "id": item["id"],
                    "type": "function",
                    "function": {"name": item["name"], "arguments": item["raw_arguments"]},
                }
                for item in pending
            ]

        return {
            "messages": [assistant_msg],
            "pending_tool_calls": pending,
            "content": turn_content if not pending else state.get("content", ""),
            "reasoning": (
                (state.get("reasoning", "") + "\n" + turn_reasoning).strip()
                if state.get("reasoning") and turn_reasoning
                else (state.get("reasoning", "") or turn_reasoning)
            ),
            "prompt_tokens": state.get("prompt_tokens", 0) + pt,
            "completion_tokens": state.get("completion_tokens", 0) + ct,
            "model": model_name,
            "step_count": state.get("step_count", 0) + 1,
        }

    async def _tools_node(self, state: ChatGraphState) -> dict[str, Any]:
        pending = list(state.get("pending_tool_calls") or [])
        tool_messages: list[dict[str, Any]] = []
        records = list(state.get("tool_records") or [])
        cards = list(state.get("cards") or [])
        count = state.get("tool_call_count", 0)

        for item in pending:
            if self._cancel.is_set():
                return {
                    "messages": tool_messages,
                    "pending_tool_calls": [],
                    "tool_records": records,
                    "cards": cards,
                    "tool_call_count": count,
                    "cancelled": True,
                }
            if self._max_tool_calls > 0 and count >= self._max_tool_calls:
                skipped_id = str(item.get("id") or "")
                skipped_name = str(item.get("name") or "")
                if self._supports_tools and skipped_id:
                    tool_messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": skipped_id,
                            "name": skipped_name,
                            "content": json.dumps(
                                {"error": "已达到本轮工具调用上限，跳过执行"},
                                ensure_ascii=False,
                            ),
                        }
                    )
                continue
            call_id = str(item.get("id") or "")
            name = str(item.get("name") or "")
            raw_args = item.get("arguments")
            args: dict[str, Any] = dict(raw_args) if isinstance(raw_args, Mapping) else {}
            await self._send(
                {"type": "tool_start", "call_id": call_id, "name": name, "arguments": args}
            )
            started = time.perf_counter()
            error_text = ""
            tool_trust = "builtin"
            try:
                tool_def = self._tools.get(name)
                tool_trust = tool_def.trust
                if tool_def.risk_level == "L2" and not self._allow_write:
                    raise ToolError(f"只读对话模式禁止执行写工具: {name}")
                external_seen = bool(
                    any(
                        str(r.get("name") or "")
                        in {
                            "fetch_url",
                            "web_search",
                            "read_attachment",
                            "search_attachment",
                            "intel_news",
                            "intel_snapshot",
                            "get_news",
                            "get_news_detail",
                        }
                        or str(r.get("trust") or "") == "external"
                        for r in records
                    )
                )
                if tool_def.risk_level == "L2" and external_seen:
                    raise ToolError(
                        f"本轮已读取外部不可信内容，禁止自动执行写工具 {name}；请另起指令或手动确认"
                    )
                result = await self._tools.call(
                    name,
                    args,
                    scope="chat",
                    max_risk_level=None if self._allow_write else "L1",
                    allow_ask=True,
                )
                status = "ok"
            except (ToolError, KeyError, Exception) as exc:
                error_text = str(exc)
                result = {"error": error_text}
                status = "error"
            latency_ms = int((time.perf_counter() - started) * 1000)
            count += 1
            rec = {
                "call_id": call_id,
                "name": name,
                "arguments": args,
                "status": status,
                "latency_ms": latency_ms,
                "error": error_text,
                "trust": tool_trust,
            }
            records.append(rec)
            # 提案确认卡片（ask 模式或实盘 L3 操作）自动挂载到回复下方供人工点击确认。
            if status == "ok" and isinstance(result.get("action_card"), Mapping):
                cards.append({"type": "action", **dict(result["action_card"])})
            # auto 自动生效时附带 diff 与 change_log_id，供气泡展示一键回滚按钮。
            elif status == "ok" and result.get("change_log_id") is not None:
                cards.append(
                    {
                        "type": "diff_rollback",
                        "config_key": result.get("config_key"),
                        "old_value": result.get("old_value"),
                        "new_value": result.get("new_value"),
                        "change_log_id": result.get("change_log_id"),
                    }
                )
            # 导出文件成功时自动附加文件卡片，供 UI 直接打开、下载或定位目录。
            elif (
                name in {"export_table", "export_report"}
                and status == "ok"
                and result.get("file_path")
            ):
                cards.append({"type": "file", **result})
            elif (
                status == "ok"
                and isinstance(result.get("items"), list)
                and result["items"]
                and isinstance(result["items"][0], Mapping)
            ):
                cards.append(
                    {
                        "type": "table",
                        "title": name,
                        "rows": list(result["items"][:50]),
                    }
                )
            await self._send(
                {
                    "type": "tool_end",
                    "call_id": call_id,
                    "name": name,
                    "status": status,
                    "latency_ms": latency_ms,
                    "error": error_text,
                }
            )
            serialized = json.dumps(result, ensure_ascii=False, default=str)
            if self._supports_tools:
                tool_messages.append(
                    {"role": "tool", "tool_call_id": call_id, "name": name, "content": serialized}
                )
            else:
                tool_messages.append(
                    {"role": "user", "content": f"工具 {name} 返回：{serialized[:6000]}"}
                )

        return {
            "messages": tool_messages,
            "pending_tool_calls": [],
            "tool_records": records,
            "cards": cards,
            "tool_call_count": count,
        }

    async def _summarize_after_cap(
        self,
        state: ChatGraphState,
        *,
        hit_cap: bool = True,
    ) -> dict[str, Any]:
        """达到工具/步数上限或推理截断导致正文为空时，禁用工具再做一次收尾总结。"""
        if self._cancel.is_set():
            return {"cancelled": True}

        if hit_cap:
            reminder_text = (
                "已达到本轮工具调用上限，请不要再调用任何工具。"
                "请直接基于上面已经获取的工具结果，用中文给出清晰、完整的分析与结论；"
                "若部分工具调用失败，请简要说明原因与缺失信息。"
            )
        else:
            reminder_text = (
                "刚才的回复在思考阶段耗尽了输出额度，尚未输出最终正文。"
                "请不要逐根 K 线或逐条数据手算指标，也不要再调用工具；"
                "请仅做简短思考，直接基于已有工具结果用中文给出清晰、简洁的结论与建议。"
            )
        reminder = {
            "role": "user",
            "content": reminder_text,
        }
        summary_messages = _sanitize_messages_for_llm([*state["messages"], reminder])
        started = time.perf_counter()
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        pt = 0
        ct = 0
        model_name = state.get("model") or self._client.model
        cancelled = False

        try:
            effort_kwargs = (
                {"reasoning_effort": self._reasoning_effort} if self._reasoning_effort else {}
            )
            async for event in self._client.stream_chat(
                summary_messages,
                tools=None,
                temperature=self._temperature,
                max_tokens=self._max_tokens,
                supports_tools=False,
                supports_stream=self._supports_stream,
                **effort_kwargs,
            ):
                if self._cancel.is_set():
                    cancelled = True
                    break
                if event.model:
                    model_name = event.model
                if event.type == "reasoning" and event.text:
                    reasoning_parts.append(event.text)
                    await self._send({"type": "reasoning", "text": event.text})
                elif event.type == "delta" and event.text:
                    content_parts.append(event.text)
                    await self._send({"type": "delta", "text": event.text})
                elif event.type in {"usage", "done"}:
                    if event.prompt_tokens:
                        pt = event.prompt_tokens
                    if event.completion_tokens:
                        ct = event.completion_tokens
                    if event.type == "done" and event.finish_reason:
                        self._last_finish_reason = event.finish_reason
        except Exception as exc:
            await self._audit_model_call(
                messages=summary_messages,
                model_name=model_name,
                response_text="".join(content_parts),
                prompt_tokens=pt,
                completion_tokens=ct,
                latency_ms=int((time.perf_counter() - started) * 1000),
                status="error",
                error=str(exc),
            )
            raise

        await self._audit_model_call(
            messages=summary_messages,
            model_name=model_name,
            response_text="".join(content_parts),
            prompt_tokens=pt,
            completion_tokens=ct,
            latency_ms=int((time.perf_counter() - started) * 1000),
            status="cancelled" if cancelled else "ok",
        )
        if cancelled:
            return {
                "content": state.get("content", "") + "".join(content_parts),
                "reasoning": state.get("reasoning", "") + "".join(reasoning_parts),
                "prompt_tokens": state.get("prompt_tokens", 0) + pt,
                "completion_tokens": state.get("completion_tokens", 0) + ct,
                "model": model_name,
                "cancelled": True,
            }

        summary_text = "".join(content_parts).strip()
        if not summary_text:
            records = list(state.get("tool_records") or [])
            ok_cnt = sum(1 for r in records if r.get("status") == "ok")
            err_cnt = len(records) - ok_cnt
            if hit_cap:
                summary_text = (
                    f"已达到本轮工具调用上限（共执行 {len(records)} 次，"
                    f"成功 {ok_cnt} 次，失败 {err_cnt} 次），但模型未生成文字总结。"
                    "可点击上方工具标签查看调用详情或重试提问。"
                )
            else:
                summary_text = (
                    f"本轮未达到工具调用上限（共执行 {len(records)} 次，"
                    f"成功 {ok_cnt} 次，失败 {err_cnt} 次），但模型在思考阶段耗尽了输出额度"
                    f"（当前 max_tokens={self._max_tokens}），未生成正文总结。"
                    "建议在「模型配置」中调大该模型的 max_tokens（例如 16384）后重试。"
                )
            await self._send({"type": "delta", "text": summary_text})

        turn_reasoning = "".join(reasoning_parts)
        return {
            "content": summary_text,
            "reasoning": (
                (state.get("reasoning", "") + "\n" + turn_reasoning).strip()
                if state.get("reasoning") and turn_reasoning
                else (state.get("reasoning", "") or turn_reasoning)
            ),
            "prompt_tokens": state.get("prompt_tokens", 0) + pt,
            "completion_tokens": state.get("completion_tokens", 0) + ct,
            "model": model_name,
        }

    async def run(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        thread_id: str | None = None,
        execution_id: str | None = None,
    ) -> dict[str, Any]:
        """运行一次只读对话轮次并返回聚合结果。"""
        self._execution_id = str(execution_id or thread_id or "")
        self._last_finish_reason = ""
        initial: ChatGraphState = {
            "messages": [dict(m) for m in messages],
            "pending_tool_calls": [],
            "content": "",
            "reasoning": "",
            "tool_records": [],
            "cards": [],
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "model": self._client.model,
            "step_count": 0,
            "tool_call_count": 0,
            "cancelled": False,
        }
        recursion_limit = 1000 if self._max_steps <= 0 else self._max_steps * 2 + 4
        config: dict[str, Any] = {"recursion_limit": recursion_limit}
        if thread_id:
            config["configurable"] = {"thread_id": thread_id}
        started = time.perf_counter()
        final_state = dict(await self._compiled.ainvoke(initial, config=config))
        if (
            not final_state.get("cancelled")
            and not str(final_state.get("content") or "").strip()
            and final_state.get("tool_records")
        ):
            pending_left = bool(final_state.get("pending_tool_calls"))
            hit_cap = pending_left and (
                (
                    self._max_tool_calls > 0
                    and int(final_state.get("tool_call_count") or 0) >= self._max_tool_calls
                )
                or (
                    self._max_steps > 0
                    and int(final_state.get("step_count") or 0) >= self._max_steps
                )
            )
            patch = await self._summarize_after_cap(final_state, hit_cap=hit_cap)  # type: ignore[arg-type]
            final_state.update(patch)
        elif (
            not final_state.get("cancelled")
            and not str(final_state.get("content") or "").strip()
            and not final_state.get("tool_records")
        ):
            model_name = str(final_state.get("model") or self._client.model)
            reasoning_text = str(final_state.get("reasoning") or "")
            finish_reason = self._last_finish_reason or "unknown"
            prompt_tokens = int(final_state.get("prompt_tokens") or 0)
            completion_tokens = int(final_state.get("completion_tokens") or 0)
            logger.warning(
                "chat.empty_reply",
                execution_id=self._execution_id,
                model=model_name,
                finish_reason=finish_reason,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                reasoning_len=len(reasoning_text),
            )
            if reasoning_text:
                hint = (
                    f"⚠️ 本轮模型 `{model_name}` 仅返回了思考过程，未输出正文或工具调用"
                    f"（`finish_reason={finish_reason}`，`completion_tokens={completion_tokens}`）。\n\n"
                    "常见原因：上游代理/网关改写或丢弃了 OpenAI `tool_calls`"
                    "（例如将工具重定向到 `ToolSearch` 等非本地工具），或流式工具调用兼容异常。\n\n"
                    "建议：\n"
                    "1. 在「模型配置」中将 `chat` 任务切换至支持标准 OpenAI `tools` + SSE 的模型/直连接口；\n"
                    "2. 若必须使用当前代理，尝试关闭该模型的「流式输出」或「工具调用」（启用 JSON 降级协议）后重试。"
                )
            else:
                hint = (
                    f"⚠️ 本轮模型 `{model_name}` 未返回任何正文或工具调用"
                    f"（`finish_reason={finish_reason}`，`completion_tokens={completion_tokens}`）。"
                    "请检查模型供应商/代理状态，或在「模型配置」中切换模型后重试。"
                )
            await self._send({"type": "delta", "text": hint})
            final_state["content"] = hint
        latency_ms = int((time.perf_counter() - started) * 1000)
        return {
            "content": str(final_state.get("content") or ""),
            "reasoning": str(final_state.get("reasoning") or ""),
            "tool_calls": list(final_state.get("tool_records") or []),
            "cards": list(final_state.get("cards") or []),
            "prompt_tokens": int(final_state.get("prompt_tokens") or 0),
            "completion_tokens": int(final_state.get("completion_tokens") or 0),
            "model": str(final_state.get("model") or self._client.model),
            "latency_ms": latency_ms,
            "cancelled": bool(final_state.get("cancelled")),
        }


__all__ = ["EventEmitter", "ReadonlyChatGraph"]
