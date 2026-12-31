"""舆情模块 API 路由：数据源配置（标准静态 APIRouter）。"""

from __future__ import annotations

import contextlib
from typing import Any

from fastapi import APIRouter, Body, Depends

from astra_trade.backend.infra.http import require_auth
from astra_trade.backend.modules.intel import service as _service
from astra_trade.backend.modules.intel.api.dependencies import get_intel_runtime
from astra_trade.backend.modules.intel.models.dto import IntelSourceDTO, IntelSourceUpdateRequest

router = APIRouter(
    prefix="/api/intel/sources", tags=["intel"], dependencies=[Depends(require_auth)]
)


@router.get("", response_model=list[IntelSourceDTO])
async def list_intel_sources() -> list[IntelSourceDTO]:
    """列出舆情数据源配置（API Key 仅返回脱敏掩码）。"""
    rows = await _service.list_sentiment_sources()
    return [IntelSourceDTO.model_validate(row) for row in rows]


@router.put("/{source_id}", response_model=IntelSourceDTO)
async def save_intel_source(
    source_id: str,
    body: IntelSourceUpdateRequest = Body(default_factory=IntelSourceUpdateRequest),
    intel: Any = Depends(get_intel_runtime),
) -> IntelSourceDTO:
    """更新舆情数据源配置并通知舆情运行时重载。"""
    updated = await _service.save_sentiment_source(source_id, body.model_dump(exclude_unset=True))
    with contextlib.suppress(Exception):
        if intel is not None:
            await intel.reload()
    return IntelSourceDTO.model_validate(updated)


__all__ = ["router"]
