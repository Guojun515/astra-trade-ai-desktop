"""对话模式核心运行时（按职责拆分为 memories/actions/tools/media/serializers 子模块）。"""

from __future__ import annotations

import asyncio
import shutil
from collections.abc import Awaitable, Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import structlog

from astra_trade.backend.infra.db import get_sessionmaker
from astra_trade.backend.modules.agent.chat.engine import (
    ReadonlyChatGraph,
    build_llm_messages,
    build_param_glossary,
    build_system_prompt,
    compact_history_locally,
    format_memories_prompt,
    should_compact,
)
from astra_trade.backend.modules.agent.chat.service.action_service import ChatActionManager
from astra_trade.backend.modules.agent.chat.service.chat_actions import ChatActionsMixin
from astra_trade.backend.modules.agent.chat.service.chat_media_prompts import ChatMediaPromptsMixin
from astra_trade.backend.modules.agent.chat.service.chat_memories import ChatMemoriesMixin
from astra_trade.backend.modules.agent.chat.service.chat_serializers import (
    _attachment_to_dict,
    _export_to_dict,
    _message_to_dict,
    _session_to_dict,
)
from astra_trade.backend.modules.agent.chat.service.chat_tools_builder import ChatToolsBuilderMixin
from astra_trade.backend.modules.agent.chat.service.permission_service import (
    ChatLimits,
    ChatRateAndBudgetGuard,
    normalize_permission_mode,
)
from astra_trade.backend.modules.agent.prompts import PromptService
from astra_trade.backend.modules.agent.repository import AgentRepository, ChatRepository
from astra_trade.backend.modules.llm.adapters import ChatLlmClient, create_chat_llm_client
from astra_trade.backend.modules.llm.models.dto import AIModelConfig, AIProviderConfig
from astra_trade.backend.modules.llm.service import (
    ModelConfigService,
    ProviderConfigService,
    TaskBindingConfigService,
)
from astra_trade.backend.modules.system.service import (
    list_setting_registry,
    system_config_repository,
)
from astra_trade.common.config import Settings, get_settings
from astra_trade.common.utils.ids import new_id
from astra_trade.common.utils.time import utc_now_ms

logger = structlog.get_logger(__name__)

EventCallback = Callable[[dict[str, Any]], Awaitable[None]]
ChatClientFactory = Callable[[AIProviderConfig, AIModelConfig], ChatLlmClient]


