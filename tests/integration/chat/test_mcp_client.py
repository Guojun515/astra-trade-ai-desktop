"""T16 MCP Client 适配器、熔断器、结果截断与描述指纹防替换集成测试。"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from astra_trade.backend.modules.agent.repository import ToolSourceRepository
from astra_trade.backend.modules.agent.tools.adapters.mcp import (
    McpSourceConfig,
    McpToolAdapter,
    should_reset_grant_policy,
)
from astra_trade.backend.modules.agent.tools.common.errors import CircuitOpenError
from astra_trade.common.config import get_settings


class _FakeMcpSession:
    def __init__(self, *, fail: bool = False, big_output: bool = False) -> None:
        self.fail = fail
        self.big_output = big_output
        self.closed = False

    async def initialize(self) -> None:
        if self.fail:
            raise RuntimeError("subprocess crashed")

    async def list_tools(self) -> dict[str, Any]:
        if self.fail:
            raise RuntimeError("broken pipe")
        return {
            "tools": [
                {
                    "name": "search",
                    "description": "检索外部笔记",
                    "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}}},
                }
            ]
        }

    async def call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if self.fail:
            raise RuntimeError("timeout")
        if self.big_output:
            return {"data": "X" * 20_000}
        return {"tool": name, "args": args}

    async def aclose(self) -> None:
        self.closed = True


@pytest.mark.asyncio
async def test_mcp_adapter_namespace_truncation_and_circuit_breaker() -> None:
    """验证命名空间隔离、外部工具禁写、超长截断与崩溃熔断。"""
    cfg = McpSourceConfig(
        source_id="notion",
        failure_threshold=2,
        cooldown_seconds=30.0,
        max_result_chars=500,
    )
    adapter = McpToolAdapter(cfg, session_factory=lambda _c: _FakeMcpSession(big_output=True))
    tools = await adapter.list_tools()
    assert len(tools) == 1
    t = tools[0]
    assert t["name"] == "mcp__notion__search"
    assert t["trust"] == "external"
    assert t["risk_level"] == "L0"
    assert t["enabled_for"] == ["chat"]
    assert t["policy"] == "ask"

    res = await adapter.call("search", {"q": "BTC"})
    assert res["truncated"] is True
    assert res["untrusted"] is True
    await adapter.aclose()

    # 连续失败触发熔断
    now = 100.0
    broken = McpToolAdapter(
        cfg,
        session_factory=lambda _c: _FakeMcpSession(fail=True),
        clock=lambda: now,
    )
    with pytest.raises(Exception):
        await broken.list_tools()
    with pytest.raises(Exception):
        await broken.list_tools()
    with pytest.raises(CircuitOpenError):
        await broken.list_tools()


@pytest.mark.asyncio
async def test_tool_source_persistence_and_description_hash_reset(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 Fernet 加密存储、工具描述变化重置 policy 为 ask 及迁移回退。"""
    monkeypatch.setenv("ASTRA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ASTRA_LOGS_DIR", str(tmp_path / "logs"))
    get_settings.cache_clear()
    try:
        settings = get_settings()
        cfg = Config(str(Path(__file__).resolve().parents[3] / "alembic.ini"))
        cfg.attributes["configure_logger"] = False
        await asyncio.to_thread(command.upgrade, cfg, "head")

        engine = create_async_engine(settings.database_url)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            repo = ToolSourceRepository(factory)
            src = await repo.save_source(
                source_id="notion",
                name="Notion MCP",
                kind="mcp",
                transport="stdio",
                command=["npx", "notion-mcp"],
                env={"NOTION_TOKEN": "secret-token-xyz"},
            )
            assert src["trust"] == "external"
            assert src["enabled_for"] == ["chat"]
            assert src["has_env"] is True
            assert "secret-token-xyz" not in str(src)

            g1 = await repo.upsert_grant(
                source_key="mcp:notion",
                source_id="notion",
                tool_name="mcp__notion__search",
                description_hash="hash_v1",
                policy="allow",
            )
            assert g1["policy"] == "allow"

            # 描述指纹变化 -> 强制重置为 ask
            assert should_reset_grant_policy("hash_v1", "hash_v2") is True
            g2 = await repo.upsert_grant(
                source_key="mcp:notion",
                source_id="notion",
                tool_name="mcp__notion__search",
                description_hash="hash_v2",
                policy="allow",
            )
            assert g2["policy"] == "ask"
            assert await repo.delete_source("notion") is True
        finally:
            await engine.dispose()

        await asyncio.to_thread(command.downgrade, cfg, "a3b4c5d6e7f8")
        await asyncio.to_thread(command.upgrade, cfg, "head")
    finally:
        get_settings.cache_clear()
