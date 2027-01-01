"""系统模块 API 路由：系统信息与数据清理（标准静态 APIRouter）。"""

from __future__ import annotations

import gc
import os
from collections.abc import Awaitable, Callable
from typing import Any

import structlog
from fastapi import APIRouter, Body, Depends

from astra_trade import __version__
from astra_trade.backend.infra.http import (
    BadRequestError,
    ServiceUnavailableError,
    require_auth,
)
from astra_trade.backend.modules.system import service as _system_service
from astra_trade.backend.modules.system.api.dependencies import (
    MarketHistoryArchiver,
    MarketHistoryPruner,
    get_app_settings,
    get_manager,
    get_market_history_archiver,
    get_market_history_pruner,
    get_worker_cleanup,
)
from astra_trade.backend.modules.system.common import (
    CLEANUP_SCOPES,
    DEFAULT_MARKET_HISTORY_KEEP_DAYS,
    KEEP_DAYS_MAX,
    KEEP_DAYS_MIN,
)
from astra_trade.backend.modules.system.models.dto import (
    SystemCleanupRequest,
    SystemCleanupResponse,
    SystemInfoDTO,
)
from astra_trade.common.config import Settings
from astra_trade.common.utils.memory import own_rss
from astra_trade.common.utils.time import utc_now_ms

router = APIRouter(prefix="/api/system", tags=["system"], dependencies=[Depends(require_auth)])
logger = structlog.get_logger(__name__)


def _memory_snapshot() -> dict[str, int | None]:
    """采集后台服务进程的常驻内存（字节）。"""
    return {"backend": own_rss()}


def _job_statuses(manager: Any) -> list[dict[str, Any]]:
    """读取受管后台 job 的状态快照；不含该能力的替身管理器返回空列表。"""
    provider = getattr(manager, "job_statuses", None)
    if not callable(provider):
        return []
    return list(provider())


@router.get("/info", response_model=SystemInfoDTO)
async def system_info(
    settings: Settings = Depends(get_app_settings),
    manager: Any = Depends(get_manager),
) -> SystemInfoDTO:
    """系统与数据库信息。"""
    database = settings.database_path
    return SystemInfoDTO(
        version=__version__,
        environment=settings.environment,
        data_dir=str(settings.data_dir),
        logs_dir=str(settings.logs_dir),
        database_path=str(database),
        database_exists=database.exists(),
        database_size=_system_service.file_size(database),
        database_wal_size=_system_service.file_size(database.parent / f"{database.name}-wal"),
        pid=os.getpid(),
        memory=_memory_snapshot(),
        last_cleanup_ms=await _system_service.read_last_cleanup_ms(),
        backend=manager.status().model_dump(),
        jobs=_job_statuses(manager),
    )


@router.post("/cleanup", response_model=SystemCleanupResponse)
async def system_cleanup(
    body: SystemCleanupRequest = Body(default_factory=SystemCleanupRequest),
    settings: Settings = Depends(get_app_settings),
    worker_cleanup: Callable[[bool], Awaitable[dict[str, Any]]] | None = Depends(
        get_worker_cleanup
    ),
    archiver: MarketHistoryArchiver | None = Depends(get_market_history_archiver),
    pruner: MarketHistoryPruner | None = Depends(get_market_history_pruner),
) -> SystemCleanupResponse:
    """释放内存残留或先归档后裁剪 K 线历史。"""
    scope = str(body.scope or "memory")
    if scope not in CLEANUP_SCOPES:
        raise BadRequestError(f"不支持的清理类型: {scope}（可选 {'/'.join(CLEANUP_SCOPES)}）")

    if scope == "market_history":
        keep_days = (
            DEFAULT_MARKET_HISTORY_KEEP_DAYS if body.keep_days is None else int(body.keep_days)
        )
        if not KEEP_DAYS_MIN <= keep_days <= KEEP_DAYS_MAX:
            raise BadRequestError(
                f"keep_days 超出范围（{KEEP_DAYS_MIN}..{KEEP_DAYS_MAX}）: {keep_days}"
            )
        if archiver is None:
            raise ServiceUnavailableError("行情历史归档服务未注入，已中止裁剪以防数据丢失")
        if pruner is None:
            raise ServiceUnavailableError("行情历史清理服务未注入")
        cutoff_ms = utc_now_ms() - keep_days * 86_400_000
        archived_count = 0
        try:
            arch_res = await archiver(cutoff_ms)
        except Exception as exc:
            logger.error("system.cleanup_archive_error", cutoff_ms=cutoff_ms, error=str(exc))
            raise ServiceUnavailableError("行情历史归档失败，已中止裁剪") from exc
        if isinstance(arch_res, tuple):
            archived_ok = bool(arch_res[0])
            archived_count = int(arch_res[1]) if len(arch_res) > 1 else 0
            archive_err = str(arch_res[2]) if len(arch_res) > 2 else ""
        else:
            archived_ok = bool(arch_res)
            archive_err = ""
        if not archived_ok:
            logger.error(
                "system.cleanup_archive_failed",
                cutoff_ms=cutoff_ms,
                error=archive_err or "archive returned False",
            )
            raise ServiceUnavailableError("行情历史归档校验未通过，已中止裁剪")

        deleted = await pruner(cutoff_ms)
        await _system_service.shrink_db_memory()
        database = settings.database_path
        details: dict[str, Any] = {
            "archived_rows": archived_count,
            "deleted_rows": deleted,
            "cutoff_ms": cutoff_ms,
            "keep_days": keep_days,
            "database_size": _system_service.file_size(database),
            "database_wal_size": _system_service.file_size(
                database.parent / f"{database.name}-wal"
            ),
        }
        return SystemCleanupResponse(
            scope=scope,
            released_bytes=0,
            before={},
            after={},
            details=details,
        )

    before = _memory_snapshot()
    cleanup_details: dict[str, Any] = {}
    try:
        if worker_cleanup is None:
            cleanup_details["worker"] = {"error": "worker cleanup unavailable"}
        else:
            cleanup_details["worker"] = await worker_cleanup(bool(body.deep))
    except Exception as exc:
        logger.warning("system.cleanup_worker_error", error=str(exc))
        cleanup_details["worker"] = {"error": "worker cleanup failed"}

    for _ in range(2):
        gc.collect()
    await _system_service.shrink_db_memory()
    after = _memory_snapshot()
    cleaned_at_ms = utc_now_ms()
    await _system_service.save_last_cleanup_ms(cleaned_at_ms)
    return SystemCleanupResponse(
        scope=scope,
        released_bytes=_system_service.released_bytes(before, after),
        before=before,
        after=after,
        last_cleanup_ms=cleaned_at_ms,
        details=cleanup_details,
    )


__all__ = ["router"]
