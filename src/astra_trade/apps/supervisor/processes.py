"""Supervisor 管理的子进程规格定义。

每个子进程都通过 ``python -m <module>`` 启动，
便于在开发环境与打包环境保持一致。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from astra_trade.libs.common.config.settings import Settings


@dataclass(frozen=True, slots=True)
class ProcessSpec:
    """子进程启动规格。

    Attributes:
        name: 进程逻辑名称，用于日志与状态展示。
        module: 以模块方式启动的目标，例如 ``astra_trade.apps.agent.main``。
        args: 附加命令行参数。
        port: 显式指定健康检查端口；为 0 时从 ``ServiceCatalog`` 解析。
        optional: 是否为可选进程（未启用时状态为 ``disabled``，不自动拉起）。
        enabled_when: 可选进程的启用判定函数；为 None 时默认启用。
    """

    name: str
    module: str
    args: tuple[str, ...] = ()
    port: int = 0
    optional: bool = False
    enabled_when: Callable[[Settings], bool] | None = None

    def is_enabled(self, settings: Settings) -> bool:
        """判断当前配置下该进程是否应当参与自动启动。"""
        if not self.optional or self.enabled_when is None:
            return True
        return bool(self.enabled_when(settings))


# 默认由 Supervisor 托管的进程列表；桌面 UI 不在此列。
DEFAULT_PROCESSES: tuple[ProcessSpec, ...] = (
    ProcessSpec(name="agent", module="astra_trade.apps.agent.main"),
    ProcessSpec(name="worker", module="astra_trade.apps.worker.main"),
    ProcessSpec(
        name="intel",
        module="astra_trade.apps.intel.main",
        optional=True,
        enabled_when=lambda cfg: cfg.intel_enabled,
    ),
)
