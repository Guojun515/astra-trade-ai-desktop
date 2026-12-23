"""对话定时任务与清理受管 Job 包门面。"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from astra_trade.backend.modules.agent.chat.job.scheduler import (
        CHAT_RETENTION_JOB_NAME as CHAT_RETENTION_JOB_NAME,
    )
    from astra_trade.backend.modules.agent.chat.job.scheduler import (
        CHAT_SCHEDULER_JOB_NAME as CHAT_SCHEDULER_JOB_NAME,
    )
    from astra_trade.backend.modules.agent.chat.job.scheduler import (
        ChatRetentionJob as ChatRetentionJob,
    )
    from astra_trade.backend.modules.agent.chat.job.scheduler import (
        ChatSchedulerJob as ChatSchedulerJob,
    )
    from astra_trade.backend.modules.agent.chat.job.scheduler import (
        ScheduledReportTask as ScheduledReportTask,
    )
    from astra_trade.backend.modules.agent.chat.job.scheduler import (
        prune_expired_files as prune_expired_files,
    )

_EXPORT_MODULES: dict[str, str] = {
    "CHAT_RETENTION_JOB_NAME": "astra_trade.backend.modules.agent.chat.job.scheduler",
    "CHAT_SCHEDULER_JOB_NAME": "astra_trade.backend.modules.agent.chat.job.scheduler",
    "ChatRetentionJob": "astra_trade.backend.modules.agent.chat.job.scheduler",
    "ChatSchedulerJob": "astra_trade.backend.modules.agent.chat.job.scheduler",
    "ScheduledReportTask": "astra_trade.backend.modules.agent.chat.job.scheduler",
    "prune_expired_files": "astra_trade.backend.modules.agent.chat.job.scheduler",
}


def __getattr__(name: str) -> Any:
    """按需懒加载门面导出。"""
    source = _EXPORT_MODULES.get(name)
    if source is None:
        raise AttributeError(name)
    return getattr(importlib.import_module(source), name)


__all__ = [
    "CHAT_RETENTION_JOB_NAME",
    "CHAT_SCHEDULER_JOB_NAME",
    "ChatRetentionJob",
    "ChatSchedulerJob",
    "ScheduledReportTask",
    "prune_expired_files",
]
