"""Supervisor 管理的子进程规格定义。

每个子进程都通过 ``python -m <module>`` 启动，
便于在开发环境与打包环境保持一致。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ProcessSpec:
    """子进程启动规格。

    Attributes:
        name: 进程逻辑名称，用于日志与状态展示。
        module: 以模块方式启动的目标，例如 ``astra_trade.agent.runtime.main``。
        args: 附加命令行参数。
    """

    name: str
    module: str
    args: tuple[str, ...] = ()


# 默认由 Supervisor 托管的进程列表；桌面 UI 不在此列。
DEFAULT_PROCESSES: tuple[ProcessSpec, ...] = (
    ProcessSpec(name="agent", module="astra_trade.agent.runtime.main"),
    ProcessSpec(name="worker", module="astra_trade.trading.worker.main"),
)
