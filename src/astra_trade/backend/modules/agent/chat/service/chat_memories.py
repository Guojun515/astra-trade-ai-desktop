"""``ChatRuntime`` 全局设置、长期记忆与斜杠命令混入。"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

import structlog

from astra_trade.backend.modules.agent.chat.engine import list_slash_commands
from astra_trade.backend.modules.agent.chat.service.permission_service import (
    ChatLimits,
    normalize_permission_mode,
)
from astra_trade.common.utils.ids import new_id
from astra_trade.common.utils.time import utc_now_ms

logger = structlog.get_logger(__name__)


class ChatMemoriesMixin:
    """为 ``ChatRuntime`` 提供对话全局设置、长期记忆 CRUD 与快捷命令清单。"""

    if TYPE_CHECKING:
        _sys_config: Any
        limits: ChatLimits
        tool_overrides: dict[str, str]
        _memories: list[dict[str, Any]]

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


__all__ = ["ChatMemoriesMixin"]
