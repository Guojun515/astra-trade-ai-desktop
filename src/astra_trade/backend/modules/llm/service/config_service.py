"""LLM 供应商、模型、任务绑定与 Agent 配置的配置服务。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from astra_trade.backend.modules.llm.constants import get_ai_tasks
from astra_trade.backend.modules.llm.service import llm_service as _llm_service
from astra_trade.backend.modules.llm.service import model_service as _model_service
from astra_trade.backend.modules.llm.service import provider_service as _provider_service
from astra_trade.common.domain.agent import AgentRuntimeConfig, AgentTradeMode


class LlmConfigNotFoundError(LookupError):
    """模型、供应商或任务绑定配置不存在。"""


async def list_ai_providers() -> list[dict[str, Any]]:
    """列出模型供应商（不返回明文 Key）。"""
    repository = _provider_service._ai_provider_repository()
    return [_provider_service._provider_payload(item) for item in await repository.list()]


async def save_ai_provider(body: Mapping[str, Any]) -> dict[str, Any]:
    """创建或更新模型供应商。"""
    repository = _provider_service._ai_provider_repository()
    provider = await repository.save(
        provider_id=body.get("provider_id"),
        name=str(body.get("name") or "Custom Provider"),
        provider_type=str(body.get("provider_type") or "openai_compatible"),
        base_url=str(body.get("base_url") or ""),
        api_key=body.get("api_key"),
        timeout_seconds=float(body.get("timeout_seconds") or 30.0),
        extra=body.get("extra") if isinstance(body.get("extra"), dict) else {},
        enabled=bool(body.get("enabled", True)),
    )
    return _provider_service._provider_payload(provider)


async def delete_ai_provider(provider_id: str) -> None:
    """删除指定供应商及其下属模型与任务绑定。"""
    await _provider_service._ai_provider_repository().delete(provider_id)


async def list_ai_models(provider_id: str | None = None) -> list[dict[str, Any]]:
    """列出模型；可按供应商过滤。"""
    models = await _model_service._ai_model_repository().list(provider_id=provider_id)
    providers = {
        item.provider_id: item
        for item in await _provider_service._ai_provider_repository().list()
    }
    payload: list[dict[str, Any]] = []
    for item in models:
        provider = providers.get(item.provider_id)
        entry = _model_service._model_payload(
            item, provider_name=provider.name if provider else ""
        )
        entry["provider_enabled"] = bool(provider.enabled) if provider else False
        payload.append(entry)
    return payload


async def save_ai_model(body: Mapping[str, Any]) -> dict[str, Any]:
    """创建或更新模型。"""
    from astra_trade.backend.modules.llm.constants import (
        normalize_reasoning_effort,
        normalize_reasoning_efforts,
        resolve_reasoning_effort,
    )

    extra = dict(body["extra"]) if isinstance(body.get("extra"), dict) else {}
    if "reasoning_efforts" in body:
        extra["reasoning_efforts"] = normalize_reasoning_efforts(body.get("reasoning_efforts"))
    elif "reasoning_efforts" in extra:
        extra["reasoning_efforts"] = normalize_reasoning_efforts(extra.get("reasoning_efforts"))
    if "default_reasoning_effort" in body:
        raw_default = normalize_reasoning_effort(body.get("default_reasoning_effort"))
        extra["default_reasoning_effort"] = resolve_reasoning_effort(
            raw_default,
            allowed=extra.get("reasoning_efforts") or (),
            default=raw_default,
        )
    elif "default_reasoning_effort" in extra:
        raw_default = normalize_reasoning_effort(extra.get("default_reasoning_effort"))
        extra["default_reasoning_effort"] = resolve_reasoning_effort(
            raw_default,
            allowed=extra.get("reasoning_efforts") or (),
            default=raw_default,
        )

    model = await _model_service._ai_model_repository().save(
        model_id=body.get("model_id"),
        provider_id=str(body.get("provider_id") or ""),
        model_name=str(body.get("model_name") or ""),
        display_name=str(body.get("display_name") or ""),
        max_tokens=int(body.get("max_tokens") or 2048),
        # temperature=0 是合法值，不能用 ``or`` 兼底成 0.2。
        temperature=(0.2 if body.get("temperature") is None else float(body["temperature"])),
        supports_tools=bool(body.get("supports_tools", True)),
        supports_vision=bool(body.get("supports_vision", False)),
        supports_stream=bool(body.get("supports_stream", True)),
        context_window=int(body.get("context_window") or 65536),
        extra=extra,
        enabled=bool(body.get("enabled", True)),
        is_default=bool(body.get("is_default", False)),
    )
    return _model_service._model_payload(model)


async def ensure_ai_model_exists(model_id: str) -> None:
    """校验模型存在，不存在时抛出可读的配置异常。"""
    model = await _model_service._ai_model_repository().get(model_id)
    if model is None:
        raise LlmConfigNotFoundError(f"模型不存在: {model_id}")


async def test_ai_model(model_id: str) -> dict[str, Any]:
    """用该模型发一次最小请求，验证「供应商 + 模型」组合是否可用。"""
    model = await _model_service._ai_model_repository().get(model_id)
    if model is None:
        raise LlmConfigNotFoundError(f"模型不存在: {model_id}")
    provider = await _provider_service._ai_provider_repository().get(
        model.provider_id, include_secret=True
    )
    if provider is None:
        raise LlmConfigNotFoundError(f"Provider 不存在: {model.provider_id}")
    return {"provider_name": provider.name, **await _provider_service._probe_model(provider, model)}


async def test_ai_provider(provider_id: str) -> dict[str, Any]:
    """逐个模型发一次最小请求，汇总整个供应商的连通情况。"""
    provider = await _provider_service._ai_provider_repository().get(
        provider_id, include_secret=True
    )
    if provider is None:
        raise LlmConfigNotFoundError(f"Provider 不存在: {provider_id}")
    models = await _model_service._ai_model_repository().list(provider_id=provider_id)
    result: dict[str, Any] = {
        "provider_id": provider.provider_id,
        "provider_name": provider.name,
        "total": len(models),
        "passed": 0,
        "results": [],
    }
    if not models:
        return {
            **result,
            "ok": False,
            "message": "该供应商下还没有模型，请先新增模型",
        }
    details = [await _provider_service._probe_model(provider, model) for model in models]
    passed = sum(1 for item in details if item["ok"])
    failed = [item for item in details if not item["ok"]]
    if failed:
        summary = "；".join(f"{item['model_name']}：{item['message']}" for item in failed[:2])
        message = f"{passed}/{len(details)} 个模型连通正常，失败：{summary}"
    else:
        message = f"{passed}/{len(details)} 个模型连通正常"
    return {
        **result,
        "passed": passed,
        "ok": not failed,
        "message": message,
        "results": details,
    }


async def set_default_ai_model(model_id: str) -> dict[str, Any]:
    """设置默认模型。"""
    model = await _model_service._ai_model_repository().set_default(model_id)
    return _model_service._model_payload(model)


async def delete_ai_model(model_id: str) -> None:
    """删除指定模型及其任务绑定。"""
    await _model_service._ai_model_repository().delete(model_id)


async def list_ai_tasks() -> list[dict[str, Any]]:
    """列出固定任务清单及其绑定模型。"""
    bindings = {
        item.task: item.model_id for item in await _llm_service._ai_task_repository().list()
    }
    models = {item.model_id: item for item in await _model_service._ai_model_repository().list()}
    providers = {
        item.provider_id: item.name
        for item in await _provider_service._ai_provider_repository().list()
    }
    payload: list[dict[str, Any]] = []
    for task, label in get_ai_tasks():
        model = models.get(bindings.get(task, ""))
        payload.append(
            {
                "task": task,
                "label": label,
                "model_id": model.model_id if model else None,
                "model_name": model.model_name if model else "",
                "model_label": model.label if model else "",
                "provider_name": providers.get(model.provider_id, "") if model else "",
            }
        )
    return payload


async def bind_ai_task(task: str, body: Mapping[str, Any]) -> dict[str, Any]:
    """绑定任务到模型；``model_id`` 为空时解除绑定。"""
    model_id = body.get("model_id")
    binding = await _llm_service._ai_task_repository().bind(
        task, str(model_id) if model_id else None
    )
    return {"task": task, "model_id": binding.model_id if binding else None}


async def get_agent_config() -> dict[str, Any]:
    """读取 Agent 配置。"""
    config = await _llm_service._agent_config_repository().get()
    return {
        "enabled": config.enabled,
        "interval_seconds": config.interval_seconds,
        "symbols": list(config.symbols),
        "max_tool_calls": config.max_tool_calls,
        "trade_mode": config.trade_mode.value,
    }


async def update_agent_config(body: Mapping[str, Any]) -> dict[str, Any]:
    """更新 Agent 配置。"""
    current = await _llm_service._agent_config_repository().get()
    symbols = body.get("symbols", list(current.symbols))
    if not isinstance(symbols, list):
        symbols = list(current.symbols)
    config = AgentRuntimeConfig(
        enabled=bool(body.get("enabled", current.enabled)),
        interval_seconds=float(body.get("interval_seconds", current.interval_seconds)),
        symbols=tuple(str(item) for item in symbols),
        max_tool_calls=int(body.get("max_tool_calls", current.max_tool_calls)),
        trade_mode=AgentTradeMode.normalize(body.get("trade_mode", current.trade_mode)),
    )
    saved = await _llm_service._agent_config_repository().save(config)
    return {
        "enabled": saved.enabled,
        "interval_seconds": saved.interval_seconds,
        "symbols": list(saved.symbols),
        "max_tool_calls": saved.max_tool_calls,
        "trade_mode": saved.trade_mode.value,
    }


__all__ = [
    "LlmConfigNotFoundError",
    "bind_ai_task",
    "delete_ai_model",
    "delete_ai_provider",
    "ensure_ai_model_exists",
    "get_agent_config",
    "list_ai_models",
    "list_ai_providers",
    "list_ai_tasks",
    "save_ai_model",
    "save_ai_provider",
    "set_default_ai_model",
    "test_ai_model",
    "test_ai_provider",
    "update_agent_config",
]
