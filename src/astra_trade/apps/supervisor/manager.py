"""子进程生命周期管理器。

职责：
1. 按 ``ProcessSpec`` 启动 Agent Runtime / Trading Worker；
2. 监控进程退出并执行指数退避重启；
3. 轮询子进程健康检查，区分“进程活着”和“服务就绪”；
4. 提供启动、停止、重启、状态快照与日志读取能力。
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import sys
from collections import deque
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx
import structlog

from astra_trade import __version__
from astra_trade.apps.supervisor.health import HealthState
from astra_trade.apps.supervisor.processes import DEFAULT_PROCESSES, ProcessSpec
from astra_trade.apps.supervisor.restart import (
    RestartPolicy,
    compute_restart_delay,
    should_give_up,
)
from astra_trade.apps.supervisor.state import ManagedProcess, build_process_command
from astra_trade.libs.common.config import Settings
from astra_trade.libs.common.contracts import ProcessStatusDTO, SupervisorStatusDTO
from astra_trade.libs.common.ipc.health import check_health
from astra_trade.libs.common.services import ServiceCatalog
from astra_trade.libs.common.time import utc_now_ms

logger = structlog.get_logger(__name__)

# 状态变化监听器：Supervisor API 用它把事件推送到 WebSocket。
StateListener = Callable[[dict[str, Any]], Awaitable[None]]


def _tail_lines(path: Path, lines: int) -> str:
    """读取文件最后 N 行；文件不存在时返回空串。"""
    if not path.exists():
        return ""
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        # deque(maxlen) 只保留最后 N 行，避免读取整个大文件。
        return "".join(deque(handle, maxlen=max(lines, 1)))


class ProcessManager:
    """管理所有受管子进程。"""

    def __init__(
        self,
        settings: Settings,
        token: str,
        specs: tuple[ProcessSpec, ...] = DEFAULT_PROCESSES,
        policy: RestartPolicy | None = None,
        listener: StateListener | None = None,
    ) -> None:
        """初始化进程管理器。

        Args:
            settings: 应用配置。
            token: 子进程与 API 共用的内部访问令牌。
            specs: 受管子进程规格，默认包含 Agent 与 Worker。
            policy: 重启策略；未提供时使用默认策略。
            listener: 状态变化监听器。
        """
        self._settings = settings
        self._token = token
        self._policy = policy or RestartPolicy()
        self._listener = listener
        self._specs = specs
        self._lifecycle_lock = asyncio.Lock()
        self._accept_restarts = True
        self._client: httpx.AsyncClient | None = None

        # 子进程健康检查端口优先取显式规格，否则从声明式服务目录解析。
        catalog = ServiceCatalog(settings)
        self._processes: dict[str, ManagedProcess] = {}
        for spec in specs:
            health_port = spec.port if spec.port > 0 else catalog.port_for(spec.name, default=0)
            initial_state = (
                HealthState.STOPPED.value
                if spec.is_enabled(settings)
                else HealthState.DISABLED.value
            )
            self._processes[spec.name] = ManagedProcess(
                spec=spec,
                role=spec.name,
                health_port=health_port,
                log_path=settings.logs_dir / f"{spec.name}.log",
                state=initial_state,
            )

    # ------------------------------------------------------------------
    # 对外操作
    # ------------------------------------------------------------------

    def set_listener(self, listener: StateListener | None) -> None:
        """设置状态变化监听器。

        Args:
            listener: 异步监听器；None 表示取消监听。
        """
        self._listener = listener

    async def start_all(self) -> None:
        """启动所有已启用的受管进程。"""
        self._accept_restarts = True
        for spec in self._specs:
            if not spec.is_enabled(self._settings):
                logger.info("process.skip_disabled", process=spec.name)
                continue
            try:
                await self.start(spec.name)
            except Exception:
                # 单个进程启动失败不应阻止其他进程启动。
                logger.exception("process.start_all_failed", process=spec.name)

    async def stop_all(self) -> None:
        """停止所有受管进程，并关闭共享 HTTP 客户端。"""
        self._accept_restarts = False
        for spec in self._specs:
            try:
                await self.stop(spec.name)
            except Exception:
                logger.exception("process.stop_all_failed", process=spec.name)

        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def start(self, name: str) -> None:
        """启动指定进程；已在运行时直接返回。

        手动启动会重置连续重启计数，便于用户在崩溃循环后恢复。

        Args:
            name: 进程名称。

        Raises:
            KeyError: 进程名称未注册。
        """
        async with self._lifecycle_lock:
            await self._start_unlocked(name, reset_restarts=True)

    async def stop(self, name: str) -> None:
        """停止指定进程。

        Args:
            name: 进程名称。

        Raises:
            KeyError: 进程名称未注册。
        """
        async with self._lifecycle_lock:
            await self._stop_unlocked(name)

    async def restart(self, name: str) -> None:
        """重启指定进程。

        Args:
            name: 进程名称。

        Raises:
            KeyError: 进程名称未注册。
        """
        async with self._lifecycle_lock:
            await self._stop_unlocked(name)
            await self._start_unlocked(name, reset_restarts=True)

    def snapshot(self) -> SupervisorStatusDTO:
        """获取 Supervisor 整体状态快照。"""
        return SupervisorStatusDTO(
            supervisor_pid=os.getpid(),
            version=__version__,
            processes=tuple(proc.to_dto() for proc in self._processes.values()),
        )

    def get_status(self, name: str) -> ProcessStatusDTO:
        """获取单个进程状态。

        Args:
            name: 进程名称。

        Returns:
            进程状态快照。

        Raises:
            KeyError: 进程名称未注册。
        """
        return self._get(name).to_dto()

    def tail_log(self, name: str, lines: int = 200) -> str:
        """读取进程日志最后 N 行。

        开发环境子进程输出直接进 IDE 控制台，进程日志文件可能为空，
        此时回退到三个进程共用的 ``logs/astra_trade.log``。

        Args:
            name: 进程名称。
            lines: 读取行数，至少为 1。

        Returns:
            日志尾部文本；日志文件不存在时返回空串。

        Raises:
            KeyError: 进程名称未注册。
        """
        proc = self._get(name)
        text = _tail_lines(proc.log_path, lines)
        if text:
            return text
        return _tail_lines(self._settings.logs_dir / "astra_trade.log", lines)

    # ------------------------------------------------------------------
    # 内部实现
    # ------------------------------------------------------------------

    async def _start_unlocked(self, name: str, reset_restarts: bool = False) -> None:
        """启动进程（调用方必须持有生命周期锁）。

        Args:
            name: 进程名称。
            reset_restarts: 是否重置连续重启计数；手动启动/重启时为 True，
                崩溃后的自动重启为 False，以便崩溃循环保护生效。
        """
        proc = self._get(name)
        if proc.is_running:
            return

        if reset_restarts:
            proc.restarts = 0
        proc.stop_requested = False
        proc.state = HealthState.STARTING.value
        proc.started_at_ms = utc_now_ms()
        proc.last_exit_code = None
        proc.last_error = None
        proc.health_failures = 0
        await self._emit(proc)

        proc.log_path.parent.mkdir(parents=True, exist_ok=True)
        command = build_process_command(proc.spec, sys.executable, proc.health_port)
        env = self._build_env(proc)
        logger.info(
            "process.starting",
            process=name,
            command=command,
            health_port=proc.health_port,
        )

        # 开发环境：子进程直接继承当前终端/IDE 输出，日志实时可见；
        # 文件日志由子进程内的轮转 handler 写入 logs/astra_trade.log。
        if self._settings.console_logging_enabled:
            process = await asyncio.create_subprocess_exec(
                *command,
                env=env,
                stdin=asyncio.subprocess.DEVNULL,
            )
        else:
            # 打包/生产：子进程 stdout/stderr 统一追加到独立日志文件。
            log_file = proc.log_path.open("ab", buffering=0)
            try:
                process = await asyncio.create_subprocess_exec(
                    *command,
                    env=env,
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=log_file,
                    stderr=asyncio.subprocess.STDOUT,
                )
            finally:
                log_file.close()

        proc.process = process
        proc.pid = process.pid
        proc.monitor_task = asyncio.create_task(self._monitor(proc))
        proc.health_task = asyncio.create_task(self._health_loop(proc))
        await self._emit(proc)

    async def _stop_unlocked(self, name: str) -> None:
        """停止进程（调用方必须持有生命周期锁）。"""
        proc = self._get(name)
        proc.stop_requested = True

        # 先停健康检查，避免停止过程中继续标记 DEGRADED。
        if proc.health_task is not None:
            proc.health_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await proc.health_task
            proc.health_task = None

        process = proc.process
        if process is not None and process.returncode is None:
            logger.info("process.stopping", process=name, pid=proc.pid)
            process.terminate()
            try:
                await asyncio.wait_for(
                    process.wait(),
                    timeout=self._settings.process_stop_timeout_seconds,
                )
            except TimeoutError:
                # 超时后强制终止，避免残留子进程。
                logger.warning("process.kill", process=name, pid=proc.pid)
                process.kill()
                await process.wait()

        # 监控任务可能仍在退避等待，取消它。
        if proc.monitor_task is not None:
            proc.monitor_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await proc.monitor_task
            proc.monitor_task = None

        proc.process = None
        proc.pid = None
        proc.state = (
            HealthState.STOPPED.value
            if proc.spec.is_enabled(self._settings)
            else HealthState.DISABLED.value
        )
        proc.last_error = None
        await self._emit(proc)

    async def _monitor(self, proc: ManagedProcess) -> None:
        """等待进程退出，并按策略决定是否重启。"""
        process = proc.process
        if process is None:
            return

        exit_code = await process.wait()
        proc.process = None
        proc.pid = None
        proc.last_exit_code = exit_code

        if proc.stop_requested or not self._accept_restarts:
            proc.state = HealthState.STOPPED.value
            await self._emit(proc)
            return

        # 稳定运行足够久后，重置连续重启计数。
        ran_ms = utc_now_ms() - (proc.started_at_ms or utc_now_ms())
        if ran_ms >= int(self._policy.reset_after_seconds * 1000):
            proc.restarts = 0

        # 崩溃循环保护：连续重启达到上限后不再自动拉起。
        if should_give_up(self._policy, proc.restarts):
            proc.state = HealthState.DEGRADED.value
            proc.last_error = f"连续重启达到上限（{self._policy.max_retries} 次），已停止自动重启"
            logger.error(
                "process.restart_give_up",
                process=proc.name,
                exit_code=exit_code,
                restarts=proc.restarts,
            )
            await self._emit(proc)
            return

        delay = compute_restart_delay(self._policy, proc.restarts)
        proc.restarts += 1
        proc.state = HealthState.STARTING.value
        proc.last_error = f"进程退出，退出码 {exit_code}，{delay:.1f} 秒后重启"
        logger.warning(
            "process.exited",
            process=proc.name,
            exit_code=exit_code,
            restarts=proc.restarts,
            delay_seconds=delay,
        )
        await self._emit(proc)

        await asyncio.sleep(delay)
        if not self._accept_restarts or proc.stop_requested:
            return

        try:
            # 自动重启不重置计数，确保持续崩溃最终触发放弃策略。
            async with self._lifecycle_lock:
                await self._start_unlocked(proc.name, reset_restarts=False)
        except Exception as exc:
            proc.state = HealthState.DEGRADED.value
            proc.last_error = f"重启失败: {exc}"
            logger.exception("process.restart_failed", process=proc.name)
            await self._emit(proc)

    async def _health_loop(self, proc: ManagedProcess) -> None:
        """周期性检查子进程健康状态。"""
        if proc.health_port <= 0:
            return

        url = f"http://127.0.0.1:{proc.health_port}/health"
        while self._accept_restarts and not proc.stop_requested:
            process = proc.process
            if process is None or process.returncode is not None:
                return

            healthy = await check_health(self._get_client(), url, self._token)
            if healthy:
                proc.health_failures = 0
                if proc.state != HealthState.HEALTHY.value:
                    proc.state = HealthState.HEALTHY.value
                    proc.last_error = None
                    await self._emit(proc)
            else:
                proc.health_failures += 1
                # 连续失败后标记 DEGRADED，但进程仍在运行时不自动杀掉。
                if proc.state != HealthState.DEGRADED.value and proc.health_failures >= 3:
                    proc.state = HealthState.DEGRADED.value
                    proc.last_error = "健康检查连续失败"
                    await self._emit(proc)

            await asyncio.sleep(self._settings.health_check_interval_seconds)

    def _build_env(self, proc: ManagedProcess) -> dict[str, str]:
        """构造子进程环境变量。

        Args:
            proc: 受管进程。

        Returns:
            继承当前环境并补充 AstraTrade 变量后的字典。
        """
        env = os.environ.copy()
        env.update(
            {
                "ASTRA_INTERNAL_TOKEN": self._token,
                "ASTRA_ROLE": proc.role,
                "ASTRA_HEALTH_PORT": str(proc.health_port),
                "ASTRA_SUPERVISED": "1",
                # 关闭 Python 输出缓冲，日志实时写入文件。
                "PYTHONUNBUFFERED": "1",
            }
        )
        return env

    def _get_client(self) -> httpx.AsyncClient:
        """获取共享异步 HTTP 客户端（用于健康检查）。"""
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=self._settings.health_check_timeout_seconds,
                trust_env=False,
            )
        return self._client

    def _get(self, name: str) -> ManagedProcess:
        """按名称获取进程，不存在时抛出 KeyError。"""
        try:
            return self._processes[name]
        except KeyError as exc:
            raise KeyError(f"未知进程: {name}") from exc

    async def _emit(self, proc: ManagedProcess) -> None:
        """向监听器广播进程状态变化。

        Args:
            proc: 状态发生变化的受管进程。
        """
        if self._listener is None:
            return
        event = {
            "type": "process",
            "process": proc.to_dto().model_dump(),
        }
        try:
            await self._listener(event)
        except Exception:
            # 事件推送失败不能影响进程管理主流程。
            logger.exception("process.emit_failed", process=proc.name)
