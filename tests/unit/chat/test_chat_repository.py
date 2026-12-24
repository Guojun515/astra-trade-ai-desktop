"""ChatRepository 与 T2/T3 Alembic 双向迁移测试（隔离临时目录）。"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from astra_trade.backend.modules.agent.repository import ChatRepository
from astra_trade.backend.modules.llm.repository import AIModelRepository, AIProviderRepository
from astra_trade.common.config import get_settings


def _upgrade_db(target: str = "head") -> None:
    cfg = Config(str(Path(__file__).resolve().parents[3] / "alembic.ini"))
    cfg.attributes["configure_logger"] = False
    command.upgrade(cfg, target)


def _downgrade_db(target: str) -> None:
    cfg = Config(str(Path(__file__).resolve().parents[3] / "alembic.ini"))
    cfg.attributes["configure_logger"] = False
    command.downgrade(cfg, target)


@pytest.mark.asyncio
async def test_chat_migrations_roundtrip_and_repository_crud(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 T2/T3 双向迁移与 ChatRepository 全部核心 CRUD / FTS5 检索。"""
    monkeypatch.setenv("ASTRA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ASTRA_LOGS_DIR", str(tmp_path / "logs"))
    get_settings.cache_clear()
    try:
        db_path = get_settings().database_path
        await asyncio.to_thread(_upgrade_db, "head")

        engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
        factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            # T2: ai_model 能力字段往返
            prov_repo = AIProviderRepository(factory)
            prov = await prov_repo.save(
                name="Mock",
                provider_type="openai_compatible",
                base_url="https://mock.local",
                api_key="sk-test",
            )
            model_repo = AIModelRepository(factory)
            model = await model_repo.save(
                provider_id=prov.provider_id,
                model_name="deepseek-chat",
                supports_tools=False,
                supports_vision=True,
                supports_stream=True,
                context_window=128000,
            )
            assert model.supports_tools is False
            assert model.supports_vision is True
            assert model.context_window == 128000

            # T3: chat 会话/消息/附件 FTS5/数据集/导出 CRUD
            repo = ChatRepository(factory)
            sess = await repo.create_session(title="BTC 复盘", model_id=model.model_id)
            await repo.append_message(
                session_id=sess.session_id,
                role="user",
                content="帮我分析",
                prompt_tokens=10,
                completion_tokens=5,
            )
            updated = await repo.get_session(sess.session_id)
            assert updated is not None
            assert updated.token_used == 15

            msgs = await repo.list_messages(sess.session_id)
            assert len(msgs) == 1
            assert msgs[0].content == "帮我分析"

            att = await repo.save_attachment(
                session_id=sess.session_id,
                filename="report.md",
                file_ext="md",
                storage_path=str(tmp_path / "report.md"),
                parse_status="ready",
                chunk_count=2,
                char_count=40,
            )
            inserted = await repo.replace_attachment_chunks(
                attachment_id=att.attachment_id,
                session_id=sess.session_id,
                chunks=[
                    ("风险提示", "BTC 跌破 60000 需严格止损"),
                    ("盈亏比", "平均净期望 R 为 1.8"),
                ],
            )
            assert inserted == 2
            hits = await repo.search_attachment_chunks(session_id=sess.session_id, query="60000")
            assert len(hits) == 1
            assert "止损" in hits[0].content

            ds = await repo.save_dataset(
                session_id=sess.session_id,
                name="orders",
                source_tool="get_orders",
                file_path=str(tmp_path / "orders.jsonl"),
                schema=[{"name": "symbol", "type": "str"}],
                row_count=10000,
            )
            assert (await repo.get_dataset(ds.dataset_id)) is not None

            exp = await repo.save_export(
                session_id=sess.session_id,
                fmt="xlsx",
                title="交易明细",
                file_path=str(tmp_path / "orders.xlsx"),
                size_bytes=1234,
                row_count=10000,
            )
            assert (await repo.get_export(exp.export_id)) is not None
            assert await repo.delete_session(sess.session_id) is True
            assert await repo.get_session(sess.session_id) is None
        finally:
            await engine.dispose()

        # Alembic 双向回退验证
        await asyncio.to_thread(_downgrade_db, "d7e4b2c9a861")
        await asyncio.to_thread(_upgrade_db, "head")
    finally:
        get_settings.cache_clear()
