"""后台 job 级任务托管：独立异常捕获、退避重启与优雅退出。

业务模块 ``job/`` 目录中的长驻循环统一注册到 :class:`JobManager`，
由 ``BackendBootstrap`` 在模块运行时启动后拉起、停止运行时优雅收尾；
单个 job 未捕获异常只影响自身，不会拖垮交易守护或整个后台进程。
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

import structlog

from astra_trade.common.utils.time import utc_now_ms

logger = structlog.get_logger(__name__)

JobRunner = Callable[[asyncio.Event], Awaitable[None]]


@dataclass(slots=True)
class JobStatus:
    """受管 job 的状态快照。"""

    name: str
    state: str = "stopped"
    restarts: int = 0
    consecutive_failures: int = 0
    last_error: str | None = None
    started_at_ms: int | None = None
    last_finished_at_ms: int | None = None

    def to_dict(self) -> dict[str, Any]:
        """转为可序列化字典，供健康状态接口上报。"""
        return {
            "name": self.name,
            "state": self.state,
            "restarts": self.restarts,
            "consecutive_failures": self.consecutive_failures,
            "last_error": self.last_error,
            "started_at_ms": self.started_at_ms,
            "last_finished_at_ms": self.last_finished_at_ms,
        }


class ManagedJob:
    """单个受管后台任务。

    职责：
    - 独立包装 ``asyncio.Task`` 并捕获未处理异常，记录日志与状态；
    - 异常退出后按指数退避自动重启；
    - 通过停止事件实现优雅退出，超时后取消任务，并在彻底无法停止时
      保留任务引用，避免悬挂任务被提前析构。
    """

    def __init__(
        self,
        name: str,
        runner: JobRunner,
        *,
        backoff_initial_seconds: float = 1.0,
        backoff_max_seconds: float = 60.0,
        stable_after_seconds: float = 60.0,
        stop_timeout_seconds: float = 5.0,
    ) -> None:
        """绑定 job 名称、运行协程与重启策略。"""
        self._name = name
        self._runner = runner
        self._backoff_initial_seconds = max(0.0, float(backoff_initial_seconds))
        self._backoff_max_seconds = max(
            self._backoff_initial_seconds,
            float(backoff_max_seconds),
        )
        self._stable_after_seconds = max(0.0, float(stable_after_seconds))
        self._stop_timeout_seconds = max(0.0, float(stop_timeout_seconds))
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._active_stops = 0
        self._abandoned: set[asyncio.Task[None]] = set()
        self._status = JobStatus(name=name)

    @property
    def name(self) -> str:
        """Job 名称。"""
        return self._name

    @property
    def stop_timeout_seconds(self) -> float:
        """单次停止等待超时（秒）。"""
        return self._stop_timeout_seconds

    def snapshot(self) -> dict[str, Any]:
        """返回当前状态快照。"""
        return self._status.to_dict()

    def backoff_delay(self, failures: int) -> float:
        """计算第 ``failures`` 次连续失败后的退避秒数（指数增长并封顶）。"""
        if failures <= 0:
            return 0.0
        return min(
            self._backoff_max_seconds,
            self._backoff_initial_seconds * (2.0 ** (failures - 1)),
        )

    def start(self) -> None:
        """启动受管任务（幂等）。

        Raises:
            RuntimeError: 上一次停止流程尚未结束时拒绝启动，避免出现双份 runner。
        """
        if self._active_stops > 0:
            raise RuntimeError(f"后台任务正在停止，无法启动: {self._name}")
        if self._task is not None and not self._task.done():
            return
        stop_event = asyncio.Event()
        self._stop_event = stop_event
        self._status.state = "running"
        self._status.started_at_ms = utc_now_ms()
        task = asyncio.create_task(self._supervise(stop_event), name=f"job:{self._name}")
        self._task = task
        task.add_done_callback(self._on_task_done)

    async def stop(self) -> None:
        """优雅停止任务：置位停止事件，超时后取消任务，取消后仍有界等待。

        - 若调用方被取消，会先请求取消子任务并做有界清理，然后重新抛出
          ``CancelledError``；
        - 若 runner 吞掉取消且二次等待仍超时，保留任务引用并标记 ``error``，
          避免阻塞整个停机流程。
        """
        self._active_stops += 1
        task = self._task
        self._stop_event.set()
        try:
            if task is None:
                self._status.state = "stopped"
                return
            if not task.done():
                self._status.state = "stopping"
            try:
                finished = await self._wait_task(task, self._stop_timeout_seconds)
                if not finished:
                    logger.warning("backend.job_stop_timeout", job=self._name)
                    task.cancel()
                    finished = await self._wait_task(task, self._stop_timeout_seconds)
                if not finished:
                    logger.error("backend.job_cancel_timeout", job=self._name)
                    self._status.state = "error"
                    self._status.last_error = "后台任务停止超时"
                    self._abandon_task(task)
                    return
                self._status.state = "stopped"
                self._status.last_finished_at_ms = utc_now_ms()
            except asyncio.CancelledError:
                await self._stop_after_cancel(task)
                raise
        finally:
            self._active_stops -= 1
            if task is not None and task.done() and self._task is task:
                self._task = None

    async def _stop_after_cancel(self, task: asyncio.Task[None]) -> None:
        """调用方被取消时清理子任务并做有界等待。"""
        if task.done():
            self._status.state = "stopped"
            self._status.last_finished_at_ms = utc_now_ms()
            return
        task.cancel()
        try:
            finished = await self._wait_task(task, self._stop_timeout_seconds)
        except asyncio.CancelledError:
            finished = task.done()
        if finished:
            self._status.state = "stopped"
            self._status.last_finished_at_ms = utc_now_ms()
            return
        logger.error("backend.job_cancel_timeout", job=self._name)
        self._status.state = "error"
        self._status.last_error = "后台任务停止超时"
        self._abandon_task(task)

    @staticmethod
    async def _wait_task(task: asyncio.Task[None], timeout: float) -> bool:
        """等待任务结束；返回 ``False`` 表示超时。"""
        done, _ = await asyncio.wait({task}, timeout=max(0.0, timeout))
        return bool(done)

    def _abandon_task(self, task: asyncio.Task[None]) -> None:
        """保留无法取消的残留任务引用，待其真正结束时由回调回收。"""
        if task.done():
            if self._task is task:
                self._task = None
            return
        self._abandoned.add(task)
        logger.error("backend.job_abandoned", job=self._name)

    def _on_task_done(self, task: asyncio.Task[None]) -> None:
        """任务结束时回收引用并记录未预期异常。"""
        self._abandoned.discard(task)
        if self._task is task:
            self._task = None
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            logger.warning(
                "backend.job_crashed",
                job=self._name,
                error=str(exc) or type(exc).__name__,
            )

    async def restart(self) -> None:
        """重启任务（保留累计异常重启次数）。"""
        await self.stop()
        self.start()

    async def _supervise(self, stop_event: asyncio.Event) -> None:
        """监督 job 运行：异常捕获、退避等待与重启。"""
        failures = 0
        while not stop_event.is_set():
            run_started = time.monotonic()
            self._status.state = "running"
            self._status.started_at_ms = utc_now_ms()
            try:
                await self._runner(stop_event)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if time.monotonic() - run_started >= self._stable_after_seconds:
                    failures = 0
                failures += 1
                self._status.restarts += 1
                self._status.consecutive_failures = failures
                self._status.last_error = str(exc) or type(exc).__name__
                self._status.last_finished_at_ms = utc_now_ms()
                logger.exception("backend.job_failed", job=self._name, failures=failures)
                if stop_event.is_set():
                    break
                self._status.state = "restarting"
                delay = self.backoff_delay(failures)
                with suppress(TimeoutError):
                    await asyncio.wait_for(stop_event.wait(), timeout=delay)
                continue
            else:
                # runner 正常返回：按任务主动结束处理。
                self._status.consecutive_failures = 0
                break
        self._status.state = "stopped"
        self._status.last_finished_at_ms = utc_now_ms()


class JobManager:
    """受管 job 注册表与生命周期管理器。"""

    def __init__(self) -> None:
        """创建空 job 管理器。"""
        self._jobs: dict[str, ManagedJob] = {}

    def register(self, job: ManagedJob) -> None:
        """注册一个受管 job；重名时抛出 ``ValueError``。"""
        if job.name in self._jobs:
            raise ValueError(f"后台任务重复注册: {job.name}")
        self._jobs[job.name] = job

    def register_runner(
        self,
        name: str,
        runner: JobRunner,
        *,
        backoff_initial_seconds: float = 1.0,
        backoff_max_seconds: float = 60.0,
        stable_after_seconds: float = 60.0,
        stop_timeout_seconds: float = 5.0,
    ) -> ManagedJob:
        """按名称与运行协程注册受管 job，返回创建的任务实例。"""
        job = ManagedJob(
            name,
            runner,
            backoff_initial_seconds=backoff_initial_seconds,
            backoff_max_seconds=backoff_max_seconds,
            stable_after_seconds=stable_after_seconds,
            stop_timeout_seconds=stop_timeout_seconds,
        )
        self.register(job)
        return job

    def names(self) -> tuple[str, ...]:
        """返回已注册 job 名称列表。"""
        return tuple(self._jobs.keys())

    def start_all(self) -> None:
        """启动全部已注册 job；单个启动失败不影响其余 job。"""
        for job in self._jobs.values():
            try:
                job.start()
            except Exception as exc:
                logger.warning(
                    "backend.job_start_failed",
                    job=job.name,
                    error=str(exc) or type(exc).__name__,
                )

    async def stop_all(self) -> None:
        """逆序优雅停止全部 job；单个停止超时或失败不影响其余 job。"""
        for job in reversed(list(self._jobs.values())):
            # 外层再加一道有界等待，防止未来自定义 job 的 stop 实现挂死停机流程。
            timeout = job.stop_timeout_seconds * 2 + 0.1
            try:
                await asyncio.wait_for(job.stop(), timeout=timeout)
            except TimeoutError:
                logger.error("backend.job_stop_abandoned", job=job.name)
            except Exception as exc:
                logger.warning(
                    "backend.job_stop_failed",
                    job=job.name,
                    error=str(exc) or type(exc).__name__,
                )

    async def start(self, name: str) -> None:
        """启动指定 job。"""
        job = self._jobs.get(name)
        if job is None:
            raise KeyError(f"未知后台任务: {name}")
        job.start()

    async def stop(self, name: str) -> None:
        """停止指定 job。"""
        job = self._jobs.get(name)
        if job is None:
            raise KeyError(f"未知后台任务: {name}")
        await job.stop()

    async def restart(self, name: str) -> None:
        """重启指定 job。"""
        job = self._jobs.get(name)
        if job is None:
            raise KeyError(f"未知后台任务: {name}")
        await job.restart()

    def snapshot(self) -> list[dict[str, Any]]:
        """返回全部 job 的状态快照列表。"""
        return [job.snapshot() for job in self._jobs.values()]

    def status(self, name: str) -> dict[str, Any] | None:
        """返回指定 job 的状态快照；未知名称返回 ``None``。"""
        job = self._jobs.get(name)
        return job.snapshot() if job is not None else None


__all__ = ["JobManager", "JobRunner", "JobStatus", "ManagedJob"]
