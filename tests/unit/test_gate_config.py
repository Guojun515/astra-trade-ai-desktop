"""阶段 2 独立入场闸门（gate_config）与 13 项重要程度排序单测。"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from astra_trade.backend.app import create_app
from astra_trade.backend.infra.db import Base
from astra_trade.backend.modules.agent.models.entity import GateConfigRow  # noqa: F401
from astra_trade.backend.modules.agent.repository import GateRepository
from astra_trade.backend.modules.market.engine.features import FeatureVector, MarketRegime
from astra_trade.backend.modules.market.engine.setups import (
    ALL_GATE_CODES,
    GATE_RULE_SPECS,
    GATE_SHARED_GLOBAL_KEYS,
    GateConfig,
    GateContext,
    SetupCandidate,
    evaluate_gate,
    validate_gate_params,
)
from astra_trade.common.contracts.system import BackendStatusDTO, RuntimeStatusDTO

TOKEN = "gate-test-token"
HEADERS = {"X-Astra-Token": TOKEN}


class _FakeManager:
    def set_listener(self, listener: Any) -> None:
        self.listener = listener

    async def start_all(self) -> None:
        return None

    async def stop_all(self) -> None:
        return None

    def status(self) -> BackendStatusDTO:
        return BackendStatusDTO(
            pid=1,
            version="0.2.3",
            state="healthy",
            started_at_ms=1000,
            runtimes=(RuntimeStatusDTO(name="agent", state="running", started_at_ms=1000),),
        )

    def job_statuses(self) -> list[dict[str, Any]]:
        return []


def _sample_candidate(score: int = 10) -> SetupCandidate:
    return SetupCandidate(
        signal_id="sig_test_1",
        dedup_key="BTC-USDT:15m:long:1",
        symbol="BTC-USDT",
        setup_type="trend_pullback",
        direction="long",
        regime=MarketRegime.TREND_UP,
        entry_low=Decimal("50000"),
        entry_high=Decimal("50100"),
        suggested_entry=Decimal("50000"),
        stop_price=Decimal("49500"),
        target1=Decimal("51500"),
        target2=Decimal("52500"),
        rr_t1=Decimal("3.0"),
        anchor_open_time_ms=1000,
        created_at_ms=1000,
        valid_until_ms=10_000,
        score=score,
    )


def test_gate_rule_specs_invariants() -> None:
    """验证 13 项闸门顺序完整、私有参数键全局唯一且不与公共参数键重名。"""
    assert len(GATE_RULE_SPECS) == 13
    assert {spec.code for spec in GATE_RULE_SPECS} == ALL_GATE_CODES
    assert [spec.priority_order for spec in GATE_RULE_SPECS] == list(range(1, 14))

    seen_keys: dict[str, str] = {}
    for spec in GATE_RULE_SPECS:
        for param in spec.params:
            assert param.key not in GATE_SHARED_GLOBAL_KEYS, (
                f"{spec.code} 私有参数 {param.key} 与全局公共参数重名"
            )
            assert param.key not in seen_keys, (
                f"私有参数 {param.key} 在 {seen_keys[param.key]} 与 {spec.code} 中重复"
            )
            seen_keys[param.key] = spec.code


def test_validate_gate_params_rejects_shared_globals_and_bad_bounds() -> None:
    """公共全局参数、未知键、越界值与 G5 交叉错误必须被硬拒绝；risk_per_trade_pct 已归属 G12 私有参数。"""
    with pytest.raises(ValueError, match="只读"):
        validate_gate_params("G3_NET_RR", {"fee_rate": 0.0002})
    # risk_per_trade_pct 现为 G12_MIN_LOT_RISK 合法私有参数
    ok_g12 = validate_gate_params("G12_MIN_LOT_RISK", {"risk_per_trade_pct": 0.02})
    assert ok_g12["risk_per_trade_pct"] == "0.02"
    with pytest.raises(ValueError, match="不支持"):
        validate_gate_params("G0_SCORE", {"foo": 1})
    with pytest.raises(ValueError, match="超出允许范围"):
        validate_gate_params("G0_SCORE", {"min_score": 150})
    with pytest.raises(ValueError, match="min_stop_atr"):
        validate_gate_params("G5_STOP_WIDTH", {"min_stop_atr": 2.0, "max_stop_atr": 1.0})


def test_gate_evaluation_order_and_g9_split_cooldown() -> None:
    """验证 P0 资金红线优先于 G0_SCORE 短路，且 G9 两类冷却相互独立。"""
    cand = _sample_candidate(score=10)  # G0 也会失败，但 G9 必须先拒绝
    features = FeatureVector(symbol="BTC-USDT", as_of_ms=1000, values={"1h.talib.atr14": 300.0})
    cfg = GateConfig(
        min_score=60,
        same_side_stop_cooldown_hours=6,
        loss_streak_cooldown_hours=24,
        max_consecutive_losses=3,
        min_lot_risk_cap_multiple=Decimal("1.5"),
        enabled_gates=ALL_GATE_CODES,
    )
    now_ms = 100 * 3_600_000
    # 止损过去了 8 小时（>6h，放行）；连亏过去了 8 小时（<24h，必须拦截）
    ctx = GateContext(
        now_ms=now_ms,
        last_same_side_stop_ms=now_ms - 8 * 3_600_000,
        consecutive_losses=3,
        last_loss_ms=now_ms - 8 * 3_600_000,
    )
    res = evaluate_gate(cand, features, config=cfg, ctx=ctx)
    assert res.passed is False
    assert res.reject_code == "G9_ANTI_REVENGE"
    assert res.checks[0].code == "G12_MIN_LOT_RISK"
    assert res.checks[1].code == "G9_ANTI_REVENGE"
    assert res.checks[-1].code == "G0_SCORE"


def test_from_gate_rows_reads_g12_private_params() -> None:
    """验证 GateConfig.from_gate_rows 从 G12 私有参数读取 risk_per_trade_pct 与 min_lot_risk_cap_multiple。"""
    cfg = GateConfig.from_gate_rows(
        [
            {
                "gate_code": "G12_MIN_LOT_RISK",
                "priority_order": 1,
                "enabled": True,
                "params": {"min_lot_risk_cap_multiple": "2.2", "risk_per_trade_pct": "0.02"},
            },
            {
                "gate_code": "G9_ANTI_REVENGE",
                "priority_order": 2,
                "enabled": True,
                "params": {"loss_streak_cooldown_hours": 12},
            },
        ],
        fee_rate=Decimal("0.0004"),
    )
    assert cfg.min_lot_risk_cap_multiple == Decimal("2.2")
    assert cfg.risk_per_trade_pct == Decimal("0.02")
    assert cfg.loss_streak_cooldown_hours == 12


@pytest.mark.asyncio
async def test_gate_repository_and_api_endpoints() -> None:
    """验证 gate_config 仓储与 /api/agent/gates API（含公共参数只读硬拦截）。"""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    gate_repo = GateRepository(session_factory)

    class _FakeSignalRepo:
        _session_factory = session_factory

        async def get_setup_config(
            self, *, exchange_id: int = 0, account_id: int = 0
        ) -> dict[str, Any]:
            _ = exchange_id, account_id
            return {"fee_rate": 0.0004, "gate_overrides": {"risk_per_trade_pct": 0.015}}

    class _FakeAgentRuntime:
        def __init__(self) -> None:
            self.gate_repository = gate_repo
            self.signal_repository = _FakeSignalRepo()
            self.reset_called = 0

        async def _resolve_account_scope(self) -> dict[str, int]:
            return {"exchange_id": 1, "account_id": 2}

        def reset_scanner_cache(self) -> None:
            self.reset_called += 1

    agent_rt = _FakeAgentRuntime()
    app = create_app(
        _FakeManager(),  # type: ignore[arg-type]
        TOKEN,
        start_runtime=False,
        agent_runtime=agent_rt,
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        listed = await client.get("/api/agent/gates", headers=HEADERS)
        assert listed.status_code == 200
        data = listed.json()
        assert data["exchange_id"] == 1
        assert data["account_id"] == 2
        assert len(data["items"]) == 13
        assert data["items"][0]["gate_code"] == "G12_MIN_LOT_RISK"
        assert data["items"][-1]["gate_code"] == "G0_SCORE"
        assert data["items"][0]["shared_globals"][0]["readonly"] is True

        # 硬拒绝夹带公共参数 fee_rate / risk_per_trade_pct
        bad_fee = await client.put(
            "/api/agent/gates/G3_NET_RR",
            headers=HEADERS,
            json={"params": {"fee_rate": 0.0002}},
        )
        assert bad_fee.status_code == 400
        assert bad_fee.json()["code"] == "BAD_REQUEST"

        # risk_per_trade_pct 已迁为 G12_MIN_LOT_RISK 私有参数，可正常通过 /api/agent/gates 更新
        ok_rp = await client.put(
            "/api/agent/gates/G12_MIN_LOT_RISK",
            headers=HEADERS,
            json={"params": {"risk_per_trade_pct": 0.02}},
        )
        assert ok_rp.status_code == 200
        # 夹带 fee_rate 到 G12 仍须硬拒绝
        bad_g12_fee = await client.put(
            "/api/agent/gates/G12_MIN_LOT_RISK",
            headers=HEADERS,
            json={"params": {"fee_rate": 0.0001}},
        )
        assert bad_g12_fee.status_code == 400

        # 正常修改 G9 私有冷却参数
        upd = await client.put(
            "/api/agent/gates/G9_ANTI_REVENGE",
            headers=HEADERS,
            json={"enabled": True, "params": {"loss_streak_cooldown_hours": 36}},
        )
        assert upd.status_code == 200
        p_map = {p["key"]: p["value"] for p in upd.json()["params"]}
        assert p_map["loss_streak_cooldown_hours"] == 36
        assert p_map["same_side_stop_cooldown_hours"] == 6
        assert agent_rt.reset_called >= 1

        # 恢复默认
        rst = await client.post("/api/agent/gates/G9_ANTI_REVENGE/reset", headers=HEADERS)
        assert rst.status_code == 200
        rst_map = {p["key"]: p["value"] for p in rst.json()["params"]}
        assert rst_map["loss_streak_cooldown_hours"] == 24

        # 未知规则码返回 404
        missing = await client.put(
            "/api/agent/gates/G99_UNKNOWN",
            headers=HEADERS,
            json={"enabled": False},
        )
        assert missing.status_code == 404

    await engine.dispose()
