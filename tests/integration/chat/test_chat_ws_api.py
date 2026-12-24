"""对话 REST 与 WS /ws/chat 集成测试（独立于 agent_config.enabled）。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from astra_trade.backend.app import create_app
from astra_trade.backend.modules.agent.chat.service import ChatRuntime
from astra_trade.backend.modules.llm.adapters import ChatStreamEvent
from astra_trade.backend.modules.llm.repository import AIModelRepository, AIProviderRepository
from astra_trade.common.config import get_settings


class _DummyManager:
    def set_listener(self, _: Any) -> None:
        pass

    async def start_all(self) -> None:
        pass

    async def stop_all(self) -> None:
        pass


class _MockChatClient:
    model = "mock-stream"

    async def stream_chat(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        tools: Sequence[Mapping[str, Any]] | None = None,
        temperature: float = 0.2,
        max_tokens: int = 4096,
        supports_tools: bool = True,
        supports_stream: bool = True,
    ) -> AsyncIterator[ChatStreamEvent]:
        yield ChatStreamEvent(type="reasoning", text="正在思考")
        yield ChatStreamEvent(type="delta", text="你好，这是只读助手。")
        yield ChatStreamEvent(type="usage", prompt_tokens=11, completion_tokens=9)
        yield ChatStreamEvent(type="done", finish_reason="stop")


def test_chat_rest_and_ws_flow(tmp_path: Path, monkeypatch: Any) -> None:
    """验证对话 REST CRUD、附件上传解析与 WS 流式推送闭环。"""
    monkeypatch.setenv("ASTRA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ASTRA_LOGS_DIR", str(tmp_path / "logs"))
    get_settings.cache_clear()
    try:
        settings = get_settings()
        from alembic import command
        from alembic.config import Config

        cfg = Config(str(Path(__file__).resolve().parents[3] / "alembic.ini"))
        cfg.attributes["configure_logger"] = False
        command.upgrade(cfg, "head")

        engine = create_async_engine(settings.database_url)
        factory = async_sessionmaker(engine, expire_on_commit=False)

        async def _seed_model() -> str:
            prov = await AIProviderRepository(factory).save(
                name="Mock",
                provider_type="openai_compatible",
                base_url="https://mock.local",
                api_key="sk-mock",
            )
            model = await AIModelRepository(factory).save(
                provider_id=prov.provider_id,
                model_name="mock-stream",
                is_default=True,
            )
            return model.model_id

        model_id = asyncio.run(_seed_model())
        runtime = ChatRuntime(
            settings,
            session_factory=factory,
            chat_client_factory=lambda _p, _m: _MockChatClient(),
        )
        token = "test-chat-token"
        app = create_app(
            _DummyManager(),  # type: ignore[arg-type]
            token,
            start_runtime=False,
            chat_runtime=runtime,
        )
        headers = {"X-Astra-Token": token}
        with TestClient(app) as client:
            created = client.post(
                "/api/chat/sessions",
                headers=headers,
                json={"title": "新对话", "model_id": model_id},
            )
            assert created.status_code == 200
            session_id = created.json()["session_id"]

            # 上传 Markdown 附件
            up = client.post(
                "/api/chat/attachments",
                headers=headers,
                data={"session_id": session_id},
                files={"file": ("memo.md", b"# Test\nBTC stop loss 60000", "text/markdown")},
            )
            assert up.status_code == 200
            assert up.json()["parse_status"] == "ready"

            # 连接 WS 并发送消息接收流式事件
            with client.websocket_connect(f"/ws/chat?session_id={session_id}&token={token}") as ws:
                sent = client.post(
                    f"/api/chat/sessions/{session_id}/messages",
                    headers=headers,
                    json={"content": "介绍一下你自己"},
                )
                assert sent.status_code == 200
                received_types: list[str] = []
                for _ in range(5):
                    ev = ws.receive_json()
                    received_types.append(ev["type"])
                    if ev["type"] == "message_done":
                        assert "只读助手" in ev["message"]["content"]
                        break
                assert "reasoning" in received_types
                assert "delta" in received_types
                assert "message_done" in received_types

            detail = client.get(f"/api/chat/sessions/{session_id}", headers=headers)
            assert detail.status_code == 200
            assert len(detail.json()["messages"]) == 2
            assert len(detail.json()["attachments"]) == 1

            # 对话模型调用必须写入 agent_model_call，供「模型日志与审计」与 Token 统计使用
            from astra_trade.backend.modules.agent.repository import AgentRepository

            calls = asyncio.run(AgentRepository(factory).list_model_calls(limit=10))
            assert len(calls) == 1
            call = calls[0]
            assert call["task"] == "chat"
            assert call["status"] == "ok"
            assert call["model_id"] == model_id
            assert call["model"] == "mock-stream"
            assert call["prompt_tokens"] == 11
            assert call["completion_tokens"] == 9
            assert "只读助手" in call["response"]
            assert call["request"]["messages"]

            assert (
                client.delete(f"/api/chat/sessions/{session_id}", headers=headers).status_code
                == 200
            )
        asyncio.run(engine.dispose())
    finally:
        get_settings.cache_clear()
