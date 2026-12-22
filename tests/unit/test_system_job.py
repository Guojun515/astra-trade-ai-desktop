"""系统定期清理 job 测试。"""

from __future__ import annotations

import asyncio

import pytest

from astra_trade.backend.modules.system.job import SystemCleanupJob


async def test_run_once_prunes_then_cleans_worker_without_duplicate_gc() -> None:
    """一次清理先裁剪过期 K 线再交给 worker 清理，不重复触发 GC/WAL 回收。"""
    calls: list[str] = []

    async def pruner(cutoff_ms: int) -> int:
        calls.append(f"prune:{cutoff_ms}")
        return 7

    async def worker_cleanup(deep: bool) -> dict[str, object]:
        calls.append(f"worker:{deep}")
        return {"cleared_keys": 3}

    async def shrink() -> None:
        calls.append("shrink")

    async def save(ts: int) -> None:
        calls.append(f"save:{ts}")

    job = SystemCleanupJob(
        interval_seconds=10,
        keep_days=30,
        worker_cleanup=worker_cleanup,
        market_history_pruner=pruner,
        memory_shrinker=shrink,
        save_last_cleanup=save,
    )
    now_ms = 10 * 86_400_000
    result = await job.run_once(now_ms=now_ms)

    assert calls == [
        f"prune:{now_ms - 30 * 86_400_000}",
        "worker:False",
        f"save:{now_ms}",
    ]
    assert result.cleaned_at_ms == now_ms
    assert result.keep_days == 30
    assert result.deleted_market_klines == 7
    assert result.worker_cleanup == {"cleared_keys": 3}
    assert result.worker_cleanup_error == ""
    assert job.last_run_ms == now_ms
    assert job.last_result == result


async def test_run_once_keeps_going_when_worker_cleanup_fails() -> None:
    """交易运行时缓存清理失败时改用本地 GC/shrink 兜底，不阻断清理流程。"""
    calls: list[str] = []

    async def pruner(cutoff_ms: int) -> int:
        calls.append("prune")
        return 0

    async def failing_worker(deep: bool) -> dict[str, object]:
        calls.append("worker")
        raise RuntimeError("worker cleanup boom")

    async def shrink() -> None:
        calls.append("shrink")

    async def save(ts: int) -> None:
        calls.append("save")

    job = SystemCleanupJob(
        worker_cleanup=failing_worker,
        market_history_pruner=pruner,
        memory_shrinker=shrink,
        save_last_cleanup=save,
    )
    result = await job.run_once(now_ms=1_700_000_000_000)

    assert calls == ["prune", "worker", "shrink", "save"]
    assert result.worker_cleanup is None
    assert "worker cleanup boom" in result.worker_cleanup_error
    assert job.last_run_ms == 1_700_000_000_000


async def test_run_once_uses_exception_type_when_worker_error_message_empty() -> None:
    """空消息异常也以异常类型记录，不与“无错误”混淆。"""

    async def failing_worker(deep: bool) -> dict[str, object]:
        raise RuntimeError()

    async def shrink() -> None:
        return None

    job = SystemCleanupJob(worker_cleanup=failing_worker, memory_shrinker=shrink)
    result = await job.run_once(now_ms=42)

    assert result.worker_cleanup_error == "RuntimeError"


async def test_run_once_pruner_failure_propagates_without_touching_state() -> None:
    """K 线裁剪失败直接上抛给受管 job 处理，不更新清理状态与时间。"""
    worker_called = False
    shrink_called = False
    save_called = False

    async def failing_pruner(cutoff_ms: int) -> int:
        raise RuntimeError("prune boom")

    async def worker_cleanup(deep: bool) -> dict[str, object]:
        nonlocal worker_called
        worker_called = True
        return {}

    async def shrink() -> None:
        nonlocal shrink_called
        shrink_called = True

    async def save(ts: int) -> None:
        nonlocal save_called
        save_called = True

    job = SystemCleanupJob(
        worker_cleanup=worker_cleanup,
        market_history_pruner=failing_pruner,
        memory_shrinker=shrink,
        save_last_cleanup=save,
    )
    with pytest.raises(RuntimeError, match="prune boom"):
        await job.run_once(now_ms=123)

    assert worker_called is False
    assert shrink_called is False
    assert save_called is False
    assert job.last_run_ms is None
    assert job.last_result is None


async def test_run_once_logs_and_continues_when_save_last_cleanup_fails() -> None:
    """清理时间落盘失败只记录日志，不影响本次清理结果返回。"""
    shrunk = False

    async def shrink() -> None:
        nonlocal shrunk
        shrunk = True

    async def failing_save(ts: int) -> None:
        raise OSError("disk readonly")

    job = SystemCleanupJob(memory_shrinker=shrink, save_last_cleanup=failing_save)
    result = await job.run_once(now_ms=42)

    assert shrunk is True
    assert result.cleaned_at_ms == 42
    assert job.last_run_ms == 42


async def test_run_once_without_pruner_only_reclaims_memory() -> None:
    """未注入 K 线裁剪器时只执行内存回收。"""
    shrunk = False

    async def shrink() -> None:
        nonlocal shrunk
        shrunk = True

    job = SystemCleanupJob(memory_shrinker=shrink)
    result = await job.run_once(now_ms=1)

    assert result.deleted_market_klines == 0
    assert result.worker_cleanup is None
    assert shrunk is True


async def test_run_once_uses_default_shrink_memory_when_worker_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """未注入回调时走 ``infra.db.shrink_memory`` 默认懒加载路径。"""
    import astra_trade.backend.infra.db.engine as db_engine

    called = False

    async def fake_shrink() -> None:
        nonlocal called
        called = True

    monkeypatch.setattr(db_engine, "shrink_memory", fake_shrink)  # type: ignore[attr-defined]
    job = SystemCleanupJob()
    result = await job.run_once(now_ms=1)

    assert called is True
    assert result.deleted_market_klines == 0


async def test_job_clamps_interval_and_keep_days() -> None:
    """间隔与保留天数会被约束在合法区间。"""
    job = SystemCleanupJob(interval_seconds=0, keep_days=0)
    assert job.interval_seconds == 0.01
    assert job.keep_days == 1

    job = SystemCleanupJob(keep_days=99_999)
    assert job.keep_days == 3650


async def test_run_loop_runs_periodically_and_stops_gracefully() -> None:
    """周期循环执行清理并在停止事件置位后优雅退出。"""
    stop_event = asyncio.Event()
    runs = 0

    async def pruner(cutoff_ms: int) -> int:
        nonlocal runs
        runs += 1
        return 0

    async def shrink() -> None:
        return None

    job = SystemCleanupJob(
        interval_seconds=3600,
        market_history_pruner=pruner,
        memory_shrinker=shrink,
    )

    async def stopper() -> None:
        while runs < 1:
            await asyncio.sleep(0.001)
        stop_event.set()

    await asyncio.wait_for(
        asyncio.gather(job.run_loop(stop_event), stopper()),
        timeout=1.0,
    )
    assert runs == 1


async def test_run_loop_skips_when_stop_event_already_set() -> None:
    """停止事件已置位时不再执行清理。"""
    stop_event = asyncio.Event()
    stop_event.set()
    runs = 0

    async def pruner(cutoff_ms: int) -> int:
        nonlocal runs
        runs += 1
        return 0

    job = SystemCleanupJob(market_history_pruner=pruner)
    await job.run_loop(stop_event)
    assert runs == 0
