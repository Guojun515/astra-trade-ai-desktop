"""Agent 提示词管理网关路由。"""

from __future__ import annotations

from contextlib import suppress
from typing import Any

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException

from astra_trade.backend.infra.context import GatewayContext
from astra_trade.backend.modules.agent.prompts import (
    PromptValidationError,
    list_prompt_sections,
    preview_prompt,
    reset_prompt_override,
    save_prompt_override,
)


def build_prompts_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建模块网关路由。"""
    router = APIRouter()
    require_token = ctx.require_token

    async def reload_prompts() -> None:
        """提示词覆盖变更后刷新运行时与提示词中心（失败不影响保存结果）。"""
        with suppress(Exception):
            agent = ctx.agent_runtime
            if agent is not None and hasattr(agent, "reload"):
                await agent.reload()
        with suppress(Exception):
            provider = ctx.prompt_provider
            if provider is not None:
                await provider.refresh_overrides()

    @router.get("/api/agent/prompts", dependencies=[Depends(require_token)])
    async def list_agent_prompts() -> list[dict[str, Any]]:
        """列出全部内置提示词片段及用户自定义覆盖状态。"""
        return await list_prompt_sections()

    @router.put("/api/agent/prompts/{key}", dependencies=[Depends(require_token)])
    async def save_agent_prompt(
        key: str, body: dict[str, Any] = Body(default_factory=dict)
    ) -> dict[str, Any]:
        """校验并保存用户自定义提示词覆盖。"""
        content = str(body.get("content") or "")
        mode = str(body.get("mode") or "replace")
        try:
            saved = await save_prompt_override(key, content, mode=mode)
        except PromptValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await reload_prompts()
        return saved

    @router.delete("/api/agent/prompts/{key}", dependencies=[Depends(require_token)])
    async def reset_agent_prompt(key: str) -> dict[str, Any]:
        """删除用户自定义覆盖，恢复内置默认提示词。"""
        result = await reset_prompt_override(key)
        await reload_prompts()
        return result

    @router.post("/api/agent/prompts/preview", dependencies=[Depends(require_token)])
    async def preview_agent_prompts(
        body: dict[str, Any] = Body(default_factory=dict),
    ) -> dict[str, Any]:
        """按指定场景预览组合后的完整提示词。"""
        target = str(body.get("target") or "agent.decision")
        reason = str(body.get("reason") or "scheduled")
        trade_mode = str(body.get("trade_mode") or "AUTO")
        present = [str(s) for s in (body.get("present_sections") or [])]
        return await preview_prompt(
            target,
            reason=reason,
            trade_mode=trade_mode,
            present_sections=present,
        )

    return router
