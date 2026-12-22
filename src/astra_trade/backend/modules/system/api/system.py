"""系统模块 API 路由：系统信息与数据清理。"""
# mypy: disable-error-code="no-any-return"

from __future__ import annotations

import gc
import os
from typing import Any

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException

from astra_trade import __version__
from astra_trade.backend.infra.context import GatewayContext
from astra_trade.backend.modules.system import service as _system_service
from astra_trade.backend.modules.system.common import (
    CLEANUP_SCOPES,
    DEFAULT_MARKET_HISTORY_KEEP_DAYS,
    KEEP_DAYS_MAX,
    KEEP_DAYS_MIN,
)
from astra_trade.common.utils.memory import own_rss, process_rss
from astra_trade.common.utils.time import utc_now_ms


def build_system_router(ctx: GatewayContext, app: FastAPI) -> APIRouter:
    """构建系统信息与数据清理路由。"""
    router = APIRouter()
    settings = ctx.settings
    manager = ctx.manager
    require_token = ctx.require_token

    def _memory_snapshot() -> dict[str, int | None]:
        """采集 Supervisor 与各子进程的常驻内存（字节）。

        子进程未运行时 ``pid`` 为空，对应值直接给 ``None``，
        由界面显示为 ``--``，不参与释放量统计。
        """
        snapshot: dict[str, int | None] = {"supervisor": own_rss()}
        for process in manager.snapshot().processes:
            snapshot[process.name] = process_rss(process.pid)
        return snapshot

    def _job_statuses() -> list[dict[str, Any]]:
        """读取受管后台 job 的状态快照；不含该能力的替身管理器返回空列表。"""
        provider = getattr(manager, "job_statuses", None)
        if not callable(provider):
            return []
        return list(provider())

    async def _prune_market_history(keep_days: int) -> dict[str, Any]:
        """删除超过保留期的已收盘 K 线，并归还 SQLite 页缓存。

        Args:
            keep_days: 保留最近多少天的 K 线。

        Returns:
            含删除行数、保留截止时间与清理后库大小的结果。
        """
        from astra_trade.backend.infra.db import shrink_memory

        pruner = ctx.market_history_pruner
        if pruner is None:
            raise RuntimeError("行情历史清理服务未注入")
        cutoff_ms = utc_now_ms() - keep_days * 86_400_000
        deleted = await pruner(cutoff_ms)
        # 删完立刻截断 WAL，否则磁盘空间要等下次检查点才回落。
        await shrink_memory()
        database = settings.database_path
        return {
            "deleted_rows": deleted,
            "cutoff_ms": cutoff_ms,
            "keep_days": keep_days,
            "database_size": _system_service.file_size(database),
            "database_wal_size": _system_service.file_size(
                database.parent / f"{database.name}-wal"
            ),
        }

    @router.get("/api/system/info", dependencies=[Depends(require_token)])
    async def system_info() -> dict[str, Any]:
        """系统与数据库信息。"""
        database = settings.database_path
        return {
            "version": __version__,
            "environment": settings.environment,
            "data_dir": str(settings.data_dir),
            "logs_dir": str(settings.logs_dir),
            "database_path": str(database),
            "database_exists": database.exists(),
            "database_size": _system_service.file_size(database),
            # WAL 不截断时会持续占用磁盘，单独暴露便于排查。
            "database_wal_size": _system_service.file_size(
                database.parent / f"{database.name}-wal"
            ),
            "pid": os.getpid(),
            # 各进程常驻内存，供设置页展示与清理前后对比。
            "memory": _memory_snapshot(),
            # 上次内存清理时间（UTC 毫秒）持久化在 sys_config，重启后仍可回显。
            "last_cleanup_ms": await _system_service.read_last_cleanup_ms(),
            "processes": [item.model_dump() for item in manager.snapshot().processes],
            "jobs": _job_statuses(),
        }

    @router.post("/api/system/cleanup", dependencies=[Depends(require_token)])
    async def system_cleanup(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        """释放内存残留或裁剪 K 线历史。

        ``scope=memory`` 只清订阅退订后残留的行情快照与缓存，不动当前
        订阅品种，避免界面闪烁；``scope=market_history`` 按保留天数删除
        已收盘 K 线并截断 WAL，属于不可逆操作，由界面二次确认。

        Args:
            body: ``{"scope", "deep", "keep_days"}``。

        Returns:
            含释放字节数、清理前后进程内存快照、本次清理时间与细则的结果。
        """
        scope = str(body.get("scope") or "memory")
        if scope not in CLEANUP_SCOPES:
            raise HTTPException(
                status_code=400,
                detail=f"不支持的清理类型: {scope}（可选 {'/'.join(CLEANUP_SCOPES)}）",
            )

        if scope == "market_history":
            # 0 是合法输入（用于验证拦截），不能用 ``or`` 兼底成默认值。
            raw_days = body.get("keep_days")
            try:
                keep_days = int(DEFAULT_MARKET_HISTORY_KEEP_DAYS if raw_days is None else raw_days)
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail="keep_days 必须是整数") from exc
            if not KEEP_DAYS_MIN <= keep_days <= KEEP_DAYS_MAX:
                raise HTTPException(
                    status_code=400,
                    detail=f"keep_days 超出范围（{KEEP_DAYS_MIN}..{KEEP_DAYS_MAX}）: {keep_days}",
                )
            details = await _prune_market_history(keep_days)
            return {
                "scope": scope,
                "released_bytes": 0,
                "before": {},
                "after": {},
                "details": details,
            }

        from astra_trade.backend.infra.db import shrink_memory

        deep = bool(body.get("deep", False))
        before = _memory_snapshot()
        cleanup_details: dict[str, Any] = {}
        # 行情残留与 TTL 缓存在交易运行时内，是内存残留的主要来源。
        # 清理失败时仍要继续清 Supervisor 自己，因此这里吞掉异常。
        try:
            cleanup = ctx.worker_cleanup
            if cleanup is None:
                cleanup_details["worker"] = {"error": "worker cleanup unavailable"}
            else:
                cleanup_details["worker"] = await cleanup(deep)
        except Exception as exc:
            cleanup_details["worker"] = {"error": str(exc)}

        for _ in range(2):
            gc.collect()
        await shrink_memory()
        after = _memory_snapshot()
        # 清理成功后落盘，重启后设置页仍能显示上次清理时间。
        cleaned_at_ms = utc_now_ms()
        await _system_service.save_last_cleanup_ms(cleaned_at_ms)
        return {
            "scope": scope,
            "released_bytes": _system_service.released_bytes(before, after),
            "before": before,
            "after": after,
            "last_cleanup_ms": cleaned_at_ms,
            "details": cleanup_details,
        }

    return router
