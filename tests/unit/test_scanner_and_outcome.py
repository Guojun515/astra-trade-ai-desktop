"""阶段 B 调度器、OutcomeTracker 悲观仲裁与影子模式隔离（0 Token）单元测试。"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.modules.agent.auto.common.context import AgentContext
from astra_trade.backend.modules.agent.auto.common.decision import AgentAction, AgentDecision
from astra_trade.backend.modules.agent.auto.job import (
    BarCloseScheduler,
    ScanSymbolResult,
    SetupScanner,
    due_symbols_at,
    evaluate_signal_outcome,
    next_bar_close_ms,
)
from astra_trade.backend.modules.agent.auto.service import AgentService
from astra_trade.backend.modules.agent.auto.workflow.result import WorkflowResult
from astra_trade.backend.modules.agent.repository.agent_repository import AgentRepository
from astra_trade.backend.modules.agent.repository.signal_repository import SignalRepository
from astra_trade.backend.modules.market.engine.features.bundle import BarFrame
from astra_trade.backend.modules.market.engine.features.profile import DEFAULT_SCAN_PROFILE
from astra_trade.backend.modules.market.engine.features.regime import MarketRegime


def test_outcome_pessimistic_tie_breaker_and_t1_t2_flow() -> None:
    """同根 K 线同时触及止损与 T1 时一律按止损优先；先达 T1 则锁半仓并推保本。"""
    t0 = 1_700_000_000_000
    sig = {
        "signal_id": "sig-1",
        "direction": "long",
        "suggested_entry": "100",
        "stop_price": "98",
        "target1": "106",
        "target2": "110",
        "created_at_ms": t0,
        "valid_until_ms": t0 + 3 * 3_600_000,
    }

    # 1) 悲观同根仲裁：入场当根既打穿 98 又摸到 107 -> 必须判止损 -1.0R。
    whipsaw_bars = BarFrame.from_klines(
        [
            {
                "open_time_ms": t0,
                "open": "100.5",
                "high": "107.0",
                "low": "97.5",
                "close": "106.5",
                "volume": "1000",
                "closed": True,
            }
        ],
        timeframe="1h",
    )
    out_stop = evaluate_signal_outcome(sig, whipsaw_bars, horizon="24h")
    assert out_stop["entry_touched"] is True
    assert out_stop["hit_stop_first"] is True
    assert out_stop["hit_t1_first"] is False
    assert float(out_stop["simulated_r"]) == -1.0

    # 2) 先回踩成交，再达 T1 平半仓，再达 T2 全平 -> 正净 R。
    win_bars = BarFrame.from_klines(
        [
            {
                "open_time_ms": t0,
                "open": "100.5",
                "high": "101.0",
                "low": "99.8",
                "close": "100.8",
                "volume": "1000",
                "closed": True,
            },
            {
                "open_time_ms": t0 + 3_600_000,
                "open": "100.8",
                "high": "106.5",
                "low": "100.5",
                "close": "106.0",
                "volume": "1000",
                "closed": True,
            },
            {
                "open_time_ms": t0 + 2 * 3_600_000,
                "open": "106.0",
                "high": "110.5",
                "low": "105.0",
                "close": "110.2",
                "volume": "1000",
                "closed": True,
            },
        ],
        timeframe="1h",
    )
    out_win = evaluate_signal_outcome(sig, win_bars, horizon="24h")
    assert out_win["entry_touched"] is True
    assert out_win["hit_t1_first"] is True
    assert out_win["hit_stop_first"] is False
    assert float(out_win["simulated_r"]) > 3.5


def test_scheduler_mixed_intraday_and_swing_due_symbols() -> None:
    """支持不同币种配置不同扫盘周期（如 BTC 波段 1h + DOGE 日内 15m）。"""
    step_15m = 900_000
    step_1h = 3_600_000
    assert next_bar_close_ms(step_1h + 5_000, step_1h, 20_000) == step_1h + 20_000
    assert next_bar_close_ms(step_1h + 25_000, step_1h, 20_000) == 2 * step_1h + 20_000

    profiles = {"BTC-USDT": (step_1h, 20_000), "DOGE-USDT": (step_15m, 20_000)}
    last_scanned = {"BTC-USDT": step_1h, "DOGE-USDT": step_1h}
    # 来到 1h + 15m + 25s：仅 DOGE 到达 15m 收盘点，BTC 未到下一小时。
    due = due_symbols_at(step_1h + step_15m + 25_000, profiles, last_scanned)
    assert due == ["DOGE-USDT"]


async def test_shadow_mode_skips_llm_when_flat_and_blocks_open_when_positioned(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """影子模式下：空仓时常规巡检 0 Token 跳过；有持仓时仅允许管理动作，严禁新开仓。"""
    agent_repo = AgentRepository(session_factory)
    signal_repo = SignalRepository(session_factory)
    # 0.2.3 起默认 mode="off"，此处显式切至 live 验证空仓跳过与有持仓仅监控。
    await signal_repo.update_setup_config({"mode": "live"})

    class _FakeBackend:
        def __init__(self, positions: list[dict[str, Any]]) -> None:
            self._positions = positions

        async def get_market_data(self, symbol: str) -> dict[str, Any]:
            return {"symbol": symbol, "last_price": "50000"}

        async def get_position(self, symbol: str | None = None) -> list[dict[str, Any]]:
            return self._positions

        async def get_account_info(self) -> dict[str, Any]:
            return {"available": "1000", "equity": "1000", "currency": "USDT"}

        async def get_strategies(self) -> list[dict[str, Any]]:
            return []

        async def get_risk_config(self) -> dict[str, Any]:
            return {}

    captured_contexts: list[AgentContext] = []

    class _SpyWorkflow:
        async def run(self, context: AgentContext) -> WorkflowResult:
            captured_contexts.append(context)
            return WorkflowResult(
                decision=AgentDecision(action=AgentAction.HOLD, reason="监控观望"),
                model="test-model",
            )

    # 1) 空仓时：常规 scheduled 巡检必须跳过，0 次 LLM 调用。
    flat_backend = _FakeBackend(positions=[])
    scanner = SetupScanner(flat_backend, signal_repo)
    service_flat = AgentService(
        agent_repo,
        flat_backend,  # type: ignore[arg-type]
        _SpyWorkflow(),  # type: ignore[arg-type]
        signal_repository=signal_repo,
        scanner=scanner,
    )
    res_flat = await service_flat.run_cycle(["BTC-USDT"], trigger={"reason": "scheduled"})
    assert res_flat.status == "skipped"
    assert len(captured_contexts) == 0

    # 2) 有持仓时：仅监控该币种，且 allowed_actions 严禁包含 open_direct / create_grid。
    pos_backend = _FakeBackend(positions=[{"symbol": "BTC-USDT", "volume": "1", "notional": "100"}])
    service_pos = AgentService(
        agent_repo,
        pos_backend,  # type: ignore[arg-type]
        _SpyWorkflow(),  # type: ignore[arg-type]
        signal_repository=signal_repo,
        scanner=scanner,
    )
    await service_pos.run_cycle(["BTC-USDT", "ETH-USDT"], trigger={"reason": "scheduled"})
    assert len(captured_contexts) == 1
    assert captured_contexts[0].symbols == ["BTC-USDT"]
    assert AgentAction.OPEN_DIRECT.value not in captured_contexts[0].allowed_actions
    assert AgentAction.CREATE_GRID.value not in captured_contexts[0].allowed_actions


async def test_manual_scan_bypasses_bar_close_wait(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """手动触发扫描应立即扫描全部目标币种，不受 K 线收盘边界限制。"""
    signal_repo = SignalRepository(session_factory)
    await signal_repo.update_setup_config({"mode": "live", "scan_profile": "swing"})

    scanned: list[str] = []

    class _FakeScanner:
        async def scan_symbol(
            self,
            symbol: str,
            *,
            now_ms: int | None = None,
            exchange_id: int = 0,
            account_id: int = 0,
        ) -> ScanSymbolResult:
            scanned.append(symbol)
            return ScanSymbolResult(
                symbol=symbol,
                profile=DEFAULT_SCAN_PROFILE,
                regime=MarketRegime.TREND_UP,
                mode="shadow",
                persisted_signal_ids=["sig-1"],
            )

    async def _scope() -> dict[str, Any]:
        return {"exchange_id": 0, "account_id": 0}

    scheduler = BarCloseScheduler(
        scanner=_FakeScanner(),  # type: ignore[arg-type]
        signal_repository=signal_repo,
        symbols_provider=lambda: ["BTC-USDT", "ETH-USDT"],
        scope_provider=_scope,
    )
    results = await scheduler.run_manual_scan(now_ms=1_700_000_123_456)
    assert scanned == ["BTC-USDT", "ETH-USDT"]
    assert len(results) == 2
    assert results[0].persisted_signal_ids == ["sig-1"]


def test_next_bar_close_ms_does_not_skip_on_early_wakeup() -> None:
    """定时唤醒若比 boundary+delay 早几毫秒，不得跳过本轮直接跳到下一周期。"""
    step = 900_000  # 15m
    delay = 20_000  # 20s
    boundary = 1_700_000_100_000 // step * step
    # 距离本轮触发时刻仅差 5ms：必须仍返回本轮触发点，不能跳去 boundary + step + delay。
    early_ts = boundary + delay - 5
    assert next_bar_close_ms(early_ts, step, delay) == boundary + delay
    # 过了触发点后，才返回下一周期的触发点。
    after_ts = boundary + delay + 10
    assert next_bar_close_ms(after_ts, step, delay) == boundary + step + delay


async def test_expire_stale_candidates_and_pending_reload(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """已过有效期的 candidate 自动标记 expired；仍在有效期内的保留供重启补复核。"""
    repo = SignalRepository(session_factory)
    t_now = 1_700_000_000_000
    await repo.create_signal(
        {
            "signal_id": "sig_expired_cand",
            "dedup_key": "BTC-USDT:trend_pullback:long:1",
            "symbol": "BTC-USDT",
            "setup_type": "trend_pullback",
            "direction": "long",
            "regime": "TREND_UP",
            "score": 80,
            "entry_low": "99",
            "entry_high": "101",
            "suggested_entry": "100",
            "stop_price": "98",
            "target1": "106",
            "rr_t1": "2.8",
            "status": "candidate",
            "created_at_ms": t_now - 7_200_000,
            "valid_until_ms": t_now - 1_000,
        }
    )
    await repo.create_signal(
        {
            "signal_id": "sig_active_cand",
            "dedup_key": "ETH-USDT:trend_pullback:long:2",
            "symbol": "ETH-USDT",
            "setup_type": "trend_pullback",
            "direction": "long",
            "regime": "TREND_UP",
            "score": 82,
            "entry_low": "1990",
            "entry_high": "2010",
            "suggested_entry": "2000",
            "stop_price": "1960",
            "target1": "2100",
            "rr_t1": "2.4",
            "status": "candidate",
            "created_at_ms": t_now - 600_000,
            "valid_until_ms": t_now + 3_000_000,
        }
    )

    expired_count = await repo.expire_stale_candidates(now_ms=t_now)
    assert expired_count == 1
    expired_row = await repo.get_signal("sig_expired_cand")
    assert expired_row is not None
    assert expired_row["status"] == "expired"
    assert expired_row["reject_code"] == "SIGNAL_EXPIRED"

    pending = await repo.list_pending_candidates(now_ms=t_now)
    assert [item["signal_id"] for item in pending] == ["sig_active_cand"]


async def test_agent_service_marks_candidate_expired_when_review_fails(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """setup_candidate 复核阶段若 LLM/工作流异常，应将候选信号收口为 expired。"""
    agent_repo = AgentRepository(session_factory)
    signal_repo = SignalRepository(session_factory)
    await signal_repo.update_setup_config({"mode": "live", "scan_profile": "intraday"})
    await signal_repo.create_signal(
        {
            "signal_id": "sig_fail_cand",
            "dedup_key": "DOGE-USDT:trend_pullback:short:1",
            "symbol": "DOGE-USDT",
            "setup_type": "trend_pullback",
            "direction": "short",
            "regime": "TREND_DOWN",
            "score": 90,
            "entry_low": "0.10",
            "entry_high": "0.11",
            "suggested_entry": "0.105",
            "stop_price": "0.112",
            "target1": "0.090",
            "rr_t1": "2.1",
            "status": "candidate",
            "created_at_ms": 1_700_000_000_000,
            "valid_until_ms": 1_700_003_600_000,
        }
    )

    class _Backend:
        async def get_market_data(self, symbol: str) -> dict[str, Any]:
            return {"symbol": symbol, "last_price": "0.105"}

        async def get_position(self, symbol: str | None = None) -> list[dict[str, Any]]:
            return []

        async def get_account_info(self) -> dict[str, Any]:
            return {"available": "500", "equity": "500", "currency": "USDT"}

        async def get_strategies(self) -> list[dict[str, Any]]:
            return []

        async def get_risk_config(self) -> dict[str, Any]:
            return {"enable_trading": True, "max_position_amount": "500"}

    class _FailingWorkflow:
        async def run(self, context: AgentContext) -> WorkflowResult:
            raise RuntimeError("LLM 401 no_credential")

    service = AgentService(
        agent_repo,
        _Backend(),  # type: ignore[arg-type]
        _FailingWorkflow(),  # type: ignore[arg-type]
        signal_repository=signal_repo,
    )
    res = await service.run_cycle(
        ["DOGE-USDT"],
        trigger={
            "reason": "setup_candidate",
            "symbols": ["DOGE-USDT"],
            "signal_id": "sig_fail_cand",
        },
    )
    assert res.status == "failed"
    updated = await signal_repo.get_signal("sig_fail_cand")
    assert updated is not None
    assert updated["status"] == "expired"
    assert updated["reject_code"] == "AGENT_REVIEW_FAILED"


async def test_reconcile_stopped_strategies_closes_stuck_signals(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """关联策略已停止时，仍处于 pending_entry/filled 的信号应自动对账为 closed。"""
    from astra_trade.backend.modules.trading.models.entity.strategy import StrategyInfo

    repo = SignalRepository(session_factory)
    now = 1_700_000_000_000
    async with session_factory() as session:
        session.add(
            StrategyInfo(
                strategy_id="str_stopped_1",
                name="stopped-strat",
                symbol="DOGE-USDT",
                mode="DIRECT",
                source="AGENT",
                budget=500,
                status="stopped",
                created_at_ms=now,
                updated_at_ms=now,
            )
        )
        await session.commit()

    await repo.create_signal(
        {
            "signal_id": "sig_stuck_pending",
            "dedup_key": "DOGE-USDT:trend_pullback:short:999",
            "symbol": "DOGE-USDT",
            "setup_type": "trend_pullback",
            "direction": "short",
            "regime": "TREND_DOWN",
            "score": 95,
            "entry_low": "0.044",
            "entry_high": "0.0442",
            "suggested_entry": "0.0441",
            "stop_price": "0.0445",
            "target1": "0.0426",
            "rr_t1": "3.4",
            "status": "pending_entry",
            "created_at_ms": now,
            "valid_until_ms": now + 3_600_000,
        }
    )
    await repo.transition_status(
        "sig_stuck_pending",
        new_status="pending_entry",
        strategy_id="str_stopped_1",
    )

    closed_count = await repo.reconcile_stopped_strategies()
    assert closed_count == 1
    row = await repo.get_signal("sig_stuck_pending")
    assert row is not None
    assert row["status"] == "closed"


async def test_setup_scanner_recent_loss_state_groups_partials_and_blocks_g9(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """G9 统计应按策略聚合分批成交、识别同币同向止损时间与全局连亏数，并阻断报复开仓。"""
    from astra_trade.backend.modules.agent.auto.job.setup_scanner import SetupScanner
    from astra_trade.backend.modules.market.engine.setups.gate import (
        GateConfig,
        GateContext,
        evaluate_gate,
    )

    now = 1_798_500_000_000
    sol_stop_ts = now - 58 * 60_000  # 58 分钟前 SOL 空单止损
    btc_stop_ts = now - 90 * 60_000  # 90 分钟前 BTC 空单止损
    eth_win_ts = now - 180 * 60_000  # 更早一笔 ETH 多单盈利（应截断连亏计数）

    class _FakeBackend:
        async def list_fills_summary(
            self, *, since_hours: int = 0, limit: int = 100
        ) -> dict[str, Any]:
            assert since_hours == 0 and limit >= 100
            return {
                "items": [
                    # 开仓成交（realized_pnl == 0）应忽略
                    {
                        "symbol": "SOL-USDT",
                        "side": "sell",
                        "position_side": "short",
                        "realized_pnl": "0",
                        "strategy_id": "str_sol_loss",
                        "created_at_ms": sol_stop_ts - 600_000,
                    },
                    # SOL 分批止损两笔，应聚合为 1 笔亏损而非 2 笔连亏
                    {
                        "symbol": "SOL-USDT",
                        "side": "buy",
                        "position_side": "short",
                        "realized_pnl": "-2.0",
                        "strategy_id": "str_sol_loss",
                        "created_at_ms": sol_stop_ts,
                    },
                    {
                        "symbol": "SOL-USDT",
                        "side": "buy",
                        "position_side": "short",
                        "realized_pnl": "-2.1",
                        "strategy_id": "str_sol_loss",
                        "created_at_ms": sol_stop_ts - 10_000,
                    },
                    # BTC 单笔止损
                    {
                        "symbol": "BTC-USDT",
                        "side": "buy",
                        "position_side": "short",
                        "realized_pnl": "-4.6",
                        "strategy_id": "str_btc_loss",
                        "created_at_ms": btc_stop_ts,
                    },
                    # 更早 ETH 盈利，截断连亏计数
                    {
                        "symbol": "ETH-USDT",
                        "side": "sell",
                        "position_side": "long",
                        "realized_pnl": "5.2",
                        "strategy_id": "str_eth_win",
                        "created_at_ms": eth_win_ts,
                    },
                ]
            }

    scanner = SetupScanner(_FakeBackend(), SignalRepository(session_factory))
    state = await scanner._recent_loss_state(now_ms=now)

    assert state.consecutive_losses == 2
    assert state.last_loss_ms == sol_stop_ts
    assert state.last_same_side_stop_ms[("SOL-USDT", "short")] == sol_stop_ts
    assert state.last_same_side_stop_ms[("BTC-USDT", "short")] == btc_stop_ts
    assert ("SOL-USDT", "long") not in state.last_same_side_stop_ms

    # 验证真实 GateContext 在 58 分钟后拦下 SOL 同向做空，但不拦 SOL 做多。
    from decimal import Decimal

    from astra_trade.backend.modules.market.engine.features.regime import MarketRegime
    from astra_trade.backend.modules.market.engine.features.vector import FeatureVector
    from astra_trade.backend.modules.market.engine.setups.base import SetupCandidate

    short_cand = SetupCandidate(
        signal_id="sig_g9_short",
        dedup_key="SOL-USDT:trend_pullback:short:1",
        symbol="SOL-USDT",
        setup_type="trend_pullback",
        direction="short",
        regime=MarketRegime.TREND_DOWN,
        entry_low=Decimal("59.0"),
        entry_high=Decimal("59.2"),
        suggested_entry=Decimal("59.1"),
        stop_price=Decimal("59.8"),
        target1=Decimal("57.5"),
        target2=Decimal("56.0"),
        rr_t1=Decimal("2.2"),
        score=70,
        anchor_open_time_ms=now,
        valid_until_ms=now + 3_600_000,
    )
    g9_cfg = GateConfig(enabled_gates=frozenset({"G9_ANTI_REVENGE"}))
    res_short = evaluate_gate(
        short_cand,
        FeatureVector(symbol="SOL-USDT", as_of_ms=now),
        config=g9_cfg,
        ctx=GateContext(
            now_ms=now,
            last_same_side_stop_ms=state.last_same_side_stop_ms.get(("SOL-USDT", "short")),
            consecutive_losses=state.consecutive_losses,
            last_loss_ms=state.last_loss_ms,
        ),
    )
    assert res_short.passed is False
    assert res_short.reject_code == "G9_ANTI_REVENGE"

    long_cand = SetupCandidate(
        signal_id="sig_g9_long",
        dedup_key="SOL-USDT:trend_pullback:long:1",
        symbol="SOL-USDT",
        setup_type="trend_pullback",
        direction="long",
        regime=MarketRegime.TREND_UP,
        entry_low=Decimal("59.0"),
        entry_high=Decimal("59.2"),
        suggested_entry=Decimal("59.1"),
        stop_price=Decimal("58.4"),
        target1=Decimal("60.7"),
        target2=Decimal("62.0"),
        rr_t1=Decimal("2.2"),
        score=70,
        anchor_open_time_ms=now,
        valid_until_ms=now + 3_600_000,
    )
    res_long = evaluate_gate(
        long_cand,
        FeatureVector(symbol="SOL-USDT", as_of_ms=now),
        config=g9_cfg,
        ctx=GateContext(
            now_ms=now,
            last_same_side_stop_ms=state.last_same_side_stop_ms.get(("SOL-USDT", "long")),
            consecutive_losses=state.consecutive_losses,
            last_loss_ms=state.last_loss_ms,
        ),
    )
    assert res_long.passed is True
