"""声明式本地服务目录。

统一维护所有后台进程与网关服务的逻辑名称、启动模块与端口映射，
避免端口与 URL 硬编码散落在 Supervisor、Agent 与客户端中。
"""

from __future__ import annotations

from dataclasses import dataclass

from astra_trade.libs.common.config.settings import Settings


@dataclass(frozen=True, slots=True)
class ServiceSpec:
    """单个本地后台服务的声明式元数据。

    Attributes:
        name: 服务逻辑名称，如 ``supervisor``、``agent``、``worker``、``intel``。
        module: 启动模块路径。
        port_field: ``Settings`` 中对应的端口字段名。
        default_port: 默认监听端口（仅绑定本机 ``127.0.0.1``）。
        optional: 是否为按需启用的可选服务。
        health_path: 健康检查路由路径。
    """

    name: str
    module: str
    port_field: str
    default_port: int
    optional: bool = False
    health_path: str = "/health"


BUILTIN_SERVICES: tuple[ServiceSpec, ...] = (
    ServiceSpec(
        name="supervisor",
        module="astra_trade.apps.supervisor.main",
        port_field="api_port",
        default_port=8765,
        optional=False,
        health_path="/api/health",
    ),
    ServiceSpec(
        name="agent",
        module="astra_trade.apps.agent.main",
        port_field="agent_health_port",
        default_port=8766,
        optional=False,
    ),
    ServiceSpec(
        name="worker",
        module="astra_trade.apps.worker.main",
        port_field="worker_health_port",
        default_port=8767,
        optional=False,
    ),
    ServiceSpec(
        name="intel",
        module="astra_trade.apps.intel.main",
        port_field="intel_health_port",
        default_port=8768,
        optional=True,
    ),
)


class ServiceCatalog:
    """基于运行时配置的本地服务目录解析器。"""

    def __init__(
        self,
        settings: Settings,
        specs: tuple[ServiceSpec, ...] = BUILTIN_SERVICES,
    ) -> None:
        """初始化服务目录。

        Args:
            settings: 应用配置实例。
            specs: 注册的服务规格列表，默认使用 ``BUILTIN_SERVICES``。
        """
        self._settings = settings
        self._specs: dict[str, ServiceSpec] = {spec.name: spec for spec in specs}

    def get(self, name: str) -> ServiceSpec:
        """按逻辑名称获取服务规格。

        Args:
            name: 服务逻辑名称。

        Returns:
            对应的 ``ServiceSpec``。

        Raises:
            KeyError: 服务未注册。
        """
        return self._specs[name]

    def port_for(self, name: str, *, default: int | None = None) -> int:
        """解析指定服务当前的监听端口。

        Args:
            name: 服务逻辑名称。
            default: 服务未注册时的回退端口；为 None 时抛出 ``KeyError``。

        Returns:
            解析出的端口号。
        """
        spec = self._specs.get(name)
        if spec is None:
            if default is not None:
                return default
            raise KeyError(f"Unknown service: {name}")
        raw = getattr(self._settings, spec.port_field, spec.default_port)
        return int(raw) if int(raw) > 0 else spec.default_port

    def url_for(self, name: str, path: str = "") -> str:
        """构造指定服务的本地 HTTP 基础地址或完整路径。

        Args:
            name: 服务逻辑名称。
            path: 可选的子路径（自动处理前导斜杠）。

        Returns:
            以 ``http://127.0.0.1:<port>`` 开头的地址。
        """
        port = self.port_for(name)
        suffix = f"/{path.lstrip('/')}" if path else ""
        return f"http://127.0.0.1:{port}{suffix}"

    def ws_url_for(self, name: str, path: str = "") -> str:
        """构造指定服务的本地 WebSocket 地址。

        Args:
            name: 服务逻辑名称。
            path: 可选的 WebSocket 路由路径。

        Returns:
            以 ``ws://127.0.0.1:<port>`` 开头的地址。
        """
        port = self.port_for(name)
        suffix = f"/{path.lstrip('/')}" if path else ""
        return f"ws://127.0.0.1:{port}{suffix}"


__all__ = ["BUILTIN_SERVICES", "ServiceCatalog", "ServiceSpec"]
