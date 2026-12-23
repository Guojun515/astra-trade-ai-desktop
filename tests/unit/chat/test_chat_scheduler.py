"""T19 对话定时只读/导出任务与过期文件清理测试。"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from astra_trade.backend.modules.agent.chat.job import (
    ChatRetentionJob,
    ChatSchedulerJob,
    ScheduledReportTask,
)


@pytest.mark.asyncio
async def test_chat_scheduler_enforces_l1_and_retention_cleans_expired(tmp_path: Path) -> None:
    """验证定时任务限制 <= L1、到期触发通知及过期文件清理。"""

    async def _gen() -> dict[str, object]:
        return {"export_id": "exp_1", "format": "md"}

    with pytest.raises(ValueError, match="L0/L1"):
        ScheduledReportTask("bad", "越权任务", 60.0, _gen, max_level="L2")

    notified: list[dict[str, object]] = []

    async def _notify(ev: dict[str, object]) -> None:
        notified.append(ev)

    sched = ChatSchedulerJob(notify=_notify)
    sched.register(ScheduledReportTask("daily", "每日复盘", 60.0, _gen, max_level="L1"))
    ran = await sched.run_due_once(now=100.0)
    assert len(ran) == 1
    assert notified[0]["type"] == "chat_report_ready"
    assert await sched.run_due_once(now=120.0) == []

    # 过期清理测试
    att_dir = tmp_path / "attachments"
    ds_dir = tmp_path / "datasets"
    exp_dir = tmp_path / "exports"
    for d in (att_dir, ds_dir, exp_dir):
        d.mkdir(parents=True)
    old_file = ds_dir / "old.jsonl"
    fresh_file = ds_dir / "fresh.jsonl"
    old_file.write_text("{}", encoding="utf-8")
    fresh_file.write_text("{}", encoding="utf-8")
    now_ts = time.time()
    os.utime(old_file, (now_ts - 10 * 86400, now_ts - 10 * 86400))

    retention = ChatRetentionJob(
        attachments_dir=att_dir,
        datasets_dir=ds_dir,
        exports_dir=exp_dir,
        dataset_days=7,
    )
    removed = retention.run_once(now_ts=now_ts)
    assert removed["datasets"] == 1
    assert not old_file.exists()
    assert fresh_file.exists()
