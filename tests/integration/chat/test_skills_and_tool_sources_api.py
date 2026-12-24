"""P2 /api/skills* 与 /api/tool-sources* 完整集成测试。"""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from astra_trade.backend.app import create_app
from astra_trade.backend.infra.db import dispose_engine, get_engine
from astra_trade.common.config import get_settings


class _DummyManager:
    def set_listener(self, _: Any) -> None:
        pass

    async def start_all(self) -> None:
        pass

    async def stop_all(self) -> None:
        pass


def test_skills_and_tool_sources_rest_crud(tmp_path: Path, monkeypatch: Any) -> None:
    """验证 Skill 导入/启停/删除 与 外部工具源 CRUD/授权指纹重置/测活接口。"""
    import asyncio

    monkeypatch.setenv("ASTRA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ASTRA_LOGS_DIR", str(tmp_path / "logs"))
    get_settings.cache_clear()
    try:
        cfg = Config(str(Path(__file__).resolve().parents[3] / "alembic.ini"))
        cfg.attributes["configure_logger"] = False
        await_reset = dispose_engine()
        asyncio.run(await_reset)
        command.upgrade(cfg, "head")
        _ = get_engine()

        # 构造待导入 Skill zip
        skill_zip = tmp_path / "demo_skill.zip"
        with zipfile.ZipFile(skill_zip, "w") as zf:
            zf.writestr(
                "SKILL.md",
                "---\nname: demo_review\nversion: 1.0.0\ndescription: 示例\nmax_risk_level: L1\n---\n# 步骤\n只读分析。",
            )

        token = "test-p2-token"
        headers = {"X-Astra-Token": token}
        app = create_app(_DummyManager(), token, start_runtime=False)  # type: ignore[arg-type]
        with TestClient(app) as client:
            # --- /api/skills* ---
            imp = client.post(
                "/api/skills/import",
                headers=headers,
                json={"source_path": str(skill_zip)},
            )
            assert imp.status_code == 200
            skill_id = imp.json()["skill_id"]
            assert imp.json()["enabled"] is False

            listed = client.get("/api/skills", headers=headers)
            assert listed.status_code == 200
            assert len(listed.json()) == 1

            toggled = client.put(
                f"/api/skills/{skill_id}",
                headers=headers,
                json={"enabled": True},
            )
            assert toggled.status_code == 200
            assert toggled.json()["enabled"] is True

            assert client.delete(f"/api/skills/{skill_id}", headers=headers).status_code == 200

            # --- /api/tool-sources* ---
            created = client.post(
                "/api/tool-sources",
                headers=headers,
                json={
                    "name": "Notion MCP",
                    "kind": "mcp",
                    "transport": "stdio",
                    "command": ["npx", "notion-mcp"],
                    "env": {"TOKEN": "super-secret"},
                },
            )
            assert created.status_code == 200
            src_id = created.json()["source_id"]
            assert created.json()["trust"] == "external"
            assert created.json()["enabled_for"] == ["chat"]
            assert "super-secret" not in str(created.json())

            g1 = client.put(
                f"/api/tool-sources/{src_id}/grants",
                headers=headers,
                json={
                    "tool_name": "mcp__notion__search",
                    "policy": "allow",
                    "description_hash": "h1",
                },
            )
            assert g1.status_code == 200
            assert g1.json()["policy"] == "allow"

            g2 = client.put(
                f"/api/tool-sources/{src_id}/grants",
                headers=headers,
                json={
                    "tool_name": "mcp__notion__search",
                    "policy": "allow",
                    "description_hash": "h2",
                },
            )
            assert g2.status_code == 200
            assert g2.json()["policy"] == "ask"

            tested = client.post(f"/api/tool-sources/{src_id}/test", headers=headers)
            assert tested.status_code == 200
            assert tested.json()["source_id"] == src_id

            assert client.delete(f"/api/tool-sources/{src_id}", headers=headers).status_code == 200

        asyncio.run(dispose_engine())
    finally:
        get_settings.cache_clear()
