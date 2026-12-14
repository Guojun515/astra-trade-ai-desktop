"""声明式服务目录与可选进程托管单元测试。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from astra_trade.apps.supervisor.health import HealthState
from astra_trade.apps.supervisor.manager import ProcessManager
from astra_trade.apps.supervisor.processes import ProcessSpec
from astra_trade.libs.common.config.settings import Settings
from astra_trade.libs.common.services import ServiceCatalog


def test_service_catalog_resolves_ports_and_urls(tmp_path: Path) -> None:
    """服务目录能根据 Settings 正确解析 HTTP 与 WS 地址。"""
    settings = Settings(
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        api_port=9001,
        agent_health_port=9002,
        worker_health_port=9003,
        intel_health_port=9004,
    )
    catalog = ServiceCatalog(settings)

    assert catalog.port_for("supervisor") == 9001
    assert catalog.port_for("agent") == 9002
    assert catalog.url_for("worker") == "http://127.0.0.1:9003"
    assert catalog.url_for("intel", "/api/snapshot") == "http://127.0.0.1:9004/api/snapshot"
    assert catalog.ws_url_for("worker", "ws/market") == "ws://127.0.0.1:9003/ws/market"
    assert catalog.port_for("unknown", default=0) == 0

    with pytest.raises(KeyError):
        catalog.port_for("unknown")


async def test_optional_process_stays_disabled_on_start_all(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """未启用的可选进程在初始化和 start_all 时保持 disabled 且不被拉起。"""
    settings = Settings(
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        intel_enabled=False,
    )
    specs = (
        ProcessSpec(name="worker", module="astra_trade.apps.worker.main"),
        ProcessSpec(
            name="intel",
            module="astra_trade.apps.intel.main",
            optional=True,
            enabled_when=lambda cfg: cfg.intel_enabled,
        ),
    )
    manager = ProcessManager(settings, token="tok", specs=specs)

    assert manager.get_status("worker").state == HealthState.STOPPED.value
    assert manager.get_status("intel").state == HealthState.DISABLED.value
    assert manager.get_status("intel").health_port == settings.intel_health_port

    started: list[str] = []

    async def fake_start(name: str) -> Any:
        started.append(name)

    monkeypatch.setattr(manager, "start", fake_start)
    await manager.start_all()

    assert started == ["worker"]
    assert manager.get_status("intel").state == HealthState.DISABLED.value


async def test_optional_process_returns_to_disabled_after_stop(tmp_path: Path) -> None:
    """可选进程被手动停止后，若仍处于禁用状态应恢复为 disabled。"""
    settings = Settings(
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        intel_enabled=False,
    )
    specs = (
        ProcessSpec(
            name="intel",
            module="astra_trade.apps.intel.main",
            optional=True,
            enabled_when=lambda cfg: cfg.intel_enabled,
        ),
    )
    manager = ProcessManager(settings, token="tok", specs=specs)
    proc = manager._get("intel")
    proc.state = HealthState.HEALTHY.value

    await manager.stop("intel")

    assert manager.get_status("intel").state == HealthState.DISABLED.value
