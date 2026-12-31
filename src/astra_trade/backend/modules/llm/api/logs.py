"""模型服务模块 API 路由：Token 统计与模型调用日志（标准静态 APIRouter）。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter, Depends, Query

from astra_trade.backend.infra.http import NotFoundError, require_auth
from astra_trade.backend.modules.llm import service as _service
from astra_trade.backend.modules.llm.api.dependencies import (
    get_model_calls_loader,
    get_token_summary_loader,
)
from astra_trade.backend.modules.llm.models.dto import ModelCallLogDTO, TokenStatsDTO

router = APIRouter(prefix="/api/ai", tags=["llm"], dependencies=[Depends(require_auth)])


@router.get("/token-stats", response_model=TokenStatsDTO)
async def ai_token_stats(
    loader: Callable[[], Awaitable[dict[str, Any]]] = Depends(get_token_summary_loader),
) -> TokenStatsDTO:
    """Token 总计、模型、日、月聚合。"""
    data = await loader()
    return TokenStatsDTO.model_validate(data)


@router.get("/logs", response_model=list[ModelCallLogDTO])
async def ai_logs(
    model_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
    loader: Callable[[str | None, int], Awaitable[list[dict[str, Any]]]] = Depends(
        get_model_calls_loader
    ),
) -> list[ModelCallLogDTO]:
    """查看全局或指定模型的逐次调用日志，包含完整入参与结果。"""
    rows = await loader(model_id, limit)
    return [ModelCallLogDTO.model_validate(row) for row in rows]


@router.get("/models/{model_id}/logs", response_model=list[ModelCallLogDTO])
async def ai_model_logs(
    model_id: str,
    limit: int = Query(default=100, ge=1, le=1000),
    loader: Callable[[str | None, int], Awaitable[list[dict[str, Any]]]] = Depends(
        get_model_calls_loader
    ),
) -> list[ModelCallLogDTO]:
    """查看模型逐次调用日志，包含完整入参与结果。"""
    try:
        await _service.ensure_ai_model_exists(model_id)
    except _service.LlmConfigNotFoundError as exc:
        raise NotFoundError(str(exc)) from exc
    rows = await loader(model_id, limit)
    return [ModelCallLogDTO.model_validate(row) for row in rows]


__all__ = ["router"]
