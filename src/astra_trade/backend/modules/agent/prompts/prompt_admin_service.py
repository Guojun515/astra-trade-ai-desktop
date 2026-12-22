"""提示词覆盖管理服务：供网关路由读写用户自定义提示词并执行预览。"""

from __future__ import annotations

from typing import Any

from astra_trade.backend.infra.db import get_sessionmaker
from astra_trade.backend.modules.agent.repository import PromptRepository

from .composer import PromptComposer
from .registry import PromptRegistry


def _prompt_repository() -> PromptRepository:
    """构建绑定主库的提示词覆盖仓储。"""
    return PromptRepository(get_sessionmaker())


def _override_map(overrides: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """按提示词 key 索引覆盖记录，便于列表输出查询状态。"""
    return {str(item.get("key") or ""): item for item in overrides}


async def list_prompt_sections() -> list[dict[str, Any]]:
    """列出内置提示词片段、覆盖状态与生效内容。"""
    base_registry = PromptRegistry()
    merged_registry = PromptRegistry()
    overrides = await _prompt_repository().list_overrides()
    merged_registry.apply_overrides(overrides)
    override_map = _override_map(overrides)
    result: list[dict[str, Any]] = []
    for base in base_registry.all_sections():
        cur = merged_registry.get(base.key)
        ov = override_map.get(base.key)
        result.append(
            {
                "key": base.key,
                "title": base.title or base.key,
                "description": base.description,
                "target": base.target,
                "kind": base.kind.value,
                "order": base.order,
                "when": base.when,
                "locked": base.locked,
                "editable_mode": base.editable_mode.value,
                "required_vars": list(base.required_vars),
                "version": cur.version,
                "customized": cur.customized,
                "mode": str(ov["mode"]) if ov else base.editable_mode.value,
                "content": cur.template,
                "default_content": base.template,
            }
        )
    return result


async def save_prompt_override(
    key: str,
    content: str,
    *,
    mode: str = "replace",
) -> dict[str, Any]:
    """校验并保存用户自定义提示词覆盖，返回保存结果与渲染后内容。"""
    registry = PromptRegistry()
    updated = registry.apply_override(key, content, mode=mode)
    saved = await _prompt_repository().upsert_override(key, content, mode=mode)
    return {**saved, "rendered_content": updated.template}


async def reset_prompt_override(key: str) -> dict[str, Any]:
    """删除用户自定义覆盖并返回恢复结果。"""
    deleted = await _prompt_repository().delete_override(key)
    return {"key": key, "reset": deleted}


async def preview_prompt(
    target: str,
    *,
    reason: str = "scheduled",
    trade_mode: str = "AUTO",
    present_sections: list[str] | None = None,
) -> dict[str, Any]:
    """按指定场景合并用户覆盖并返回完整提示词预览。"""
    registry = PromptRegistry()
    registry.apply_overrides(await _prompt_repository().list_overrides())
    composed = PromptComposer(registry).compose(
        target,
        reason=reason,
        trade_mode=trade_mode,
        present_sections=present_sections or [],
        variables={"tool_specs": "[]", "items_block": "(示例)", "context_block": "(示例)"},
    )
    return {
        "content": composed.content,
        "prompt_hash": composed.prompt_hash,
        "versions": list(composed.versions),
    }


__all__ = [
    "list_prompt_sections",
    "preview_prompt",
    "reset_prompt_override",
    "save_prompt_override",
]
