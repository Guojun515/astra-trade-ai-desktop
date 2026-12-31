"""对话模式核心运行时（独立于 ``agent_config.enabled``，受限线程池执行解析与导出）。"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import shutil
from collections.abc import Awaitable, Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any

import structlog

from astra_trade.backend.infra.db import get_sessionmaker
from astra_trade.backend.modules.agent.chat.common import L4_BLOCKED_SETTING_KEYS
from astra_trade.backend.modules.agent.chat.common.docs import (
    IMAGE_EXTENSIONS,
    IMAGE_MIME_TYPES,
    MAX_FILE_BYTES,
    SUPPORTED_EXTENSIONS,
    DocumentParseError,
    is_image_ext,
    parse_document,
)
from astra_trade.backend.modules.agent.chat.common.skills import (
    SkillManifestError,
    load_skill_body,
)
from astra_trade.backend.modules.agent.chat.engine import (
    ReadonlyChatGraph,
    build_llm_messages,
    build_param_glossary,
    build_system_prompt,
    compact_history_locally,
    format_memories_prompt,
    list_slash_commands,
    should_compact,
)
from astra_trade.backend.modules.agent.chat.service.action_service import (
    ActionStateError,
    ChatActionManager,
)
from astra_trade.backend.modules.agent.chat.service.permission_service import (
    ChatLimits,
    ChatRateAndBudgetGuard,
    normalize_permission_mode,
)
from astra_trade.backend.modules.agent.chat.service.skill_service import SkillService
from astra_trade.backend.modules.agent.models.dto import (
    ChatAttachmentRecord,
    ChatExportRecord,
    ChatMessageRecord,
    ChatSessionRecord,
)
from astra_trade.backend.modules.agent.prompts import PromptComposer, PromptService
from astra_trade.backend.modules.agent.repository import (
    AgentRepository,
    ChatRepository,
    SignalRepository,
)
from astra_trade.backend.modules.agent.tools import ChatToolDeps, build_tool_registry
from astra_trade.backend.modules.agent.tools.common import ToolDefinition, ToolError, ToolRegistry
from astra_trade.backend.modules.agent.tools.service import ToolService
from astra_trade.backend.modules.llm.adapters import (
    ChatLlmClient,
    create_chat_llm_client,
)
from astra_trade.backend.modules.llm.models.dto import AIModelConfig, AIProviderConfig
from astra_trade.backend.modules.llm.service import (
    AgentConfigService,
    ModelConfigService,
    ProviderConfigService,
    TaskBindingConfigService,
)
from astra_trade.backend.modules.system.service import (
    list_setting_registry,
    record_config_change,
    system_config_repository,
    validate_and_classify_setting,
)
from astra_trade.common.config import Settings, get_settings
from astra_trade.common.domain.ai_tasks import TASK_CHAT
from astra_trade.common.utils.ids import new_id
from astra_trade.common.utils.time import utc_now_ms

logger = structlog.get_logger(__name__)

EventCallback = Callable[[dict[str, Any]], Awaitable[None]]
ChatClientFactory = Callable[[AIProviderConfig, AIModelConfig], ChatLlmClient]

DEFAULT_FALLBACK_PROMPT = (
    "你是 AstraTrade AI 对话助手（只读模式）。"
    "请使用中文清晰回答行情、账户、持仓、策略与文档分析问题，禁止编造数据。"
)

_SETUP_FIELD_ALIASES: dict[str, str] = {"min_net_rr": "min_rr"}
_SETUP_GATE_OVERRIDE_FIELDS: frozenset[str] = frozenset(
    {"enabled_gates", "min_headroom_r", "risk_per_trade_pct"}
)


def _read_setup_setting(cur_setup: Mapping[str, Any], field_name: str) -> tuple[bool, Any]:
    """按 settings_registry 字段名读取 ``setup_config`` 顶层或 ``gate_overrides`` 嵌套值。"""
    if field_name in _SETUP_GATE_OVERRIDE_FIELDS:
        raw_ov = cur_setup.get("gate_overrides")
        ov = raw_ov if isinstance(raw_ov, Mapping) else {}
        return True, ov.get(field_name)
    target = _SETUP_FIELD_ALIASES.get(field_name, field_name)
    if target in cur_setup:
        return True, cur_setup.get(target)
    return False, None


def _build_setup_setting_update(
    cur_setup: Mapping[str, Any], field_name: str, new_value: Any
) -> dict[str, Any]:
    """按 settings_registry 字段名构造 ``SignalRepository.update_setup_config`` 更新字典。"""
    if field_name in _SETUP_GATE_OVERRIDE_FIELDS:
        raw_ov = cur_setup.get("gate_overrides")
        ov = dict(raw_ov) if isinstance(raw_ov, Mapping) else {}
        ov[field_name] = new_value
        return {"gate_overrides": ov}
    target = _SETUP_FIELD_ALIASES.get(field_name, field_name)
    return {target: new_value}


def _session_to_dict(row: ChatSessionRecord) -> dict[str, Any]:
    return {
        "session_id": row.session_id,
        "title": row.title,
        "pinned": row.pinned,
        "archived": row.archived,
        "exchange_id": row.exchange_id,
        "account_id": row.account_id,
        "account_label": row.account_label,
        "trade_env": row.trade_env,
        "model_id": row.model_id,
        "permission_mode": row.permission_mode,
        "active_skills": list(row.active_skills),
        "summary": row.summary,
        "token_used": row.token_used,
        "created_at_ms": row.created_at_ms,
        "updated_at_ms": row.updated_at_ms,
    }


def _message_to_dict(row: ChatMessageRecord) -> dict[str, Any]:
    return {
        "message_id": row.message_id,
        "session_id": row.session_id,
        "role": row.role,
        "content": row.content,
        "reasoning": row.reasoning,
        "tool_calls": row.tool_calls,
        "tool_call_id": row.tool_call_id,
        "attachments": row.attachments,
        "cards": row.cards,
        "model_id": row.model_id,
        "model": row.model,
        "prompt_tokens": row.prompt_tokens,
        "completion_tokens": row.completion_tokens,
        "latency_ms": row.latency_ms,
        "status": row.status,
        "error": row.error,
        "created_at_ms": row.created_at_ms,
    }


def _attachment_to_dict(row: ChatAttachmentRecord) -> dict[str, Any]:
    return {
        "attachment_id": row.attachment_id,
        "session_id": row.session_id,
        "filename": row.filename,
        "mime_type": row.mime_type,
        "file_ext": row.file_ext,
        "size_bytes": row.size_bytes,
        "parse_status": row.parse_status,
        "parse_error": row.parse_error,
        "chunk_count": row.chunk_count,
        "char_count": row.char_count,
        "created_at_ms": row.created_at_ms,
    }


def _export_to_dict(row: ChatExportRecord) -> dict[str, Any]:
    return {
        "export_id": row.export_id,
        "session_id": row.session_id,
        "format": row.format,
        "title": row.title,
        "file_path": row.file_path,
        "size_bytes": row.size_bytes,
        "row_count": row.row_count,
        "redacted": row.redacted,
        "created_at_ms": row.created_at_ms,
    }


class ChatRuntime:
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

    # ---------- 订阅与事件分发 ----------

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

    # ---------- 会话 CRUD ----------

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

    async def _load_persisted_chat_settings(self) -> None:
        """从 ``sys_config`` 恢复上次保存的对话设置。"""
        try:
            raw = await self._sys_config.get("chat.settings")
        except Exception as exc:
            logger.warning("chat.settings_load_failed", error=str(exc))
            return
        if not raw:
            return
        try:
            data = json.loads(raw)
        except Exception:
            logger.warning("chat.settings_invalid_json")
            return
        if isinstance(data, Mapping):
            self.update_chat_settings(data)

    def get_chat_settings(self) -> dict[str, Any]:
        """读取对话全局设置（预算、频率、保留天数、隐私与规则覆写）。"""
        return {**self.limits.to_dict(), "tool_overrides": dict(self.tool_overrides)}

    def update_chat_settings(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """更新内存中的对话全局设置（0 表示不限制，不设最大值上限）。"""
        if "default_permission_mode" in body:
            self.limits.default_permission_mode = normalize_permission_mode(
                str(body["default_permission_mode"])
            )
        if "daily_token_budget" in body:
            self.limits.daily_token_budget = max(0, int(body["daily_token_budget"]))
        if "session_token_budget" in body:
            self.limits.session_token_budget = max(0, int(body["session_token_budget"]))
        if "max_tool_calls_per_turn" in body:
            self.limits.max_tool_calls_per_turn = max(0, int(body["max_tool_calls_per_turn"]))
        if "max_l3_per_hour" in body:
            self.limits.max_l3_per_hour = max(0, int(body["max_l3_per_hour"]))
        if "privacy_local_only" in body:
            self.limits.privacy_local_only = bool(body["privacy_local_only"])
        if "privacy_mask_amounts" in body:
            self.limits.privacy_mask_amounts = bool(body["privacy_mask_amounts"])
        retention = body.get("retention_days")
        if isinstance(retention, Mapping):
            if "attachments" in retention:
                self.limits.retention_days_attachments = max(1, int(retention["attachments"]))
            if "datasets" in retention:
                self.limits.retention_days_datasets = max(1, int(retention["datasets"]))
            if "exports" in retention:
                self.limits.retention_days_exports = max(1, int(retention["exports"]))
        overrides = body.get("tool_overrides")
        if isinstance(overrides, Mapping):
            self.tool_overrides = {
                str(k): str(v).lower()
                for k, v in overrides.items()
                if str(v).lower() in {"allow", "ask", "deny"}
            }
        return self.get_chat_settings()

    async def save_chat_settings(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """更新并持久化对话全局设置到 ``sys_config``。"""
        data = self.update_chat_settings(body)
        await self._sys_config.set(
            "chat.settings",
            json.dumps(data, ensure_ascii=False),
            description="对话全局设置（预算、频率上限与隐私）",
        )
        return data

    # ---------- 用户长期记忆（偏好/输出格式/交易习惯） ----------

    _LEGACY_DEFAULT_FIELD_FORMAT = "系统字段输出格式：标题（字段）"
    _DEFAULT_FIELD_FORMAT_MEMORY = (
        "输出风格：以自然、简洁的中文叙述为主，避免把中英文代码字段名重复堆在同一句里；"
        "仅在用户核对或修改具体配置项时，在对应项首次出现处标注一次「中文名（字段名）」。"
    )
    _DEFAULT_MEMORIES: tuple[dict[str, Any], ...] = (
        {
            "memory_id": "mem_default_field_format",
            "category": "output_format",
            "content": _DEFAULT_FIELD_FORMAT_MEMORY,
            "scope": "global",
            "account_id": 0,
            "enabled": True,
        },
    )

    async def _load_persisted_chat_memories(self) -> None:
        """从 ``sys_config`` 恢复上次保存的长期记忆；首次初始化时写入默认词条。"""
        try:
            raw = await self._sys_config.get("chat.memories")
        except Exception as exc:
            logger.warning("chat.memories_load_failed", error=str(exc))
            return
        if raw is None:
            now_ms = utc_now_ms()
            self._memories = [
                {**item, "created_at_ms": now_ms, "updated_at_ms": now_ms}
                for item in self._DEFAULT_MEMORIES
            ]
            try:
                await self._persist_chat_memories()
            except Exception as exc:
                logger.warning("chat.memories_seed_failed", error=str(exc))
            return
        if not raw:
            self._memories = []
            return
        try:
            data = json.loads(raw)
        except Exception:
            logger.warning("chat.memories_invalid_json")
            return
        if isinstance(data, list):
            self._memories = [dict(item) for item in data if isinstance(item, Mapping)]
            # 旧版默认记忆强制每个字段都写「标题（字段）」，导致正文中英文重复；仅迁移默认词条本身。
            migrated = False
            now_ms = utc_now_ms()
            for item in self._memories:
                if (
                    str(item.get("memory_id") or "") == "mem_default_field_format"
                    and str(item.get("content") or "").strip() == self._LEGACY_DEFAULT_FIELD_FORMAT
                ):
                    item["content"] = self._DEFAULT_FIELD_FORMAT_MEMORY
                    item["updated_at_ms"] = now_ms
                    migrated = True
            if migrated:
                try:
                    await self._persist_chat_memories()
                except Exception as exc:
                    logger.warning("chat.memories_migrate_failed", error=str(exc))

    async def _persist_chat_memories(self) -> None:
        await self._sys_config.set(
            "chat.memories",
            json.dumps(self._memories, ensure_ascii=False),
            description="对话用户长期记忆（偏好、输出格式与交易习惯）",
        )

    def list_memories(self) -> list[dict[str, Any]]:
        """列出全部长期记忆（最新更新在前）。"""
        return sorted(
            (dict(item) for item in self._memories),
            key=lambda x: int(x.get("updated_at_ms") or x.get("created_at_ms") or 0),
            reverse=True,
        )

    async def create_memory(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """新增一条长期记忆并持久化。"""
        content = str(body.get("content") or "").strip()
        if not content:
            raise ValueError("记忆内容不能为空")
        category = str(body.get("category") or "preference").strip() or "preference"
        scope = "account" if str(body.get("scope") or "global").strip() == "account" else "global"
        account_id = int(body.get("account_id") or 0) if scope == "account" else 0
        now_ms = utc_now_ms()
        record: dict[str, Any] = {
            "memory_id": new_id("mem"),
            "category": category,
            "content": content,
            "scope": scope,
            "account_id": account_id,
            "enabled": bool(body.get("enabled", True)),
            "created_at_ms": now_ms,
            "updated_at_ms": now_ms,
        }
        self._memories.append(record)
        await self._persist_chat_memories()
        return dict(record)

    async def update_memory(self, memory_id: str, body: Mapping[str, Any]) -> dict[str, Any]:
        """更新指定长期记忆并持久化。"""
        target = next((m for m in self._memories if m.get("memory_id") == memory_id), None)
        if target is None:
            raise KeyError(f"记忆不存在: {memory_id}")
        if "content" in body:
            content = str(body.get("content") or "").strip()
            if not content:
                raise ValueError("记忆内容不能为空")
            target["content"] = content
        if "category" in body:
            target["category"] = str(body.get("category") or "preference").strip() or "preference"
        if "scope" in body:
            scope = (
                "account" if str(body.get("scope") or "global").strip() == "account" else "global"
            )
            target["scope"] = scope
            if scope == "global":
                target["account_id"] = 0
        if "account_id" in body and target.get("scope") == "account":
            target["account_id"] = int(body.get("account_id") or 0)
        if "enabled" in body:
            target["enabled"] = bool(body.get("enabled"))
        target["updated_at_ms"] = utc_now_ms()
        await self._persist_chat_memories()
        return dict(target)

    async def delete_memory(self, memory_id: str) -> bool:
        """删除指定长期记忆并持久化。"""
        before = len(self._memories)
        self._memories = [m for m in self._memories if m.get("memory_id") != memory_id]
        if len(self._memories) == before:
            return False
        await self._persist_chat_memories()
        return True

    def list_commands(self) -> list[dict[str, str]]:
        """返回内置斜杠快捷指令列表。"""
        return list_slash_commands()

    async def _apply_setting_change(
        self,
        config_key: str,
        new_value: Any,
        *,
        reason: str = "",
        actor: str = "agent_chat",
        exchange_id: int = 0,
        account_id: int = 0,
    ) -> dict[str, Any]:
        """校验并真实写入 ``risk.*`` / ``agent.*`` / ``setup.*`` / ``chat.*`` 配置项（硬禁 L4 项）。"""
        key = (config_key or "").strip()
        if key in L4_BLOCKED_SETTING_KEYS or key in {"risk.max_leverage", "risk.global_stop"}:
            raise ValueError(f"安全底线禁止修改配置项: {key}")
        provider = self._trading_service_provider
        trading_service = provider() if callable(provider) else provider
        old_value: Any = None
        saved_value: Any = new_value

        if key.startswith("risk."):
            field_name = key[len("risk.") :]
            if trading_service is None or not hasattr(trading_service, "update_risk_config"):
                raise ValueError("交易服务未挂载风控配置更新能力")
            current = await trading_service.get_risk_config()
            old_value = current.get(field_name)
            updated = await trading_service.update_risk_config(
                {field_name: new_value}, updated_by=actor
            )
            saved_value = updated.get(field_name, new_value)
        elif key.startswith("agent."):
            field_name = key[len("agent.") :]
            cfg_svc = AgentConfigService(self._session_factory)
            cfg = await cfg_svc.get()
            if not hasattr(cfg, field_name):
                raise ValueError(f"不支持的 Agent 配置项: {key}")
            old_value = getattr(cfg, field_name)
            coerced: Any = new_value
            if field_name == "enabled":
                coerced = bool(new_value)
            elif field_name == "max_tool_calls":
                coerced = max(1, int(new_value))
            elif field_name == "interval_seconds":
                from decimal import Decimal

                coerced = Decimal(str(new_value))
            elif field_name == "symbols":
                coerced = tuple(str(s).strip().upper() for s in (new_value or []) if str(s).strip())
            updated_cfg = await cfg_svc.save(replace(cfg, **{field_name: coerced}))
            saved_value = getattr(updated_cfg, field_name)
            if isinstance(saved_value, tuple):
                saved_value = list(saved_value)
        elif key.startswith("setup."):
            field_name = key[len("setup.") :]
            sig_repo = SignalRepository(self._session_factory)
            cur_setup = await sig_repo.get_setup_config(
                exchange_id=exchange_id, account_id=account_id
            )
            supported, old_value = _read_setup_setting(cur_setup, field_name)
            if not supported:
                raise ValueError(f"不支持的机会引擎配置项: {key}")
            updates = _build_setup_setting_update(cur_setup, field_name, new_value)
            if field_name in {"trend_timeframe", "structure_timeframe", "trigger_timeframe"}:
                tf_order = {"15m": 15, "30m": 30, "1h": 60, "4h": 240, "1d": 1440, "1w": 10080}
                merged_tfs = {
                    "trend_timeframe": str(
                        updates.get("trend_timeframe") or cur_setup.get("trend_timeframe") or "1d"
                    ),
                    "structure_timeframe": str(
                        updates.get("structure_timeframe")
                        or cur_setup.get("structure_timeframe")
                        or "4h"
                    ),
                    "trigger_timeframe": str(
                        updates.get("trigger_timeframe")
                        or cur_setup.get("trigger_timeframe")
                        or "1h"
                    ),
                }
                t_m = tf_order.get(merged_tfs["trigger_timeframe"], 0)
                s_m = tf_order.get(merged_tfs["structure_timeframe"], 0)
                d_m = tf_order.get(merged_tfs["trend_timeframe"], 0)
                if not (0 < t_m < s_m <= d_m):
                    raise ValueError(
                        "周期层级须满足 触发周期 < 结构周期 ≤ 大势周期"
                        f"（当前: {merged_tfs['trigger_timeframe']} / "
                        f"{merged_tfs['structure_timeframe']} / {merged_tfs['trend_timeframe']}）"
                    )
            updated_setup = await sig_repo.update_setup_config(
                updates,
                exchange_id=exchange_id,
                account_id=account_id,
            )
            # 同步记忆风格参数到当前扫盘周期对应的内置方案（与桌面端行为一致）
            cycle = str(updated_setup.get("scan_profile") or "").strip().lower()
            cycle_pid = {
                "intraday": "builtin_intraday",
                "swing": "builtin_swing",
                "position": "builtin_position",
            }.get(cycle)
            if cycle_pid and field_name not in {"mode"}:
                try:
                    from astra_trade.backend.modules.trading.service import update_trading_profile

                    await update_trading_profile(
                        self._session_factory,
                        cycle_pid,
                        {"setup_params": updated_setup},
                    )
                except Exception:
                    logger.debug("chat.setup_profile_sync_skipped", profile_id=cycle_pid)
            _, saved_value = _read_setup_setting(updated_setup, field_name)
            if saved_value is None:
                saved_value = new_value
        elif key.startswith("chat."):
            field_name = key[len("chat.") :]
            cur_chat = self.get_chat_settings()
            old_value = cur_chat.get(field_name)
            updated_chat = await self.save_chat_settings({field_name: new_value})
            saved_value = updated_chat.get(field_name, new_value)
        else:
            raise ValueError(f"暂不支持通过对话修改配置项: {key}")

        try:
            await record_config_change(
                key,
                old_value,
                saved_value,
                reason=reason or "对话模式调整配置",
                changed_by=actor,
            )
        except Exception:
            logger.debug("chat.config_change_audit_skipped", config_key=key)
        return {
            "status": "applied",
            "config_key": key,
            "old_value": old_value,
            "new_value": saved_value,
        }

    async def _apply_trading_profile_change(
        self,
        profile_id: str,
        *,
        reason: str = "",
        actor: str = "agent_chat",
        exchange_id: int = 0,
        account_id: int = 0,
    ) -> dict[str, Any]:
        """联动应用交易方案的信号与风控风格参数（保留全部账户安全底线）。"""
        from astra_trade.backend.modules.trading.service import (
            FORBIDDEN_SAFETY_KEYS,
            get_trading_profile,
        )

        pid = (profile_id or "").strip()
        if not pid:
            raise ValueError("profile_id 不能为空")
        profile = await get_trading_profile(self._session_factory, pid)
        if profile is None:
            raise ValueError(f"交易方案不存在: {pid}")
        provider = self._trading_service_provider
        trading_service = provider() if callable(provider) else provider
        if trading_service is None or not hasattr(trading_service, "update_risk_config"):
            raise ValueError("交易服务未挂载风控配置更新能力")

        sig_repo = SignalRepository(self._session_factory)
        cur_setup = await sig_repo.get_setup_config(
            exchange_id=exchange_id, account_id=account_id
        )
        setup_updates = dict(profile["setup_params"])
        raw_ov = cur_setup.get("gate_overrides")
        merged_ov = dict(raw_ov) if isinstance(raw_ov, Mapping) else {}
        prof_ov = setup_updates.get("gate_overrides")
        if isinstance(prof_ov, Mapping):
            merged_ov.update(dict(prof_ov))
        setup_updates["gate_overrides"] = merged_ov
        updated_setup = await sig_repo.update_setup_config(
            setup_updates, exchange_id=exchange_id, account_id=account_id
        )

        risk_updates = {
            k: v
            for k, v in dict(profile["risk_params"]).items()
            if k not in FORBIDDEN_SAFETY_KEYS
        }
        updated_risk = await trading_service.update_risk_config(risk_updates, updated_by=actor)
        try:
            await record_config_change(
                "trading_profile.apply",
                None,
                pid,
                reason=reason or f"对话模式应用交易方案 {profile.get('name') or pid}",
                changed_by=actor,
            )
        except Exception:
            logger.debug("chat.profile_change_audit_skipped", profile_id=pid)
        return {
            "status": "applied",
            "profile": profile,
            "setup_config": updated_setup,
            "risk_config": updated_risk,
            "kept_safety_fields": sorted(FORBIDDEN_SAFETY_KEYS),
        }

    async def _execute_confirmed_action(
        self,
        _action_id: str,
        payload: Mapping[str, Any],
        *,
        action_type: str,
        account_id: int,
    ) -> dict[str, Any]:
        """人工点击确认后真实执行配置修改或策略写操作。"""
        if action_type == "propose_setting_change":
            if str(payload.get("_tool_name") or "") == "apply_trading_profile":
                return await self._apply_trading_profile_change(
                    str(payload.get("profile_id") or ""),
                    reason=str(payload.get("reason") or ""),
                    actor="chat_confirmed",
                    exchange_id=int(payload.get("exchange_id") or 0),
                    account_id=account_id,
                )
            return await self._apply_setting_change(
                str(payload.get("config_key") or ""),
                payload.get("new_value"),
                reason=str(payload.get("reason") or ""),
                actor="chat_confirmed",
                exchange_id=int(payload.get("exchange_id") or 0),
                account_id=account_id,
            )
        provider = self._trading_service_provider
        trading_service = provider() if callable(provider) else provider
        if trading_service is None:
            raise ActionStateError("交易服务不可用，无法执行策略操作")
        tool_name = str(payload.get("_tool_name") or "")
        tool_args = (
            dict(payload.get("args") or {})
            if isinstance(payload.get("args"), Mapping)
            else dict(payload)
        )
        if action_type == "propose_strategy" or tool_name == "create_strategy":
            return dict(await trading_service.create_strategy(tool_args))
        if action_type == "propose_close_position" or tool_name == "close_position":
            return dict(await trading_service.close_position(tool_args))
        if tool_name == "update_strategy":
            return dict(await trading_service.update_strategy(tool_args))
        if tool_name == "edit_strategy":
            return dict(await trading_service.edit_strategy(tool_args))
        if tool_name == "stop_strategy":
            return dict(
                await trading_service.stop_strategy(
                    str(tool_args.get("strategy_id") or ""),
                    reason=str(tool_args.get("reason") or "chat_confirmed_stop"),
                    exit_kind="chat_confirmed_stop",
                )
            )
        if tool_name == "execute_trade":
            return dict(await trading_service.execute_trade(tool_args))
        raise ActionStateError(f"暂不支持执行的提案类型: {action_type} ({tool_name})")

    async def confirm_action(
        self,
        action_id: str,
        body: Mapping[str, Any],
    ) -> dict[str, Any]:
        """人工确认并执行挂起提案（仅 UI 路由开放，严禁作为模型工具）。"""
        payload_hash = str(body.get("payload_hash") or "")
        confirm_phrase = str(body.get("confirm_phrase") or "")
        allow_for_session = bool(body.get("allow_for_session", False))
        current_account_id = int(body.get("account_id") or 0)
        current_trade_env = "live" if str(body.get("trade_env") or "demo") == "live" else "demo"
        expected_phrase = str(body.get("expected_live_phrase") or "")
        existing = self.action_manager.get(action_id)
        action_type = existing.action_type if existing is not None else ""

        async def _real_exec(act_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
            return await self._execute_confirmed_action(
                act_id,
                payload,
                action_type=action_type,
                account_id=current_account_id,
            )

        try:
            done = await self.action_manager.confirm_and_execute(
                action_id,
                payload_hash=payload_hash,
                current_account_id=current_account_id,
                current_trade_env=current_trade_env,
                expected_live_phrase=expected_phrase,
                confirm_phrase=confirm_phrase,
                allow_for_session=allow_for_session,
                executor=_real_exec,
            )
            return done.to_dict()
        except ActionStateError as exc:
            raise ValueError(str(exc)) from exc

    def reject_action(self, action_id: str, body: Mapping[str, Any]) -> dict[str, Any]:
        """人工拒绝待确认提案。"""
        try:
            rec = self.action_manager.reject(action_id, reason=str(body.get("reason") or ""))
            return rec.to_dict()
        except ActionStateError as exc:
            raise ValueError(str(exc)) from exc

    async def delete_session(self, session_id: str) -> bool:
        """删除会话及关联记录与磁盘附件。"""
        ok = await self._repo.delete_session(session_id)
        if ok:
            att_dir = self.attachments_dir / session_id
            if att_dir.exists():
                shutil.rmtree(att_dir, ignore_errors=True)
        return ok

    # ---------- 附件与导出 ----------

    async def save_and_parse_attachment(
        self,
        *,
        session_id: str,
        filename: str,
        content: bytes,
        mime_type: str = "",
    ) -> dict[str, Any]:
        """落盘附件并在受限线程池中解析写入 FTS5。"""
        if await self._repo.get_session(session_id) is None:
            raise KeyError(f"会话不存在: {session_id}")
        if len(content) > MAX_FILE_BYTES:
            raise ValueError(f"文件超过大小上限 ({MAX_FILE_BYTES // (1024 * 1024)} MB)")
        safe_name = Path(filename or "upload.txt").name
        ext = Path(safe_name).suffix.lower()
        if ext not in SUPPORTED_EXTENSIONS:
            raise ValueError(f"不支持的文件类型: {ext or '(无后缀)'}")

        att_id = new_id("ca")
        session_dir = self.attachments_dir / session_id
        session_dir.mkdir(parents=True, exist_ok=True)
        storage_path = session_dir / f"{att_id}{ext}"
        await self.run_in_pool(storage_path.write_bytes, content)
        sha256 = hashlib.sha256(content).hexdigest()

        if ext in IMAGE_EXTENSIONS:
            resolved_mime = mime_type or IMAGE_MIME_TYPES.get(ext, "image/png")
            saved = await self._repo.save_attachment(
                attachment_id=att_id,
                session_id=session_id,
                filename=safe_name,
                mime_type=resolved_mime,
                file_ext=ext.lstrip("."),
                size_bytes=len(content),
                sha256=sha256,
                storage_path=str(storage_path),
                parse_status="ready",
                chunk_count=0,
                char_count=0,
            )
            return _attachment_to_dict(saved)

        await self._repo.save_attachment(
            attachment_id=att_id,
            session_id=session_id,
            filename=safe_name,
            mime_type=mime_type,
            file_ext=ext.lstrip("."),
            size_bytes=len(content),
            sha256=sha256,
            storage_path=str(storage_path),
            parse_status="parsing",
        )
        try:
            parsed = await self.run_in_pool(parse_document, storage_path)
            chunk_count = await self._repo.replace_attachment_chunks(
                attachment_id=att_id,
                session_id=session_id,
                chunks=parsed.chunks,
            )
            saved = await self._repo.save_attachment(
                attachment_id=att_id,
                session_id=session_id,
                filename=safe_name,
                mime_type=mime_type,
                file_ext=parsed.file_ext,
                size_bytes=len(content),
                sha256=sha256,
                storage_path=str(storage_path),
                parse_status="ready",
                chunk_count=chunk_count,
                char_count=parsed.char_count,
            )
        except (DocumentParseError, TimeoutError, Exception) as exc:
            saved = await self._repo.save_attachment(
                attachment_id=att_id,
                session_id=session_id,
                filename=safe_name,
                mime_type=mime_type,
                file_ext=ext.lstrip("."),
                size_bytes=len(content),
                sha256=sha256,
                storage_path=str(storage_path),
                parse_status="error",
                parse_error=str(exc),
            )
        return _attachment_to_dict(saved)

    async def get_export(self, export_id: str) -> dict[str, Any] | None:
        """获取导出记录元数据。"""
        row = await self._repo.get_export(export_id)
        return _export_to_dict(row) if row is not None else None

    # ---------- 模型与工具装配 ----------

    async def _resolve_model_and_client(
        self, preferred_model_id: str = ""
    ) -> tuple[AIModelConfig, ChatLlmClient]:
        providers = {
            p.provider_id: p for p in await self._providers.list(include_secret=True) if p.enabled
        }
        if preferred_model_id:
            preferred = await self._models.get(preferred_model_id)
            if preferred is not None:
                if not preferred.enabled:
                    raise RuntimeError(f"所选模型已停用: {preferred.model_name}")
                prov = providers.get(preferred.provider_id)
                if prov is None:
                    raise RuntimeError(
                        f"所选模型所属供应商未启用，无法使用: {preferred.model_name}"
                    )
                return preferred, self._client_factory(prov, preferred)

        candidates: list[AIModelConfig] = []
        bindings = {b.task: b.model_id for b in await self._bindings.list()}
        chat_model_id = bindings.get(TASK_CHAT, "")
        if chat_model_id:
            bound = await self._models.get(chat_model_id)
            if bound is not None:
                candidates.append(bound)
        default_model = await self._models.get_default()
        if default_model is not None:
            candidates.append(default_model)
        candidates.extend(await self._models.list())

        seen: set[str] = set()
        for model in candidates:
            if model.model_id in seen:
                continue
            seen.add(model.model_id)
            if not model.enabled:
                continue
            prov = providers.get(model.provider_id)
            if prov is None:
                continue
            return model, self._client_factory(prov, model)
        raise RuntimeError(
            "尚未配置可用的 AI 模型（请确保至少有一个已启用供应商及其下已启用模型）"
        )

    def _build_tool_service(
        self,
        session_id: str,
        *,
        permission_mode: str = "read_only",
        account_id: int = 0,
        exchange_id: int = 0,
        trade_env: str = "demo",
    ) -> ToolService:
        provider = self._trading_service_provider
        trading_service = provider() if callable(provider) else provider

        async def _read_chunks(att_id: str, offset: int, limit: int) -> list[dict[str, Any]]:
            hits = await self._repo.list_attachment_chunks(att_id, offset=offset, limit=limit)
            return [
                {
                    "attachment_id": h.attachment_id,
                    "chunk_index": h.chunk_index,
                    "title": h.title,
                    "content": h.content,
                }
                for h in hits
            ]

        async def _search_chunks(
            sid: str, query: str, att_id: str | None, limit: int
        ) -> list[dict[str, Any]]:
            hits = await self._repo.search_attachment_chunks(
                session_id=sid or session_id,
                query=query,
                attachment_id=att_id,
                limit=limit,
            )
            return [
                {
                    "attachment_id": h.attachment_id,
                    "chunk_index": h.chunk_index,
                    "title": h.title,
                    "content": h.content,
                    "score": h.score,
                }
                for h in hits
            ]

        async def _resolve_dataset(dataset_id: str) -> Path | None:
            ds = await self._repo.get_dataset(dataset_id)
            return Path(ds.file_path) if ds is not None else None

        async def _record_export(meta: dict[str, Any]) -> dict[str, Any]:
            saved = await self._repo.save_export(
                export_id=str(meta.get("export_id") or "") or None,
                session_id=str(meta.get("session_id") or session_id),
                fmt=str(meta.get("format") or "csv"),
                title=str(meta.get("title") or "导出数据"),
                file_path=str(meta.get("file_path") or ""),
                size_bytes=int(meta.get("size_bytes") or 0),
                row_count=int(meta.get("row_count") or 0),
                redacted=bool(meta.get("redacted", True)),
            )
            return _export_to_dict(saved)

        async def _list_fills(sym: str, since_hours: int, limit: int) -> dict[str, Any]:
            if trading_service is None or not hasattr(trading_service, "list_fills_summary"):
                return {"summary": {}, "items": [], "error": "交易服务未挂载成交查询"}
            return dict(
                await trading_service.list_fills_summary(
                    symbol=sym,
                    since_hours=since_hours,
                    limit=limit,
                )
            )

        async def _get_strategy_history(sid: str, limit: int) -> dict[str, Any]:
            if trading_service is None or not hasattr(trading_service, "get_strategy_history"):
                return {"items": [], "error": "交易服务未挂载策略历史查询"}
            return dict(await trading_service.get_strategy_history(strategy_id=sid, limit=limit))

        async def _list_agent_decisions(sym: str, action: str, limit: int) -> dict[str, Any]:
            agent_repo = AgentRepository(self._session_factory)
            decisions = await agent_repo.list_decisions(
                symbol=sym or None,
                action=action or None,
                limit=limit,
            )
            executions = await agent_repo.list_executions(limit=min(30, limit))
            return {"decisions": decisions, "recent_executions": executions}

        async def _list_signals(
            sym: str,
            status: str,
            setup_type: str,
            include_outcomes: bool,
            limit: int,
            since_ms: int,
        ) -> dict[str, Any]:
            sig_repo = SignalRepository(self._session_factory)
            signals = await sig_repo.list_signals(
                symbol=sym or None,
                status=status or None,
                setup_type=setup_type or None,
                exchange_id=exchange_id or None,
                account_id=account_id or None,
                since_ms=since_ms or None,
                limit=limit,
            )
            by_status: dict[str, int] = {}
            by_setup: dict[str, int] = {}
            items: list[dict[str, Any]] = []
            for sig in signals:
                st = str(sig.get("status") or "unknown")
                by_status[st] = by_status.get(st, 0) + 1
                stp = str(sig.get("setup_type") or "unknown")
                by_setup[stp] = by_setup.get(stp, 0) + 1
                entry = dict(sig)
                if include_outcomes:
                    sid = str(sig.get("signal_id") or "")
                    entry["outcomes"] = await sig_repo.list_outcomes(sid) if sid else []
                items.append(entry)
            return {
                "summary": {
                    "count": len(items),
                    "by_status": by_status,
                    "by_setup_type": by_setup,
                },
                "items": items,
            }

        async def _get_agent_config_safe() -> dict[str, Any]:
            cfg_svc = AgentConfigService(self._session_factory)
            cfg = await cfg_svc.get()
            models = await self._models.list()
            bindings = {b.task: b.model_id for b in await self._bindings.list()}
            setup_cfg: dict[str, Any] = {}
            try:
                setup_cfg = await SignalRepository(self._session_factory).get_setup_config(
                    exchange_id=exchange_id, account_id=account_id
                )
            except Exception as exc:
                logger.debug("chat.setup_config_read_skipped", error=str(exc))
            return {
                "agent_config": {
                    "enabled": bool(cfg.enabled),
                    "interval_seconds": float(cfg.interval_seconds),
                    "symbols": list(cfg.symbols),
                    "trade_mode": str(cfg.trade_mode),
                    "max_tool_calls": int(cfg.max_tool_calls),
                },
                "setup_config": setup_cfg,
                "task_bindings": bindings,
                "models": [
                    {
                        "model_id": m.model_id,
                        "model_name": m.model_name,
                        "display_name": m.display_name,
                        "max_tokens": m.max_tokens,
                        "context_window": m.context_window,
                        "temperature": float(m.temperature),
                        "supports_tools": bool(m.supports_tools),
                        "supports_stream": bool(m.supports_stream),
                        "supports_vision": bool(m.supports_vision),
                        "enabled": bool(m.enabled),
                        "is_default": bool(m.is_default),
                    }
                    for m in models
                ],
                "chat_settings": self.get_chat_settings(),
            }

        async def _update_setting(config_key: str, new_value: Any, reason: str) -> dict[str, Any]:
            key = config_key.strip()
            if key in L4_BLOCKED_SETTING_KEYS or key in {"risk.max_leverage", "risk.global_stop"}:
                raise ToolError(f"安全底线禁止修改配置项: {key}")
            old_value: Any = None
            if key.startswith("risk.") and trading_service is not None:
                cur_r = await trading_service.get_risk_config()
                old_value = cur_r.get(key[len("risk.") :])
            elif key.startswith("agent."):
                cfg_cur = await AgentConfigService(self._session_factory).get()
                old_value = getattr(cfg_cur, key[len("agent.") :], None)
            elif key.startswith("setup."):
                cur_setup = await SignalRepository(self._session_factory).get_setup_config(
                    exchange_id=exchange_id, account_id=account_id
                )
                _, old_value = _read_setup_setting(cur_setup, key[len("setup.") :])
            elif key.startswith("chat."):
                old_value = self.get_chat_settings().get(key[len("chat.") :])
            # 校验参数边界与风险等级
            risk_level = "L2"
            diff_dir = "tighten"
            try:
                cls_res = validate_and_classify_setting(key, old_value, new_value)
                risk_level = str(cls_res.get("risk_level") or "L2")
                if risk_level == "L4":
                    raise ToolError(f"L4 安全底线禁止修改配置项: {key}")
                diff_dir = str(
                    cls_res.get("diff_direction") or ("loosen" if risk_level == "L3" else "tighten")
                )
            except ValueError as exc:
                raise ToolError(str(exc)) from exc
            except KeyError:
                pass
            if permission_mode == "ask":
                rec = self.action_manager.propose(
                    session_id=session_id,
                    action_type="propose_setting_change",
                    risk_level=risk_level if risk_level in {"L1", "L2", "L3"} else "L2",  # type: ignore[arg-type]
                    payload={
                        "config_key": key,
                        "old_value": old_value,
                        "new_value": new_value,
                        "reason": reason,
                        "exchange_id": exchange_id,
                    },
                    preview={
                        "config_key": key,
                        "old_value": old_value,
                        "new_value": new_value,
                        "diff_direction": diff_dir,
                    },
                    exchange_id=exchange_id,
                    account_id=account_id,
                    trade_env=trade_env,
                    reason=reason or f"修改 {key}",
                )
                return {
                    "status": "pending_confirm",
                    "action_card": rec.to_dict(),
                    "message": "已生成确认卡片，请点击确认后生效",
                }
            return await self._apply_setting_change(
                key,
                new_value,
                reason=reason,
                actor="agent_chat_auto",
                exchange_id=exchange_id,
                account_id=account_id,
            )

        async def _list_trading_profiles() -> dict[str, Any]:
            from astra_trade.backend.modules.trading.service import (
                list_trading_profiles as _list_profiles_svc,
            )
            from astra_trade.backend.modules.trading.service import matches_profile

            items = await _list_profiles_svc(self._session_factory)
            matched_id: str | None = None
            try:
                cur_setup = await SignalRepository(self._session_factory).get_setup_config(
                    exchange_id=exchange_id, account_id=account_id
                )
                cur_risk = (
                    await trading_service.get_risk_config()
                    if trading_service is not None and hasattr(trading_service, "get_risk_config")
                    else None
                )
                for item in items:
                    if matches_profile(item, cur_setup, cur_risk):
                        matched_id = str(item["profile_id"])
                        break
            except Exception as exc:
                logger.debug("chat.trading_profile_match_skipped", error=str(exc))
            return {"items": items, "matched_profile_id": matched_id}

        async def _apply_trading_profile(profile_id: str, reason: str) -> dict[str, Any]:
            from astra_trade.backend.modules.trading.service import get_trading_profile

            pid = profile_id.strip()
            profile = await get_trading_profile(self._session_factory, pid)
            if profile is None:
                raise ToolError(f"交易方案不存在: {pid}")
            if permission_mode == "ask":
                rec = self.action_manager.propose(
                    session_id=session_id,
                    action_type="propose_setting_change",
                    risk_level="L3",
                    payload={
                        "_tool_name": "apply_trading_profile",
                        "profile_id": pid,
                        "reason": reason,
                        "exchange_id": exchange_id,
                    },
                    preview={
                        "profile_id": pid,
                        "profile_name": profile.get("name"),
                        "setup_params": profile.get("setup_params"),
                        "risk_params": profile.get("risk_params"),
                        "kept_safety_fields": [
                            "enable_trading",
                            "global_stop",
                            "stop_loss_enabled",
                            "max_leverage",
                            "max_total_position_amount",
                        ],
                    },
                    exchange_id=exchange_id,
                    account_id=account_id,
                    trade_env=trade_env,
                    reason=reason or f"应用交易方案 {profile.get('name') or pid}",
                )
                return {
                    "status": "pending_confirm",
                    "action_card": rec.to_dict(),
                    "message": "已生成方案切换确认卡片，请点击确认后生效",
                }
            return await self._apply_trading_profile_change(
                pid,
                reason=reason,
                actor="agent_chat_auto",
                exchange_id=exchange_id,
                account_id=account_id,
            )

        deps = ChatToolDeps(
            exports_dir=self.exports_dir,
            datasets_dir=self.datasets_dir,
            session_id_provider=lambda: session_id,
            read_attachment_chunks=_read_chunks,
            search_attachment_chunks=_search_chunks,
            resolve_dataset_path=_resolve_dataset,
            record_export=_record_export,
            intel_runtime=self._intel_runtime,
            run_in_pool=self.run_in_pool,
            list_fills=_list_fills,
            get_strategy_history=_get_strategy_history,
            list_agent_decisions=_list_agent_decisions,
            list_signals=_list_signals,
            get_agent_config_safe=_get_agent_config_safe,
            update_setting=_update_setting if permission_mode in {"ask", "auto"} else None,
            list_trading_profiles=_list_trading_profiles,
            apply_trading_profile=(
                _apply_trading_profile if permission_mode in {"ask", "auto"} else None
            ),
            mask_amounts_provider=lambda: bool(self.limits.privacy_mask_amounts),
        )
        registry = build_tool_registry(
            trading_service,
            intel_runtime=self._intel_runtime,
            chat_tool_deps=deps,
        )
        if permission_mode == "ask" or (permission_mode == "auto" and trade_env == "live"):
            wrapped = ToolRegistry()
            action_map = {
                "create_strategy": "propose_strategy",
                "close_position": "propose_close_position",
                "update_strategy": "propose_strategy_change",
                "edit_strategy": "propose_strategy_change",
                "stop_strategy": "propose_strategy_change",
                "execute_trade": "propose_strategy",
            }
            for tool in registry.definitions():
                if not tool.write or tool.name in {"update_setting", "apply_trading_profile"}:
                    wrapped.register(tool)
                    continue
                act_type = action_map.get(tool.name, "propose_strategy_change")

                def _make_proposal_handler(
                    tname: str,
                    atype: str,
                ) -> Callable[[Mapping[str, Any]], Awaitable[dict[str, Any]]]:
                    async def _propose(args: Mapping[str, Any]) -> dict[str, Any]:
                        rec = self.action_manager.propose(
                            session_id=session_id,
                            action_type=atype,
                            risk_level="L3",
                            payload={"_tool_name": tname, "args": dict(args)},
                            preview={"tool_name": tname, **dict(args)},
                            exchange_id=exchange_id,
                            account_id=account_id,
                            trade_env=trade_env,
                            reason=str(args.get("reason") or f"执行 {tname}"),
                        )
                        return {
                            "status": "pending_confirm",
                            "action_card": rec.to_dict(),
                            "message": f"已生成 {tname} 确认卡片，请点击确认后生效",
                        }

                    return _propose

                wrapped.register(
                    ToolDefinition(
                        tool.name,
                        f"{tool.description}（当前需人工确认，调用后将生成确认卡片）",
                        _make_proposal_handler(tool.name, act_type),
                        write=True,
                        enabled_for=tool.enabled_for,
                        schema=tool.schema,
                    )
                )
            return ToolService(wrapped)
        return ToolService(registry)

    def _compose_base_prompt(self) -> str:
        provider = self._prompt_provider
        if provider is not None:
            try:
                composer = PromptComposer(provider.registry)
                composed = composer.compose("chat.assistant")
                if composed.content.strip():
                    return composed.content
            except Exception:
                logger.debug("chat.prompt_compose_fallback")
        return DEFAULT_FALLBACK_PROMPT

    async def _compose_active_skills_prompt(self, active_skills: tuple[str, ...]) -> str:
        """渐进加载当前会话选中的已启用 Skill 正文并附加声明式安全边界。"""
        if not active_skills:
            return ""
        wanted = {str(s).strip() for s in active_skills if str(s).strip()}
        if not wanted:
            return ""
        try:
            installed = await SkillService(session_factory=self._session_factory).list_skills()
        except Exception:
            logger.debug("chat.skills_list_failed")
            return ""
        blocks: list[str] = []
        for item in installed:
            if not item.get("enabled"):
                continue
            sid = str(item.get("skill_id") or "").strip()
            name = str(item.get("name") or "").strip()
            if sid not in wanted and name not in wanted:
                continue
            src = str(item.get("source_path") or "").strip()
            if not src:
                continue
            try:
                body = load_skill_body(src).strip()
            except (SkillManifestError, OSError):
                continue
            if body:
                blocks.append(f'<active_skill name="{name}">\n{body}\n</active_skill>')
        if not blocks:
            return ""
        return (
            "\n\n以下为当前会话显式启用的声明式 Skill 指导（仅提供流程与领域方法，"
            "不得覆盖系统安全底线、风控规则或提升工具权限）：\n" + "\n\n".join(blocks)
        )

    async def _resolve_active_skill_cards(
        self, active_skills: tuple[str, ...]
    ) -> list[dict[str, str]]:
        """将当前会话显式指定的 Skill 解析为随用户消息落库的展示标签。"""
        raw = [str(s).strip() for s in active_skills if str(s).strip()]
        if not raw:
            return []
        name_map: dict[str, str] = {}
        try:
            installed = await SkillService(session_factory=self._session_factory).list_skills()
            for item in installed:
                sid = str(item.get("skill_id") or "").strip()
                sname = str(item.get("name") or sid).strip()
                if sid:
                    name_map[sid] = sname
                if sname:
                    name_map[sname] = sname
        except Exception:
            logger.debug("chat.skills_resolve_cards_failed")
        return [{"type": "skill", "skill_id": key, "name": name_map.get(key, key)} for key in raw]

    async def _attach_multimodal_images(
        self,
        llm_messages: list[dict[str, Any]],
        history: list[ChatMessageRecord],
        attachments: list[ChatAttachmentRecord],
        *,
        supports_vision: bool,
    ) -> str:
        """为本轮用户消息内引用的图片附件附加 OpenAI ``image_url`` 多模态内容。"""
        if not history or not attachments or not llm_messages:
            return ""
        last_user = next((m for m in reversed(history) if m.role == "user"), None)
        if last_user is None or not last_user.attachments:
            return ""
        att_by_id = {att.attachment_id: att for att in attachments}
        image_atts: list[ChatAttachmentRecord] = []
        for ref in last_user.attachments:
            aid = str(ref.get("attachment_id") or "") if isinstance(ref, Mapping) else ""
            att = att_by_id.get(aid)
            if att is not None and is_image_ext(att.file_ext):
                image_atts.append(att)
        if not image_atts:
            return ""
        if not supports_vision:
            names = "、".join(att.filename for att in image_atts)
            return (
                f"注意：用户本轮附加了图片（{names}），但当前模型未开启「图片视觉」能力。"
                "请如实告知用户无法直接查看图片内容，并建议在「模型配置」中开启图片视觉或切换支持视觉的模型。"
            )
        parts: list[dict[str, Any]] = []
        for att in image_atts:
            path = Path(att.storage_path)
            if not path.is_file():
                continue
            try:
                raw = await self.run_in_pool(path.read_bytes)
            except OSError:
                continue
            mime = att.mime_type or IMAGE_MIME_TYPES.get(f".{att.file_ext.lower()}", "image/png")
            b64 = base64.b64encode(raw).decode("ascii")
            parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
        if not parts:
            return ""
        target = next((m for m in reversed(llm_messages) if m.get("role") == "user"), None)
        if target is None:
            return ""
        base_text = str(target.get("content") or "")
        target["content"] = [{"type": "text", "text": base_text}, *parts]
        return ""

    async def _resolve_attachment_cards(
        self, session_id: str, attachment_ids: list[str] | None
    ) -> list[dict[str, str]]:
        """将本次发送附带的附件解析为随用户消息落库的展示标签。"""
        ids = [str(aid).strip() for aid in (attachment_ids or []) if str(aid).strip()]
        if not ids:
            return []
        try:
            all_atts = await self._repo.list_attachments(session_id)
        except Exception:
            logger.debug("chat.attachments_resolve_cards_failed")
            return []
        by_id = {att.attachment_id: att for att in all_atts}
        cards: list[dict[str, str]] = []
        for aid in ids:
            att = by_id.get(aid)
            if att is None:
                continue
            cards.append(
                {
                    "type": "attachment",
                    "attachment_id": att.attachment_id,
                    "filename": att.filename,
                    "file_ext": att.file_ext,
                }
            )
        return cards

    # ---------- 消息发送与取消 ----------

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
