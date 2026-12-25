"""Capability 注册表与 AnalysisRequest 统一分析队列测试。"""

from __future__ import annotations

import asyncio
from pathlib import Path

from astra_trade.backend.modules.agent.auto.service.capabilities.base import (
    AiTaskSpec,
    Capability,
    ContextProvider,
)
from astra_trade.backend.modules.agent.auto.service.capabilities.registry import CapabilityRegistry
from astra_trade.backend.modules.agent.common.request_queue import (
    AnalysisRequest,
    AnalysisRequestQueue,
)
from astra_trade.backend.modules.agent.prompts.registry import PromptRegistry
from astra_trade.backend.modules.agent.prompts.section import PromptKind, PromptSection
from astra_trade.common.config.settings import Settings
from astra_trade.common.domain.ai_tasks import get_ai_task_codes


async def test_capability_registry_collects_sections_with_timeout_degradation(
    tmp_path: Path,
) -> None:
    """已启用能力能注入上下文、提示词与 AI 任务，超时项优雅降级。"""
    settings = Settings(
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        intel_enabled=True,
    )

    async def ok_fetch(symbols: list[str]) -> object:
        return {"symbols": symbols, "score": "0.5"}

    async def slow_fetch(_: list[str]) -> object:
        await asyncio.sleep(0.5)
        return {"never": True}

    cap_ok = Capability(
        name="demo_ok",
        service="intel",
        context_providers=(ContextProvider("sentiment", ok_fetch, timeout_seconds=1.0),),
        prompt_sections=(
            PromptSection(
                key="cap.demo",
                target="agent.decision",
                kind=PromptKind.CAPABILITY,
                order=10,
                template="demo guide",
            ),
        ),
        ai_tasks=(AiTaskSpec("demo_cap_task", "示例能力任务"),),
        enabled_when=lambda cfg: cfg.intel_enabled,
    )
    cap_slow = Capability(
        name="demo_slow",
        service="intel",
        context_providers=(
            ContextProvider("slow_sec", slow_fetch, timeout_seconds=0.05, optional=True),
        ),
    )
    cap_disabled = Capability(
        name="demo_off",
        service="intel",
        ai_tasks=(AiTaskSpec("should_not_exist", "禁用任务"),),
        enabled_when=lambda _: False,
    )

    registry = CapabilityRegistry()
    registry.register(cap_ok)
    registry.register(cap_slow)
    registry.register(cap_disabled)

    registry.register_ai_tasks(settings)
    try:
        assert "demo_cap_task" in get_ai_task_codes()
        assert "should_not_exist" not in get_ai_task_codes()

        prompts = PromptRegistry(load_builtins=False)
        registry.register_prompts(prompts, settings)
        assert [s.key for s in prompts.all_sections()] == ["cap.demo"]

        sections = await registry.collect_sections(["BTC-USDT"], settings)
        assert sections["sentiment"] == {"symbols": ["BTC-USDT"], "score": "0.5"}
        slow_val = sections["slow_sec"]
        assert isinstance(slow_val, dict)
        assert slow_val["available"] is False
    finally:
        from astra_trade.common.domain import ai_tasks as mod

        mod._TASK_REGISTRY.pop("demo_cap_task", None)


def test_analysis_request_queue_cooldown_merge_and_daily_limit() -> None:
    """分析队列正确执行同币种冷却、运行期合并与每日全局配额。"""
    queue = AnalysisRequestQueue(symbol_cooldown_seconds=600.0, daily_external_limit=3)
    base_ts = 1_700_000_000_000

    first = queue.submit(
        AnalysisRequest(reason="sentiment_event", symbols=("BTC-USDT",), priority=5),
        now_ms=base_ts,
    )
    assert first.accepted is True
    assert first.merged is False

    # 同币种在冷却期内被拒绝。
    cooled = queue.submit(
        AnalysisRequest(reason="sentiment_event", symbols=("BTC-USDT",), priority=5),
        now_ms=base_ts + 60_000,
    )
    assert cooled.accepted is False
    assert "冷却" in cooled.reject_reason

    # 不同币种高优先级请求被受理并与待执行请求合并。
    second = queue.submit(
        AnalysisRequest(reason="urgent_event", symbols=("ETH-USDT",), priority=1),
        now_ms=base_ts + 60_000,
    )
    assert second.accepted is True
    assert second.merged is True

    popped = queue.pop_pending()
    assert popped is not None
    assert popped.reason == "urgent_event"
    assert popped.symbols == ("BTC-USDT", "ETH-USDT")
    assert popped.priority == 1

    # 第三次通过（SOL-USDT），第四次触发每日上限 3。
    third = queue.submit(
        AnalysisRequest(reason="sentiment_event", symbols=("SOL-USDT",), priority=5),
        now_ms=base_ts + 120_000,
    )
    assert third.accepted is True

    fourth = queue.submit(
        AnalysisRequest(reason="sentiment_event", symbols=("XRP-USDT",), priority=5),
        now_ms=base_ts + 180_000,
    )
    assert fourth.accepted is False
    assert "每日外部触发上限" in fourth.reject_reason


def test_analysis_request_queue_preserves_per_symbol_signal_id() -> None:
    """合并多个 setup_candidate 请求时，应按币种保留各自 signal_id，禁止后入队覆盖前者。"""
    queue = AnalysisRequestQueue(symbol_cooldown_seconds=600.0, daily_external_limit=10)
    queue.submit(
        AnalysisRequest(
            reason="setup_candidate",
            symbols=("ETH-USDT",),
            priority=1,
            payload={"signal_id": "sig_eth", "score": 65},
        ),
        enforce_limits=False,
    )
    res = queue.submit(
        AnalysisRequest(
            reason="setup_candidate",
            symbols=("SOL-USDT",),
            priority=1,
            payload={"signal_id": "sig_sol", "score": 75},
        ),
        enforce_limits=False,
    )
    assert res.accepted is True
    assert res.merged is True
    popped = queue.pop_pending()
    assert popped is not None
    assert popped.symbols == ("ETH-USDT", "SOL-USDT")
    cand_map = popped.payload["candidates_by_symbol"]
    assert cand_map["ETH-USDT"]["signal_id"] == "sig_eth"
    assert cand_map["ETH-USDT"]["score"] == 65
    assert cand_map["SOL-USDT"]["signal_id"] == "sig_sol"
    assert cand_map["SOL-USDT"]["score"] == 75
