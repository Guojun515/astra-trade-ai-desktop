"""受管后台 job 异常捕获、退避重启与优雅退出测试。"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import pytest

from astra_trade.backend.jobs import JobManager, ManagedJob


async def _wait_until(predicate: Callable[[], bool], *, timeout: float = 1.0) -> None:
    """等待条件成立，超时抛出断言错误。"""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() > deadline:
            raise AssertionError("condition not reached in time")
        await asyncio.sleep(0.005)


async def test_managed_job_restarts_after_unhandled_exception() -> None:
    """未捕获异常不会杀死任务，记录错误并按退避策略重启。"""
    attempts = 0
    stop_seen: asyncio.Event | None = None

    async def runner(stop_event: asyncio.Event) -> None:
        nonlocal attempts, stop_seen
        attempts += 1
        stop_seen = stop_event
        if attempts < 3:
            raise RuntimeError(f"boom-{attempts}")
        await stop_event.wait()

    job = ManagedJob(
        "flaky",
        runner,
        backoff_initial_seconds=0.001,
        backoff_max_seconds=0.005,
    )
    job.start()
    await _wait_until(lambda: attempts >= 3 and job.snapshot()["state"] == "running")
    snapshot = job.snapshot()
    assert snapshot["restarts"] == 2
    assert snapshot["consecutive_failures"] == 2
    assert snapshot["last_error"] == "boom-2"
    await job.stop()
    assert stop_seen is not None and stop_seen.is_set()
    assert job.snapshot()["state"] == "stopped"
    assert job.snapshot()["last_finished_at_ms"] is not None


async def test_managed_job_backoff_delay_is_capped() -> None:
    """退避延迟按指数增长并受上限约束。"""

    async def runner(stop_event: asyncio.Event) -> None:
        await stop_event.wait()

    job = ManagedJob(
        "backoff-calc",
        runner,
        backoff_initial_seconds=2.0,
        backoff_max_seconds=5.0,
    )
    assert job.backoff_delay(0) == 0.0
    assert job.backoff_delay(1) == 2.0
    assert job.backoff_delay(2) == 4.0
    assert job.backoff_delay(3) == 5.0


async def test_managed_job_runner_normal_return_stops_without_restart() -> None:
    """Runner 正常返回时任务结束且不触发异常重启。"""

    async def runner(stop_event: asyncio.Event) -> None:
        return None

    job = ManagedJob("once", runner)
    job.start()
    await _wait_until(lambda: job.snapshot()["state"] == "stopped")
    snapshot = job.snapshot()
    assert snapshot["restarts"] == 0
    assert snapshot["consecutive_failures"] == 0
    assert snapshot["last_finished_at_ms"] is not None


async def test_managed_job_stop_during_backoff_does_not_run_again() -> None:
    """退避等待期间停止应立即退出，不再重启 runner。"""
    attempts = 0

    async def runner(stop_event: asyncio.Event) -> None:
        nonlocal attempts
        attempts += 1
        raise RuntimeError("fail")

    job = ManagedJob(
        "backoff",
        runner,
        backoff_initial_seconds=5.0,
        backoff_max_seconds=5.0,
    )
    job.start()
    await _wait_until(
        lambda: job.snapshot()["state"] == "restarting" and job.snapshot()["restarts"] >= 1
    )
    await asyncio.wait_for(job.stop(), timeout=0.5)
    assert attempts == 1
    assert job.snapshot()["state"] == "stopped"


async def test_managed_job_stable_run_resets_consecutive_failures() -> None:
    """稳定运行超过阈值后失败计数归零，避免长期 job 退避时间永久锁死。"""
    calls = 0

    async def runner(stop_event: asyncio.Event) -> None:
        nonlocal calls
        calls += 1
        if calls <= 2:
            raise RuntimeError(f"quick-{calls}")
        if calls == 3:
            await asyncio.sleep(0.02)
            raise RuntimeError("long-run")
        await stop_event.wait()

    job = ManagedJob(
        "stable",
        runner,
        backoff_initial_seconds=0.001,
        backoff_max_seconds=0.002,
        stable_after_seconds=0.01,
    )
    job.start()
    await _wait_until(lambda: calls >= 4 and job.snapshot()["state"] == "running")
    snapshot = job.snapshot()
    assert snapshot["restarts"] == 3
    assert snapshot["consecutive_failures"] == 1
    assert snapshot["last_error"] == "long-run"
    await job.stop()


async def test_managed_job_start_is_idempotent() -> None:
    """运行中重复 start 不会创建第二份 runner。"""
    started = asyncio.Event()
    runs = 0

    async def runner(stop_event: asyncio.Event) -> None:
        nonlocal runs
        runs += 1
        started.set()
        await stop_event.wait()

    job = ManagedJob("idempotent", runner)
    job.start()
    await asyncio.wait_for(started.wait(), timeout=1.0)
    job.start()
    await asyncio.sleep(0.01)
    assert runs == 1
    await job.stop()


async def test_managed_job_rejects_start_while_stopping() -> None:
    """停止流程未结束时拒绝启动，杜绝旧 runner 被重新拉起形成双份任务。"""
    started = asyncio.Event()
    release = asyncio.Event()

    async def runner(stop_event: asyncio.Event) -> None:
        started.set()
        await release.wait()

    job = ManagedJob("stopping", runner, stop_timeout_seconds=1.0)
    job.start()
    await asyncio.wait_for(started.wait(), timeout=1.0)
    stop_task = asyncio.create_task(job.stop())
    await _wait_until(lambda: job.snapshot()["state"] == "stopping")
    with pytest.raises(RuntimeError, match="正在停止"):
        job.start()
    release.set()
    await asyncio.wait_for(stop_task, timeout=1.0)
    assert job.snapshot()["state"] == "stopped"
    assert job.snapshot()["restarts"] == 0


async def test_managed_job_concurrent_stops_do_not_double_run() -> None:
    """并发 stop 安全收尾，不重复运行 runner，且停止完成后可再次启动。"""
    started = asyncio.Event()
    runs = 0

    async def runner(stop_event: asyncio.Event) -> None:
        nonlocal runs
        runs += 1
        started.set()
        await stop_event.wait()

    job = ManagedJob("concurrent", runner)
    job.start()
    await asyncio.wait_for(started.wait(), timeout=1.0)
    await asyncio.wait_for(asyncio.gather(job.stop(), job.stop()), timeout=1.0)
    assert runs == 1
    assert job.snapshot()["state"] == "stopped"

    job.start()
    await _wait_until(lambda: runs == 2 and job.snapshot()["state"] == "running")
    await job.stop()


async def test_managed_job_stop_propagates_caller_cancellation() -> None:
    """Stop 被取消时清理子任务后必须重新抛出 CancelledError。"""
    started = asyncio.Event()
    cleanup_done = asyncio.Event()

    async def runner(stop_event: asyncio.Event) -> None:
        started.set()
        try:
            await asyncio.sleep(60)
        finally:
            cleanup_done.set()

    job = ManagedJob("cancel", runner, stop_timeout_seconds=1.0)
    job.start()
    await asyncio.wait_for(started.wait(), timeout=1.0)
    stopper = asyncio.create_task(job.stop())
    await _wait_until(lambda: job.snapshot()["state"] == "stopping")
    stopper.cancel()
    with pytest.raises(asyncio.CancelledError):
        await stopper
    assert cleanup_done.is_set()
    assert job.snapshot()["state"] == "stopped"


async def test_managed_job_stop_bounded_when_runner_swallows_cancel() -> None:
    """Runner 吞掉取消时停止仍在有界时间内返回并标记错误，不挂死停机。"""
    started = asyncio.Event()
    finished = asyncio.Event()
    release = asyncio.Event()

    async def runner(stop_event: asyncio.Event) -> None:
        started.set()
        try:
            while not release.is_set():
                try:
                    await asyncio.sleep(0.005)
                except asyncio.CancelledError:
                    continue
        finally:
            finished.set()

    job = ManagedJob("swallow-cancel", runner, stop_timeout_seconds=0.02)
    job.start()
    await asyncio.wait_for(started.wait(), timeout=1.0)
    await asyncio.wait_for(job.stop(), timeout=0.5)
    snapshot = job.snapshot()
    assert snapshot["state"] == "error"
    assert snapshot["last_error"] == "后台任务停止超时"

    # 放行残留任务，避免测试结束时留下悬挂 task。
    release.set()
    await asyncio.wait_for(finished.wait(), timeout=1.0)
    await _wait_until(lambda: job.snapshot()["state"] == "stopped")


async def test_job_manager_stop_all_bounds_hanging_job_stop() -> None:
    """JobManager.stop_all 对挂死的 stop 实现有外层超时保护。"""

    class _HangingStopJob:
        name = "test.hang"
        stop_timeout_seconds = 0.02

        async def stop(self) -> None:
            await asyncio.sleep(60)

    manager = JobManager()
    manager.register(_HangingStopJob())  # type: ignore[arg-type]
    await asyncio.wait_for(manager.stop_all(), timeout=0.5)


async def test_job_manager_isolates_jobs_and_tracks_status() -> None:
    """单个 job 反复异常不影响其他 job，管理器可查询、重启与整体停止。"""
    attempts = 0
    healthy_started = asyncio.Event()

    async def failing(stop_event: asyncio.Event) -> None:
        nonlocal attempts
        attempts += 1
        raise RuntimeError("job failed")

    async def healthy(stop_event: asyncio.Event) -> None:
        healthy_started.set()
        await stop_event.wait()

    manager = JobManager()
    manager.register_runner(
        "test.fail",
        failing,
        backoff_initial_seconds=0.01,
        backoff_max_seconds=0.02,
    )
    manager.register_runner("test.ok", healthy)
    with pytest.raises(ValueError, match="重复注册"):
        manager.register_runner("test.ok", healthy)

    manager.start_all()
    await asyncio.wait_for(healthy_started.wait(), timeout=1.0)
    await _wait_until(
        lambda: attempts >= 1 and (manager.status("test.fail") or {}).get("restarts", 0) >= 1
    )
    statuses = {item["name"]: item for item in manager.snapshot()}
    assert statuses["test.ok"]["state"] == "running"
    assert statuses["test.fail"]["restarts"] >= 1
    assert statuses["test.fail"]["last_error"] == "job failed"

    await manager.restart("test.ok")
    status = manager.status("test.ok")
    assert status is not None and status["state"] == "running"

    await manager.stop_all()
    assert manager.status("test.ok")["state"] == "stopped"  # type: ignore[index]
    assert manager.status("test.fail")["state"] == "stopped"  # type: ignore[index]

    with pytest.raises(KeyError):
        await manager.start("missing")