class ChatRuntime(
    ChatMemoriesMixin,
    ChatActionsMixin,
    ChatToolsBuilderMixin,
    ChatMediaPromptsMixin,
):
    """AI 助手对话运行时：独立于自动研判开关 ``agent_config.enabled``。"""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        session_factory: Any | None = None,
        prompt_provider: PromptService | None = None,
        chat_client_factory: ChatClientFactory | None = None,
        io_timeout_seconds: float = 30.0,
        max_workers: int = 2,
    ) -> None:
        """创建对话运行时实例。"""
        self.settings = settings or get_settings()
        self._session_factory = session_factory or get_sessionmaker()
        self._repo = ChatRepository(self._session_factory)
        self._sys_config = system_config_repository(self._session_factory)
        self._models = ModelConfigService(self._session_factory)
        self._providers = ProviderConfigService(self._session_factory)
        self._bindings = TaskBindingConfigService(self._session_factory)
        self._prompt_provider = prompt_provider
        self._client_factory = chat_client_factory or create_chat_llm_client
        self._io_timeout = io_timeout_seconds
        self._executor = ThreadPoolExecutor(
            max_workers=max(1, max_workers),
            thread_name_prefix="astra-chat-io",
        )
        self._trading_service_provider: Any = None
        self._intel_runtime: Any = None
        self._subscribers: dict[str, set[EventCallback]] = {}
        self._run_cancels: dict[str, asyncio.Event] = {}
        self._run_tasks: dict[str, asyncio.Task[None]] = {}
        self._checkpointer_cm: Any = None
        self._checkpointer: Any = None
        self._chat_root = self.settings.data_dir / "chat"
        self.attachments_dir = self._chat_root / "attachments"
        self.datasets_dir = self._chat_root / "datasets"
        self.exports_dir = self._chat_root / "exports"
        self.limits = ChatLimits()
        self.budget_guard = ChatRateAndBudgetGuard(self.limits)
        self.action_manager = ChatActionManager(guard=self.budget_guard)
        self.tool_overrides: dict[str, str] = {}
        self._memories: list[dict[str, Any]] = []

    def attach_services(
        self,
        *,
        trading_service: Any = None,
        intel_runtime: Any = None,
    ) -> None:
        """注入进程内交易与舆情服务。"""
        self._trading_service_provider = trading_service
        self._intel_runtime = intel_runtime

    async def start(self) -> None:
        """初始化对话目录、加载持久化对话设置与 LangGraph SQLite Checkpointer。"""
        for d in (self.attachments_dir, self.datasets_dir, self.exports_dir):
            d.mkdir(parents=True, exist_ok=True)
        await self._load_persisted_chat_settings()
        await self._load_persisted_chat_memories()
        if self._checkpointer is not None:
            return
        try:
            from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

            db_path = str(self.settings.database_path)
            cm = AsyncSqliteSaver.from_conn_string(db_path)
            saver = await cm.__aenter__()
            await saver.setup()
            self._checkpointer_cm = cm
            self._checkpointer = saver
            logger.info("chat.checkpointer_ready", db_path=db_path)
        except Exception as exc:
            logger.warning("chat.checkpointer_fallback_memory", error=str(exc))
            self._checkpointer_cm = None
            self._checkpointer = None

    async def stop(self) -> None:
        """取消在途对话、关闭 Checkpointer 与受限线程池。"""
        for ev in list(self._run_cancels.values()):
            ev.set()
        tasks = list(self._run_tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._run_tasks.clear()
        self._run_cancels.clear()
        if self._checkpointer_cm is not None:
            try:
                await self._checkpointer_cm.__aexit__(None, None, None)
            except Exception:
                logger.warning("chat.checkpointer_close_failed")
            self._checkpointer_cm = None
            self._checkpointer = None
        self._executor.shutdown(wait=False)

    async def run_in_pool(self, func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """在受限线程池（默认 2 线程）+ 超时保护下运行阻塞解析/导出任务。"""
        loop = asyncio.get_running_loop()
        coro = loop.run_in_executor(self._executor, lambda: func(*args, **kwargs))
        return await asyncio.wait_for(coro, timeout=self._io_timeout)

    def subscribe(self, session_id: str, callback: EventCallback) -> None:
        """注册指定会话的实时事件订阅回调。"""
        self._subscribers.setdefault(session_id, set()).add(callback)

    def unsubscribe(self, session_id: str, callback: EventCallback) -> None:
        """移除实时事件订阅回调。"""
        bucket = self._subscribers.get(session_id)
        if not bucket:
            return
        bucket.discard(callback)
        if not bucket:
            self._subscribers.pop(session_id, None)

    async def _emit(self, session_id: str, run_id: str, event: dict[str, Any]) -> None:
        payload = {"session_id": session_id, "run_id": run_id, **event}
        callbacks = list(self._subscribers.get(session_id, ()))
        for cb in callbacks:
            try:
                await cb(payload)
            except Exception:
                logger.debug("chat.emit_subscriber_failed", session_id=session_id)

    async def list_sessions(
        self,
        *,
        include_archived: bool = False,
        search: str = "",
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """列出会话。"""
        rows = await self._repo.list_sessions(
            include_archived=include_archived,
            search=search,
            limit=limit,
        )
        return [_session_to_dict(r) for r in rows]

    async def create_session(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """创建会话（默认使用全局权限档位，缺省为 ``ask``）。"""
        perm = normalize_permission_mode(
            str(body.get("permission_mode") or self.limits.default_permission_mode)
        )
        row = await self._repo.create_session(
            title=str(body.get("title") or "新对话"),
            exchange_id=int(body.get("exchange_id") or 0),
            account_id=int(body.get("account_id") or 0),
            account_label=str(body.get("account_label") or ""),
            trade_env="live" if str(body.get("trade_env") or "demo") == "live" else "demo",
            model_id=str(body.get("model_id") or ""),
            permission_mode=perm,
        )
        return _session_to_dict(row)

    async def get_session_detail(self, session_id: str) -> dict[str, Any] | None:
        """获取会话及消息/附件/导出列表。"""
        sess = await self._repo.get_session(session_id)
        if sess is None:
            return None
        messages = await self._repo.list_messages(session_id)
        attachments = await self._repo.list_attachments(session_id)
        exports = await self._repo.list_exports(session_id)
        return {
            **_session_to_dict(sess),
            "messages": [_message_to_dict(m) for m in messages],
            "attachments": [_attachment_to_dict(a) for a in attachments],
            "exports": [_export_to_dict(e) for e in exports],
        }

    async def update_session(
        self, session_id: str, body: Mapping[str, Any]
    ) -> dict[str, Any] | None:
        """更新会话标题、置顶、归档、模型、三档权限模式或激活的 Skill 列表。"""
        perm = (
            normalize_permission_mode(str(body["permission_mode"]))
            if "permission_mode" in body and body["permission_mode"] is not None
            else None
        )
        raw_skills = body.get("active_skills")
        active_skills = (
            [str(s).strip() for s in raw_skills if str(s).strip()]
            if isinstance(raw_skills, list)
            else None
        )
        row = await self._repo.update_session(
            session_id,
            title=str(body["title"]) if "title" in body and body["title"] is not None else None,
            pinned=bool(body["pinned"]) if "pinned" in body else None,
            archived=bool(body["archived"]) if "archived" in body else None,
            model_id=str(body["model_id"]) if "model_id" in body else None,
            permission_mode=perm,
            active_skills=active_skills,
        )
        return _session_to_dict(row) if row is not None else None

    async def delete_session(self, session_id: str) -> bool:
        """删除会话及关联记录与磁盘附件。"""
        ok = await self._repo.delete_session(session_id)
        if ok:
            att_dir = self.attachments_dir / session_id
            if att_dir.exists():
                shutil.rmtree(att_dir, ignore_errors=True)
        return ok

    async def start_message_run(
        self,
        session_id: str,
        content: str,
        *,
        attachment_ids: list[str] | None = None,
        model_id: str | None = None,
        reasoning_effort: str | None = None,
    ) -> dict[str, Any]:
        """写入用户消息并异步启动只读对话轮次，立即返回 ``run_id``。"""
        text = (content or "").strip()
        if not text:
            raise ValueError("消息内容不能为空")
        sess = await self._repo.get_session(session_id)
        if sess is None:
            raise KeyError(f"会话不存在: {session_id}")

        turn_active_skills = tuple(sess.active_skills)
        skill_cards = await self._resolve_active_skill_cards(turn_active_skills)
        att_cards = await self._resolve_attachment_cards(session_id, attachment_ids)
        user_msg = await self._repo.append_message(
            session_id=session_id,
            role="user",
            content=text,
            attachments=[{"attachment_id": aid} for aid in (attachment_ids or [])],
            cards=[*skill_cards, *att_cards],
            status="done",
        )
        new_title = text.replace("\n", " ")[:28] if sess.title == "新对话" else None
        if new_title is not None or turn_active_skills:
            await self._repo.update_session(
                session_id,
                title=new_title,
                active_skills=[] if turn_active_skills else None,
            )

        run_id = new_id("run")
        cancel_event = asyncio.Event()
        self._run_cancels[run_id] = cancel_event
        task = asyncio.create_task(
            self._execute_run(
                session_id=session_id,
                run_id=run_id,
                preferred_model_id=model_id or sess.model_id,
                reasoning_effort=str(reasoning_effort or "").strip().lower(),
                active_skills=turn_active_skills,
                cancel_event=cancel_event,
            ),
            name=f"astra-chat-{run_id}",
        )
        self._run_tasks[run_id] = task
        return {
            "run_id": run_id,
            "session_id": session_id,
            "user_message": _message_to_dict(user_msg),
        }

    def cancel_run(self, run_id: str) -> bool:
        """请求取消进行中的对话轮次。"""
        event = self._run_cancels.get(run_id)
        if event is None:
            return False
        event.set()
        return True

    async def wait_run(self, run_id: str) -> None:
        """等待指定后台轮次结束（主要用于测试）。"""
        task = self._run_tasks.get(run_id)
        if task is not None:
            await task

    async def _execute_run(
        self,
        *,
        session_id: str,
        run_id: str,
        preferred_model_id: str,
        reasoning_effort: str = "",
        active_skills: tuple[str, ...] = (),
        cancel_event: asyncio.Event,
    ) -> None:
        started_ms = utc_now_ms()
        try:
            sess = await self._repo.get_session(session_id)
            if sess is None:
                return
            model_cfg, client = await self._resolve_model_and_client(preferred_model_id)
            history = await self._repo.list_messages(session_id)
            summary = sess.summary
            if should_compact(history):
                summary = compact_history_locally(summary, history)
                await self._repo.update_session(session_id, summary=summary)
            attachments = await self._repo.list_attachments(session_id)
            skills_prompt = await self._compose_active_skills_prompt(active_skills)
            param_glossary = build_param_glossary(list_setting_registry())
            memories_prompt = format_memories_prompt(self._memories, account_id=sess.account_id)
            system_prompt = build_system_prompt(
                self._compose_base_prompt() + skills_prompt,
                account_label=sess.account_label,
                trade_env=sess.trade_env,
                permission_mode=sess.permission_mode,
                summary=summary,
                attachments=attachments,
                param_glossary=param_glossary,
                memories_prompt=memories_prompt,
            )
            max_hist = max(4000, int(model_cfg.context_window * 0.6))
            llm_messages = build_llm_messages(
                system_prompt,
                history,
                max_history_tokens=max_hist,
            )
            vision_note = await self._attach_multimodal_images(
                llm_messages,
                history,
                attachments,
                supports_vision=bool(model_cfg.supports_vision),
            )
            if vision_note:
                llm_messages[0]["content"] = f"{llm_messages[0]['content']}\n\n{vision_note}"
            tool_service = self._build_tool_service(
                session_id,
                permission_mode=sess.permission_mode,
                account_id=sess.account_id,
                exchange_id=sess.exchange_id,
                trade_env=sess.trade_env,
            )

            async def _on_event(ev: dict[str, Any]) -> None:
                await self._emit(session_id, run_id, ev)

            agent_repo = AgentRepository(self._session_factory)
            exchange_id = int(sess.exchange_id or 0)
            account_id = int(sess.account_id or 0)
            account_label = str(sess.account_label or "")

            async def _on_model_call(payload: dict[str, Any]) -> None:
                """持久化对话模型调用，供模型日志与 Token 统计统一展示。"""
                await agent_repo.add_model_call(
                    **payload,
                    exchange_id=exchange_id,
                    account_id=account_id,
                    account_label=account_label,
                )

            from astra_trade.backend.modules.llm.service import resolve_reasoning_effort

            effective_effort = resolve_reasoning_effort(
                reasoning_effort,
                allowed=model_cfg.reasoning_efforts,
                default=model_cfg.default_reasoning_effort,
            )
            tool_cap = self.limits.max_tool_calls_per_turn
            graph = ReadonlyChatGraph(
                client=client,
                tool_service=tool_service,
                permission_mode=sess.permission_mode,
                max_tool_calls=tool_cap,
                max_steps=0 if tool_cap <= 0 else max(8, tool_cap),
                max_tokens=model_cfg.max_tokens,
                temperature=float(model_cfg.temperature),
                supports_tools=bool(model_cfg.supports_tools),
                supports_stream=bool(model_cfg.supports_stream),
                reasoning_effort=effective_effort,
                checkpointer=self._checkpointer,
                emit=_on_event,
                cancel_event=cancel_event,
                model_id=model_cfg.model_id,
                on_model_call=_on_model_call,
            )
            result = await graph.run(
                llm_messages,
                thread_id=f"{session_id}:{run_id}",
                execution_id=run_id,
            )
            status = "cancelled" if result["cancelled"] else "done"
            saved = await self._repo.append_message(
                session_id=session_id,
                role="assistant",
                content=result["content"],
                reasoning=result["reasoning"],
                tool_calls=result["tool_calls"],
                cards=result["cards"],
                model_id=model_cfg.model_id,
                model=result["model"],
                prompt_tokens=result["prompt_tokens"],
                completion_tokens=result["completion_tokens"],
                latency_ms=result["latency_ms"],
                status=status,
            )
            await self._emit(
                session_id,
                run_id,
                {"type": "message_done", "message": _message_to_dict(saved)},
            )
        except asyncio.CancelledError:
            await self._emit(session_id, run_id, {"type": "error", "error": "已停止生成"})
            raise
        except Exception as exc:
            logger.exception("chat.run_failed", session_id=session_id, run_id=run_id)
            saved = await self._repo.append_message(
                session_id=session_id,
                role="assistant",
                content="",
                latency_ms=max(0, utc_now_ms() - started_ms),
                status="error",
                error=str(exc),
            )
            await self._emit(
                session_id,
                run_id,
                {
                    "type": "error",
                    "error": str(exc),
                    "message": _message_to_dict(saved),
                },
            )
        finally:
            self._run_cancels.pop(run_id, None)
            self._run_tasks.pop(run_id, None)


__all__ = ["ChatClientFactory", "ChatRuntime", "EventCallback"]
