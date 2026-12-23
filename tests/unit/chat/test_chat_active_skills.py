"""会话级 Skill 指定持久化与渐进正文注入单元测试。"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from astra_trade.backend.modules.agent.chat.service import ChatRuntime, SkillService
from astra_trade.backend.modules.agent.repository import ChatRepository
from astra_trade.common.config.settings import Settings, get_settings


def _upgrade_db(target: str = "head") -> None:
    cfg = Config(str(Path(__file__).resolve().parents[3] / "alembic.ini"))
    cfg.attributes["configure_logger"] = False
    command.upgrade(cfg, target)


@pytest.mark.asyncio
async def test_active_skills_persist_and_inject_only_enabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """仅已启用且当前会话显式选中的 Skill 正文会被注入 system prompt。"""
    monkeypatch.setenv("ASTRA_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    settings = Settings(data_dir=tmp_path)

    await asyncio.to_thread(_upgrade_db, "head")
    db_path = settings.database_path
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    factory = async_sessionmaker(engine, expire_on_commit=False)

    try:
        # 准备两个本地 Skill：sk_on 启用，sk_off 保持默认停用
        on_dir = tmp_path / "src_on"
        on_dir.mkdir()
        (on_dir / "SKILL.md").write_text(
            "---\nname: btc-swing\ndescription: BTC 波段策略\nmax_risk_level: L1\n---\n"
            "优先检查 4H 结构与 1H ATR。\n",
            encoding="utf-8",
        )
        off_dir = tmp_path / "src_off"
        off_dir.mkdir()
        (off_dir / "SKILL.md").write_text(
            "---\nname: off-skill\ndescription: 停用技能\nmax_risk_level: L1\n---\n"
            "这段停用内容不应被注入。\n",
            encoding="utf-8",
        )

        skill_svc = SkillService(session_factory=factory, skills_dir=tmp_path / "skills")
        on_meta = await skill_svc.import_local(on_dir)
        off_meta = await skill_svc.import_local(off_dir)
        await skill_svc.set_enabled(str(on_meta["skill_id"]), True)

        repo = ChatRepository(factory)
        sess = await repo.create_session(title="Skill 测试")
        updated = await repo.update_session(
            sess.session_id,
            active_skills=[
                str(on_meta["skill_id"]),
                str(off_meta["skill_id"]),
                str(on_meta["skill_id"]),
            ],
        )
        assert updated is not None
        assert updated.active_skills == (str(on_meta["skill_id"]), str(off_meta["skill_id"]))

        runtime = ChatRuntime(settings, session_factory=factory)
        injected = await runtime._compose_active_skills_prompt(updated.active_skills)
        assert '<active_skill name="btc-swing">' in injected
        assert "优先检查 4H 结构与 1H ATR" in injected
        assert "off-skill" not in injected
        assert "这段停用内容不应被注入" not in injected
    finally:
        await engine.dispose()
        get_settings.cache_clear()
