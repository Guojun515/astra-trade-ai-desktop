"""定时报告任务与执行历史异步仓储。"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.infra.db import BaseRepository
from astra_trade.backend.modules.agent.models.entity import ReportRunRow, ReportTaskRow
from astra_trade.common.utils.time import utc_now_ms


def _load_json(raw: str | None, fallback: Any) -> Any:
    try:
        data = json.loads(raw or "")
        return data if isinstance(data, type(fallback)) else fallback
    except ValueError:
        return fallback


def task_to_dict(row: ReportTaskRow) -> dict[str, Any]:
    """将 ``ReportTaskRow`` 转换为字典。"""
    return {
        "task_id": row.task_id,
        "name": row.name,
        "template_type": row.template_type,
        "cron_expr": row.cron_expr,
        "timezone": row.timezone,
        "model_id": row.model_id or "",
        "scope": _load_json(row.scope_json, {}),
        "prompt_override": row.prompt_override,
        "channels": _load_json(row.channels_json, ["web"]),
        "enabled": bool(row.enabled),
        "last_run_at_ms": row.last_run_at_ms,
        "next_run_at_ms": row.next_run_at_ms,
        "created_at_ms": row.created_at_ms,
        "updated_at_ms": row.updated_at_ms,
    }


def run_to_dict(row: ReportRunRow) -> dict[str, Any]:
    """将 ``ReportRunRow`` 转换为字典。"""
    return {
        "run_id": row.run_id,
        "task_id": row.task_id,
        "trigger_source": row.trigger_source,
        "status": row.status,
        "fact_snapshot": _load_json(row.fact_snapshot_json, {}),
        "summary_md": row.summary_md,
        "report_path": row.report_path,
        "proposals": _load_json(row.proposals_json, []),
        "proposal_status": row.proposal_status,
        "model": row.model,
        "tokens_used": row.tokens_used,
        "latency_ms": row.latency_ms,
        "error": row.error,
        "created_at_ms": row.created_at_ms,
        "finished_at_ms": row.finished_at_ms,
    }


class ReportRepository(BaseRepository[ReportTaskRow]):
    """管理 ``report_task`` 与 ``report_run`` 的异步仓储。"""

    model = ReportTaskRow

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """绑定异步会话工厂。"""
        super().__init__(session_factory)
        self._session_factory = session_factory

    async def list_tasks(self, *, enabled_only: bool = False) -> list[dict[str, Any]]:
        """列出定时报告任务。"""

        async def _op(session: AsyncSession) -> list[dict[str, Any]]:
            stmt = select(ReportTaskRow).order_by(ReportTaskRow.created_at_ms.desc())
            if enabled_only:
                stmt = stmt.where(ReportTaskRow.enabled.is_(True))
            rows = (await session.scalars(stmt)).all()
            return [task_to_dict(row) for row in rows]

        return await self._read(_op)

    async def list_due_tasks(self, *, now_ms: int) -> list[dict[str, Any]]:
        """列出已到达执行时刻的启用报告任务。"""

        async def _op(session: AsyncSession) -> list[dict[str, Any]]:
            rows = (
                await session.scalars(
                    select(ReportTaskRow).where(
                        ReportTaskRow.enabled.is_(True),
                        ReportTaskRow.next_run_at_ms.is_not(None),
                        ReportTaskRow.next_run_at_ms <= int(now_ms),
                    )
                )
            ).all()
            return [task_to_dict(row) for row in rows]

        return await self._read(_op)

    async def get_task(self, task_id: str) -> dict[str, Any] | None:
        """按 ID 读取任务。"""

        async def _op(session: AsyncSession) -> dict[str, Any] | None:
            row = await session.get(ReportTaskRow, task_id)
            return task_to_dict(row) if row is not None else None

        return await self._read(_op)

    async def upsert_task(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """创建或更新报告任务。"""
        now = utc_now_ms()
        tid = str(payload["task_id"])

        async def _op(session: AsyncSession) -> dict[str, Any]:
            row = await session.get(ReportTaskRow, tid)
            if row is None:
                row = ReportTaskRow(
                    task_id=tid,
                    name=str(payload["name"]),
                    template_type=str(payload.get("template_type") or "daily_review"),
                    cron_expr=str(payload.get("cron_expr") or "0 9 * * *"),
                    timezone=str(payload.get("timezone") or "Asia/Shanghai"),
                    model_id=str(payload.get("model_id") or "").strip(),
                    scope_json=json.dumps(dict(payload.get("scope") or {}), ensure_ascii=False),
                    prompt_override=str(payload.get("prompt_override") or ""),
                    channels_json=json.dumps(
                        list(payload.get("channels") or ["web"]), ensure_ascii=False
                    ),
                    enabled=bool(payload.get("enabled", True)),
                    last_run_at_ms=payload.get("last_run_at_ms"),
                    next_run_at_ms=payload.get("next_run_at_ms"),
                    created_at_ms=now,
                    updated_at_ms=now,
                )
                session.add(row)
            else:
                for col in (
                    "name",
                    "template_type",
                    "cron_expr",
                    "timezone",
                    "model_id",
                    "prompt_override",
                ):
                    if col in payload and payload[col] is not None:
                        setattr(
                            row,
                            col,
                            str(payload[col]).strip() if col == "model_id" else str(payload[col]),
                        )
                if "scope" in payload and payload["scope"] is not None:
                    row.scope_json = json.dumps(dict(payload["scope"]), ensure_ascii=False)
                if "channels" in payload and payload["channels"] is not None:
                    row.channels_json = json.dumps(list(payload["channels"]), ensure_ascii=False)
                if "enabled" in payload and payload["enabled"] is not None:
                    row.enabled = bool(payload["enabled"])
                if "last_run_at_ms" in payload:
                    row.last_run_at_ms = payload["last_run_at_ms"]
                if "next_run_at_ms" in payload:
                    row.next_run_at_ms = payload["next_run_at_ms"]
                row.updated_at_ms = now
            await session.flush()
            return task_to_dict(row)

        return await self._write(_op)

    async def delete_task(self, task_id: str) -> bool:
        """删除报告任务（返回是否实际删除）。"""

        async def _op(session: AsyncSession) -> bool:
            res = await session.execute(
                delete(ReportTaskRow).where(ReportTaskRow.task_id == task_id)
            )
            return bool((getattr(res, "rowcount", 0) or 0) > 0)

        return await self._write(_op)

    async def create_run(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """创建一条报告执行记录。"""
        now = utc_now_ms()

        async def _op(session: AsyncSession) -> dict[str, Any]:
            row = ReportRunRow(
                run_id=str(payload["run_id"]),
                task_id=str(payload["task_id"]),
                trigger_source=str(payload.get("trigger_source") or "manual"),
                status=str(payload.get("status") or "running"),
                fact_snapshot_json=json.dumps(
                    dict(payload.get("fact_snapshot") or {}), ensure_ascii=False, default=str
                ),
                summary_md=str(payload.get("summary_md") or ""),
                report_path=str(payload.get("report_path") or ""),
                proposals_json=json.dumps(
                    list(payload.get("proposals") or []), ensure_ascii=False, default=str
                ),
                proposal_status=str(payload.get("proposal_status") or "none"),
                model=str(payload.get("model") or ""),
                tokens_used=int(payload.get("tokens_used") or 0),
                latency_ms=int(payload.get("latency_ms") or 0),
                error=str(payload.get("error") or ""),
                created_at_ms=int(payload.get("created_at_ms") or now),
                finished_at_ms=payload.get("finished_at_ms"),
            )
            session.add(row)
            await session.flush()
            return run_to_dict(row)

        return await self._write(_op)

    async def update_run(self, run_id: str, updates: Mapping[str, Any]) -> dict[str, Any] | None:
        """更新报告执行记录。"""

        async def _op(session: AsyncSession) -> dict[str, Any] | None:
            row = await session.get(ReportRunRow, run_id)
            if row is None:
                return None
            for col in ("status", "summary_md", "report_path", "proposal_status", "model", "error"):
                if col in updates and updates[col] is not None:
                    setattr(row, col, str(updates[col]))
            for col in ("tokens_used", "latency_ms"):
                if col in updates and updates[col] is not None:
                    setattr(row, col, int(updates[col]))
            if "fact_snapshot" in updates and updates["fact_snapshot"] is not None:
                row.fact_snapshot_json = json.dumps(
                    dict(updates["fact_snapshot"]), ensure_ascii=False, default=str
                )
            if "proposals" in updates and updates["proposals"] is not None:
                row.proposals_json = json.dumps(
                    list(updates["proposals"]), ensure_ascii=False, default=str
                )
            if "finished_at_ms" in updates:
                row.finished_at_ms = updates["finished_at_ms"]
            await session.flush()
            return run_to_dict(row)

        return await self._write(_op)

    async def get_run(self, run_id: str) -> dict[str, Any] | None:
        """读取单条报告执行记录。"""

        async def _op(session: AsyncSession) -> dict[str, Any] | None:
            row = await session.get(ReportRunRow, run_id)
            return run_to_dict(row) if row is not None else None

        return await self._read(_op)

    async def list_runs(
        self,
        *,
        task_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """列出报告执行历史（按创建时间倒序）。"""

        async def _op(session: AsyncSession) -> list[dict[str, Any]]:
            stmt = select(ReportRunRow).order_by(ReportRunRow.created_at_ms.desc()).limit(limit)
            if task_id:
                stmt = stmt.where(ReportRunRow.task_id == task_id)
            rows = (await session.scalars(stmt)).all()
            return [run_to_dict(row) for row in rows]

        return await self._read(_op)


__all__ = ["ReportRepository"]
