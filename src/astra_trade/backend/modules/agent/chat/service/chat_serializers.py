"""``ChatRuntime`` 序列化与 ``setup_config`` 字段映射辅助函数。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from astra_trade.backend.modules.agent.models.dto import (
    ChatAttachmentRecord,
    ChatExportRecord,
    ChatMessageRecord,
    ChatSessionRecord,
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


__all__ = [
    "_attachment_to_dict",
    "_build_setup_setting_update",
    "_export_to_dict",
    "_message_to_dict",
    "_read_setup_setting",
    "_session_to_dict",
]
