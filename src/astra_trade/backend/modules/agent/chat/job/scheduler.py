"""T19 对话只读/导出定时任务与过期文件清理受管 Job。"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CHAT_SCHEDULER_JOB_NAME = "chat.scheduler"
CHAT_RETENTION_JOB_NAME = "chat.retention"

_RISK_ORDER = {"L0": 0, "L1": 1, "L2": 2, "L3": 3, "L4": 4}


@dataclass(slots=True)
class ScheduledReportTask:
    """定时只读/导出任务定义（硬约束 ``max_level <= L1``）。"""

    task_id: str
    name: str
    interval_seconds: float
    runner: Callable[[], Awaitable[dict[str, Any]]]
    max_level: str = "L1"
    enabled: bool = True
    last_run_at: float = 0.0

    def __post_init__(self) -> None:
        """强制禁止定时任务配置超出 L1 的副作用权限。"""
        lvl = self.max_level.upper()
        if lvl not in _RISK_ORDER or _RISK_ORDER[lvl] > _RISK_ORDER["L1"]:
            raise ValueError(f"定时报告任务仅允许 L0/L1 级别，拒绝: {self.max_level}")
        self.max_level = lvl


class ChatSchedulerJob:
    """只读/导出型对话定时调度器（托管于 ``JobManager``）。"""

    def __init__(
        self,
        *,
        notify: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        poll_seconds: float = 30.0,
        report_service_provider: Callable[[], Any] | None = None,
    ) -> None:
        """创建调度器。"""
        self._tasks: dict[str, ScheduledReportTask] = {}
        self._notify = notify
        self._poll_seconds = poll_seconds
        self._report_service_provider = report_service_provider

    def register(self, task: ScheduledReportTask) -> None:
        """注册定时只读/导出任务。"""
        self._tasks[task.task_id] = task

    async def run_due_once(self, *, now: float | None = None) -> list[dict[str, Any]]:
        """执行所有到期任务并通过回调推送完成通知。"""
        current = now if now is not None else time.monotonic()
        outputs: list[dict[str, Any]] = []
        for task in list(self._tasks.values()):
            if not task.enabled:
                continue
            if task.last_run_at > 0 and current - task.last_run_at < task.interval_seconds:
                continue
            task.last_run_at = current
            result = await task.runner()
            event = {
                "type": "chat_report_ready",
                "task_id": task.task_id,
                "name": task.name,
                **result,
            }
            outputs.append(event)
            if self._notify is not None:
                await self._notify(event)
        if self._report_service_provider is not None:
            report_svc = self._report_service_provider()
            run_due = getattr(report_svc, "run_due_tasks", None) if report_svc else None
            if callable(run_due):
                try:
                    runs = await run_due()
                    for run in runs or ():
                        event = {
                            "type": "chat_report_ready",
                            "task_id": run.get("task_id", ""),
                            "run_id": run.get("run_id", ""),
                            "status": run.get("status", ""),
                        }
                        outputs.append(event)
                        if self._notify is not None:
                            await self._notify(event)
                except Exception:
                    pass
        return outputs

    async def run_loop(self, stop_event: asyncio.Event) -> None:
        """受管 Job 长驻循环入口。"""
        while not stop_event.is_set():
            await self.run_due_once()
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=self._poll_seconds)
            except TimeoutError:
                continue


def prune_expired_files(directory: Path, *, max_age_days: int, now_ts: float | None = None) -> int:
    """清理指定目录下超过保留天数的旧文件，返回删除数量。"""
    if max_age_days <= 0 or not directory.is_dir():
        return 0
    current = now_ts if now_ts is not None else time.time()
    cutoff = current - max_age_days * 86400.0
    removed = 0
    for path in directory.rglob("*"):
        if not path.is_file():
            continue
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink(missing_ok=True)
                removed += 1
        except OSError:
            continue
    return removed


class ChatRetentionJob:
    """按保留天数定期清理附件、数据集与导出文件（托管于 ``JobManager``）。"""

    def __init__(
        self,
        *,
        attachments_dir: Path,
        datasets_dir: Path,
        exports_dir: Path,
        attachment_days: int = 30,
        dataset_days: int = 7,
        export_days: int = 30,
        interval_seconds: float = 3600.0,
    ) -> None:
        """创建清理任务。"""
        self._attachments_dir = attachments_dir
        self._datasets_dir = datasets_dir
        self._exports_dir = exports_dir
        self._attachment_days = attachment_days
        self._dataset_days = dataset_days
        self._export_days = export_days
        self._interval_seconds = interval_seconds

    def run_once(self, *, now_ts: float | None = None) -> dict[str, int]:
        """执行一次过期文件清理并返回各目录清理数量。"""
        return {
            "attachments": prune_expired_files(
                self._attachments_dir, max_age_days=self._attachment_days, now_ts=now_ts
            ),
            "datasets": prune_expired_files(
                self._datasets_dir, max_age_days=self._dataset_days, now_ts=now_ts
            ),
            "exports": prune_expired_files(
                self._exports_dir, max_age_days=self._export_days, now_ts=now_ts
            ),
        }

    async def run_loop(self, stop_event: asyncio.Event) -> None:
        """受管 Job 长驻循环入口。"""
        while not stop_event.is_set():
            await asyncio.to_thread(self.run_once)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=self._interval_seconds)
            except TimeoutError:
                continue


__all__ = [
    "CHAT_RETENTION_JOB_NAME",
    "CHAT_SCHEDULER_JOB_NAME",
    "ChatRetentionJob",
    "ChatSchedulerJob",
    "ScheduledReportTask",
    "prune_expired_files",
]
