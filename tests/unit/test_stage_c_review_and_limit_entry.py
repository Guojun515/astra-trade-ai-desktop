"""阶段 C 单元测试：LLM 复核协议、以损定仓、二次闸门、限价挂单看守、反手与 Intel 治理。"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from astra_trade.backend.infra.db.model_registry import Base
from astra_trade.backend.modules.agent.auto.common.context import AgentContext
from astra_trade.backend.modules.agent.auto.common.decision import AgentAction, AgentDecision
from astra_trade.backend.modules.agent.auto.job import ScanSymbolResult
from astra_trade.backend.modules.agent.auto.service import AgentService
from astra_trade.backend.modules.agent.auto.workflow.result import WorkflowResult
from astra_trade.backend.modules.agent.common.limits import compute_risk_position_size
from astra_trade.backend.modules.agent.prompts.composer import PromptComposer
from astra_trade.backend.modules.agent.repository.agent_repository import AgentRepository
from astra_trade.backend.modules.agent.repository.signal_repository import SignalRepository
from astra_trade.backend.modules.intel.repository.intel_repository import IntelRepository
from astra_trade.backend.modules.intel.service.detector import AnomalyDetector
from astra_trade.backend.modules.market.engine.features.profile import resolve_scan_profile
from astra_trade.backend.modules.market.engine.features.regime import MarketRegime
from astra_trade.backend.modules.trading.engine.direct.engine import DirectStrategyEngine
from astra_trade.backend.modules.trading.repository.risk_repository import RiskRepository
from astra_trade.backend.modules.trading.repository.strategy_repository import StrategyRepository
from astra_trade.backend.modules.trading.service.risk_service import RiskManager
from astra_trade.common.domain.agent import AgentTradeMode
from astra_trade.common.domain.risk import RiskConfig, TakeProfitMode
from astra_trade.common.domain.strategy import (
    DirectConfig,
    StrategyDefinition,
    StrategyMode,
    StrategySource,
    StrategyStatus,
)
from astra_trade.common.domain.trading import (
    OrderRequest,
    OrderSnapshot,
    OrderStatus,
    TimeInForce,
)
from astra_trade.common.utils.time import utc_now_ms


def test_risk_based_position_sizing_and_g12_min_lot_cap() -> None:
    """验证以损定仓、size_factor 降仓与 G12 最小张数风险上限拦截。"""
    # 净值 10000，单笔风险 1% = 100 USDT，止损距 2，面值 1 -> ~47 张。
    res = compute_risk_position_size(
        equity=Decimal("10000"),
        available=Decimal("10000"),
        entry_price=Decimal("100"),
        stop_price=Decimal("98"),
        contract_size=Decimal("1"),
        min_volume=Decimal("1"),
        leverage=3,
        max_position_amount=Decimal("20000"),
        remaining_total_notional=Decimal("20000"),
        risk_per_trade_pct=Decimal("0.01"),
        size_factor=Decimal("1.0"),
    )
    assert res.approved is True
    assert res.volume >= Decimal("40")

    half = compute_risk_position_size(
        equity=Decimal("10000"),
        available=Decimal("10000"),
        entry_price=Decimal("100"),
        stop_price=Decimal("98"),
        contract_size=Decimal("1"),
        min_volume=Decimal("1"),
        leverage=3,
        max_position_amount=Decimal("20000"),
        remaining_total_notional=Decimal("20000"),
        risk_per_trade_pct=Decimal("0.01"),
        size_factor=Decimal("0.5"),
    )
    assert half.approved is True
    assert half.volume < res.volume

    # 极小资金（100 USDT，1% 风险 = 1 USDT，1.5x 上限 = 1.5 USDT），但 1 张止损就亏 > 2 USDT -> G12 拒单。
    rejected = compute_risk_position_size(
        equity=Decimal("100"),
        available=Decimal("100"),
        entry_price=Decimal("100"),
        stop_price=Decimal("98"),
        contract_size=Decimal("1"),
        min_volume=Decimal("1"),
        leverage=3,
        max_position_amount=Decimal("1000"),
        remaining_total_notional=Decimal("1000"),
        risk_per_trade_pct=Decimal("0.01"),
    )
    assert rejected.approved is False
    assert rejected.reject_code == "G12_MIN_LOT_RISK"


def test_setup_review_prompt_and_decision_contract() -> None:
    """setup_candidate 轮次自动加载 scenario.setup_review；带 signal_id 的 open_direct 允许省略 amount/leverage。"""
    composer = PromptComposer()
    review = composer.compose(
        "agent.decision",
        reason="setup_candidate",
        variables={"tool_specs": "[]"},
    )
    assert "候选信号投决复核" in review.content
    assert "scenario.setup_review" in {v["key"] for v in review.versions}

    dec = AgentDecision.model_validate(
        {
            "action": "open_direct",
            "symbol": "BTC-USDT",
            "direction": "long",
            "signal_id": "sig_123",
            "size_factor": 0.75,
            "reason": "结构与舆情一致，放行 75% 仓位",
            "confidence": 0.8,
        }
    )
    assert dec.signal_id == "sig_123"
    assert dec.size_factor == 0.75
    assert dec.amount is None


async def test_executor_second_gate_drift_veto_and_pending_entry(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证复核否决标 vetoed、现价漂移触发 G10 拒绝、通过则下限价单并标 pending_entry。"""
    agent_repo = AgentRepository(session_factory)
    signal_repo = SignalRepository(session_factory)
    await signal_repo.update_setup_config({"mode": "live"})
    now = utc_now_ms()

    async def _seed(sig_id: str) -> None:
        await signal_repo.create_signal(
            {
                "signal_id": sig_id,
                "dedup_key": f"BTC-USDT:trend_pullback:long:{sig_id}",
                "symbol": "BTC-USDT",
                "setup_type": "trend_pullback",
                "direction": "long",
                "regime": "TREND_UP",
                "score": 78,
                "entry_low": "99.5",
                "entry_high": "100.5",
                "suggested_entry": "100",
                "stop_price": "98",
                "target1": "106",
                "target2": "110",
                "rr_t1": "2.8",
                "status": "candidate",
                "features": {"4h": {"atr14": 2.0}},
                "created_at_ms": now,
                "valid_until_ms": now + 3 * 3_600_000,
            }
        )

    class _MockBackend:
        def __init__(self, live_price: str) -> None:
            self.live_price = live_price
            self.created_params: list[dict[str, Any]] = []

        async def get_market_data(self, symbol: str) -> dict[str, Any]:
            return {"symbol": symbol, "last_price": self.live_price}

        async def get_position(self, symbol: str | None = None) -> list[dict[str, Any]]:
            return []

        async def get_account_info(self) -> dict[str, Any]:
            return {"available": "10000", "equity": "10000", "currency": "USDT"}

        async def get_strategies(self) -> list[dict[str, Any]]:
            return []

        async def get_risk_config(self) -> dict[str, Any]:
            return {
                "max_position_amount": "5000",
                "max_total_position_amount": "10000",
                "risk_per_trade_pct": "0.01",
            }

        async def calculate_grid(self, symbol: str, **kwargs: Any) -> dict[str, Any]:
            return {"contract_size": "1", "min_volume": "1"}

        async def check_strategy_risk(self, params: dict[str, Any]) -> dict[str, Any]:
            return {"approved": True}

        async def create_strategy(self, params: dict[str, Any]) -> dict[str, Any]:
            self.created_params.append(dict(params))
            return {"strategy_id": "str_limit_1", "status": "pending_entry"}

    class _FixedWorkflow:
        def __init__(self, decision: AgentDecision) -> None:
            self._decision = decision

        async def run(self, context: AgentContext) -> WorkflowResult:
            return WorkflowResult(decision=self._decision, model="test")

    # 1) LLM 否决 -> market_signal 标记为 vetoed。
    await _seed("sig_veto")
    svc_veto = AgentService(
        agent_repo,
        _MockBackend("100.1"),  # type: ignore[arg-type]
        _FixedWorkflow(AgentDecision(action=AgentAction.HOLD, reason="宏观利空否决")),  # type: ignore[arg-type]
        signal_repository=signal_repo,
    )
    await svc_veto.run_cycle(
        ["BTC-USDT"],
        trigger={"reason": "setup_candidate", "symbols": ["BTC-USDT"], "signal_id": "sig_veto"},
    )
    s_veto = await signal_repo.get_signal("sig_veto")
    assert s_veto is not None and s_veto["status"] == "vetoed"

    # 2) 二次闸门 G10_PRICE_DRIFT：现价已拉飞至 103 -> 拒绝下单。
    await _seed("sig_drift")
    b_drift = _MockBackend("103.0")
    svc_drift = AgentService(
        agent_repo,
        b_drift,  # type: ignore[arg-type]
        _FixedWorkflow(
            AgentDecision(
                action=AgentAction.OPEN_DIRECT,
                symbol="BTC-USDT",
                direction="long",
                signal_id="sig_drift",
                size_factor=0.8,
            )
        ),  # type: ignore[arg-type]
        signal_repository=signal_repo,
    )
    res_drift = await svc_drift.run_cycle(
        ["BTC-USDT"],
        trigger={"reason": "setup_candidate", "symbols": ["BTC-USDT"], "signal_id": "sig_drift"},
    )
    assert res_drift.executed is False
    assert res_drift.stage == "gate_rejected"
    assert len(b_drift.created_params) == 0

    # 3) 正常通过 -> 下限价单，返回 pending_entry 视为成功，信号同步 pending_entry。
    await _seed("sig_ok")
    b_ok = _MockBackend("100.2")
    svc_ok = AgentService(
        agent_repo,
        b_ok,  # type: ignore[arg-type]
        _FixedWorkflow(
            AgentDecision(
                action=AgentAction.OPEN_DIRECT,
                symbol="BTC-USDT",
                direction="long",
                signal_id="sig_ok",
                size_factor=0.5,
            )
        ),  # type: ignore[arg-type]
        signal_repository=signal_repo,
    )
    res_ok = await svc_ok.run_cycle(
        ["BTC-USDT"],
        trigger={"reason": "setup_candidate", "symbols": ["BTC-USDT"], "signal_id": "sig_ok"},
    )
    assert res_ok.executed is True
    assert len(b_ok.created_params) == 1
    assert b_ok.created_params[0]["entry_type"] == "limit"
    assert b_ok.created_params[0]["stop_loss_price"] == "98"
    s_ok = await signal_repo.get_signal("sig_ok")
    assert s_ok is not None and s_ok["status"] == "pending_entry"


async def test_executor_sizing_uses_worker_symbol_leverage(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """以损定仓应与 Worker 实际合约杠杆一致，避免名义仓位被成倍放大。"""
    agent_repo = AgentRepository(session_factory)
    signal_repo = SignalRepository(session_factory)
    await signal_repo.update_setup_config({"mode": "live"})
    now = utc_now_ms()
    await signal_repo.create_signal(
        {
            "signal_id": "sig_lev",
            "dedup_key": "BTC-USDT:trend_pullback:long:sig_lev",
            "symbol": "BTC-USDT",
            "setup_type": "trend_pullback",
            "direction": "long",
            "regime": "TREND_UP",
            "score": 78,
            "entry_low": "99.5",
            "entry_high": "100.5",
            "suggested_entry": "100",
            "stop_price": "98",
            "target1": "106",
            "target2": "110",
            "rr_t1": "2.8",
            "status": "candidate",
            "features": {"4h": {"atr14": 2.0}},
            "created_at_ms": now,
            "valid_until_ms": now + 3 * 3_600_000,
        }
    )

    class _LeverageBackend:
        def __init__(self) -> None:
            self.created_params: list[dict[str, Any]] = []

        async def get_market_data(self, symbol: str) -> dict[str, Any]:
            return {"symbol": symbol, "last_price": "100.2"}

        async def get_position(self, symbol: str | None = None) -> list[dict[str, Any]]:
            return []

        async def get_account_info(self) -> dict[str, Any]:
            return {"available": "1000", "equity": "1000", "currency": "USDT"}

        async def get_strategies(self) -> list[dict[str, Any]]:
            return []

        async def get_risk_config(self) -> dict[str, Any]:
            return {
                "max_position_amount": "1000",
                "max_total_position_amount": "5000",
                "risk_per_trade_pct": "0.01",
                "max_leverage": 10,
                "symbol_leverages": {"BTC-USDT": 10},
            }

        async def calculate_grid(self, symbol: str, **kwargs: Any) -> dict[str, Any]:
            return {"contract_size": "1", "min_volume": "1"}

        async def check_strategy_risk(self, params: dict[str, Any]) -> dict[str, Any]:
            return {"approved": True}

        async def create_strategy(self, params: dict[str, Any]) -> dict[str, Any]:
            self.created_params.append(dict(params))
            return {"strategy_id": "str_lev", "status": "running"}

    class _FixedWorkflow:
        async def run(self, context: AgentContext) -> WorkflowResult:
            return WorkflowResult(
                decision=AgentDecision(
                    action=AgentAction.OPEN_DIRECT,
                    symbol="BTC-USDT",
                    direction="long",
                    signal_id="sig_lev",
                    size_factor=0.5,
                ),
                model="test",
            )

    backend = _LeverageBackend()
    service = AgentService(
        agent_repo,
        backend,  # type: ignore[arg-type]
        _FixedWorkflow(),  # type: ignore[arg-type]
        signal_repository=signal_repo,
    )
    result = await service.run_cycle(
        ["BTC-USDT"],
        trigger={"reason": "setup_candidate", "symbols": ["BTC-USDT"], "signal_id": "sig_lev"},
    )

    assert result.executed is True
    created = backend.created_params[0]
    assert created["leverage"] == 10
    # 以损定仓口径：权益 1000 × risk_per_trade_pct 1% × size_factor 0.5 = 5 USDT 风险预算，
    # 按止损距 2 + 双边费率 0.12 = 2.12/张，向下取整为 2 张 -> 名义 200 USDT / 10x = 20.0000 保证金。
    assert Decimal(str(created["amount"])) == Decimal("20.0000")


async def test_executor_migrates_pending_direct_strategy_on_new_signal(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """同币种存在未成交限价挂单策略时，新候选通过复核后走迁移重挂而非重复创建。"""
    agent_repo = AgentRepository(session_factory)
    signal_repo = SignalRepository(session_factory)
    await signal_repo.update_setup_config({"mode": "live"})
    now = utc_now_ms()
    await signal_repo.create_signal(
        {
            "signal_id": "sig_new",
            "dedup_key": "BTC-USDT:trend_pullback:long:sig_new",
            "symbol": "BTC-USDT",
            "setup_type": "trend_pullback",
            "direction": "long",
            "regime": "TREND_UP",
            "score": 78,
            "entry_low": "99.5",
            "entry_high": "100.5",
            "suggested_entry": "100",
            "stop_price": "98",
            "target1": "106",
            "target2": "110",
            "rr_t1": "2.8",
            "status": "candidate",
            "features": {"4h": {"atr14": 2.0}},
            "created_at_ms": now,
            "valid_until_ms": now + 3 * 3_600_000,
        }
    )

    class _MigrateBackend:
        def __init__(self) -> None:
            self.migrated: list[dict[str, Any]] = []

        async def get_market_data(self, symbol: str) -> dict[str, Any]:
            return {"symbol": symbol, "last_price": "100.2"}

        async def get_position(self, symbol: str | None = None) -> list[dict[str, Any]]:
            return []

        async def get_account_info(self) -> dict[str, Any]:
            return {"available": "1000", "equity": "1000", "currency": "USDT"}

        async def get_strategies(self) -> list[dict[str, Any]]:
            return [
                {
                    "strategy_id": "str_old",
                    "symbol": "BTC-USDT",
                    "mode": "DIRECT",
                    "status": "pending_entry",
                    "notional": "300",
                }
            ]

        async def get_risk_config(self) -> dict[str, Any]:
            return {
                "max_position_amount": "1000",
                "max_total_position_amount": "400",
                "risk_per_trade_pct": "0.01",
                "max_leverage": 10,
                "symbol_leverages": {"BTC-USDT": 10},
            }

        async def calculate_grid(self, symbol: str, **kwargs: Any) -> dict[str, Any]:
            return {"contract_size": "1", "min_volume": "1"}

        async def check_strategy_risk(self, params: dict[str, Any]) -> dict[str, Any]:
            return {"approved": True}

        async def migrate_strategy(self, params: dict[str, Any]) -> dict[str, Any]:
            self.migrated.append(dict(params))
            return {"strategy_id": "str_old", "status": "pending_entry"}

        async def create_strategy(self, params: dict[str, Any]) -> dict[str, Any]:
            raise AssertionError("应走迁移重挂而不是重复创建策略")

    class _FixedWorkflow:
        async def run(self, context: AgentContext) -> WorkflowResult:
            return WorkflowResult(
                decision=AgentDecision(
                    action=AgentAction.OPEN_DIRECT,
                    symbol="BTC-USDT",
                    direction="long",
                    signal_id="sig_new",
                    size_factor=0.5,
                ),
                model="test",
            )

    backend = _MigrateBackend()
    service = AgentService(
        agent_repo,
        backend,  # type: ignore[arg-type]
        _FixedWorkflow(),  # type: ignore[arg-type]
        signal_repository=signal_repo,
    )
    result = await service.run_cycle(
        ["BTC-USDT"],
        trigger={"reason": "setup_candidate", "symbols": ["BTC-USDT"], "signal_id": "sig_new"},
    )

    assert result.executed is True
    assert len(backend.migrated) == 1
    migrated = backend.migrated[0]
    assert migrated["strategy_id"] == "str_old"
    assert migrated["signal_id"] == "sig_new"
    assert migrated["entry_price"] == "100"
    assert migrated["leverage"] == 10
    # 旧挂单占用 300 名义在迁移时被排除，剩余总额度 400 可容纳 2 张（名义 200）。
    assert Decimal(str(migrated["amount"])) == Decimal("20.0000")
    signal = await signal_repo.get_signal("sig_new")
    assert signal is not None
    assert signal["status"] == "pending_entry"
    assert signal["strategy_id"] == "str_old"


async def test_direct_pending_entry_migrates_to_new_signal_price(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证 Worker 撤销旧限价挂单并按新信号改价重挂，旧信号标记为已被替代。"""
    strat_repo = StrategyRepository(session_factory)
    risk_repo = RiskRepository(session_factory)
    signal_repo = SignalRepository(session_factory)
    risk_mgr = RiskManager(risk_repo)
    await risk_mgr.update_config(
        RiskConfig(enable_trading=True, max_position_amount=Decimal("5000"))
    )

    class _FakeMarket:
        async def price(self, symbol: str) -> Decimal:
            return Decimal("100.2")

        async def atr(self, symbol: str, timeframe: str, period: int) -> Decimal:
            return Decimal("2.0")

    class _FakeTrading:
        def __init__(self) -> None:
            self.orders: dict[str, OrderSnapshot] = {}
            self.canceled: list[str] = []

        async def ensure_leverage(self, **kwargs: Any) -> bool:
            return True

        async def open_position(self, request: OrderRequest) -> OrderSnapshot:
            oid = f"ord_{len(self.orders) + 1}"
            snap = OrderSnapshot(
                local_order_id=oid,
                exchange_order_id=f"ex_{oid}",
                client_order_id=oid,
                idempotency_key=request.idempotency_key or oid,
                request_id=oid,
                symbol=request.symbol,
                side=request.side,
                position_side=request.position_side,
                order_type=request.order_type,
                status=OrderStatus.NEW,
                margin_mode="cross",
                time_in_force=TimeInForce.GTC,
                volume=request.volume,
                filled_volume=Decimal("0"),
                price=request.price,
                avg_price=Decimal("0"),
                reduce_only=False,
                strategy_id=request.strategy_id,
                error_message="",
                created_at_ms=0,
                updated_at_ms=0,
            )
            self.orders[oid] = snap
            return snap

        async def get_order(self, local_order_id: str) -> OrderSnapshot | None:
            return self.orders.get(local_order_id)

        async def cancel(self, local_order_id: str) -> OrderSnapshot:
            self.canceled.append(local_order_id)
            old = self.orders[local_order_id]
            new = replace(old, status=OrderStatus.CANCELED)
            self.orders[local_order_id] = new
            return new

    market = _FakeMarket()
    trading = _FakeTrading()
    engine = DirectStrategyEngine(
        strat_repo,
        trading,  # type: ignore[arg-type]
        risk_mgr,
        market,  # type: ignore[arg-type]
        signal_status=signal_repo,
    )
    now = utc_now_ms()
    await signal_repo.create_signal(
        {
            "signal_id": "sig_old",
            "dedup_key": "BTC-USDT:trend_pullback:long:sig_old",
            "symbol": "BTC-USDT",
            "setup_type": "trend_pullback",
            "direction": "long",
            "regime": "TREND_UP",
            "score": 78,
            "entry_low": "100",
            "entry_high": "101",
            "suggested_entry": "100",
            "stop_price": "98",
            "target1": "106",
            "target2": "110",
            "rr_t1": "2.8",
            "status": "pending_entry",
            "created_at_ms": now,
            "valid_until_ms": now + 3_600_000,
        }
    )
    strategy = await strat_repo.create(
        StrategyDefinition(
            strategy_id="str_mig",
            name="Migrate",
            symbol="BTC-USDT",
            mode=StrategyMode.DIRECT,
            status=StrategyStatus.DRAFT,
            source=StrategySource.AGENT,
            source_execution_id="ex_mig",
            source_decision_id="dec_mig",
            direct=DirectConfig(
                direction="long",
                amount=Decimal("200"),
                leverage=3,
                take_profit_mode=TakeProfitMode.AGENT,
                entry_type="limit",
                entry_price=Decimal("100"),
                stop_loss_price=Decimal("98"),
                target1_price=Decimal("106"),
                expire_at_ms=now + 3_600_000,
                signal_id="sig_old",
            ),
        )
    )
    started = await engine.start(strategy)
    old_order_id = started.order.local_order_id  # type: ignore[union-attr]
    refreshed = await strat_repo.get("str_mig")
    assert refreshed is not None

    new_cfg = replace(
        refreshed.direct,  # type: ignore[arg-type]
        entry_price=Decimal("99.5"),
        stop_loss_price=Decimal("97.5"),
        target1_price=Decimal("105.5"),
        expire_at_ms=now + 7_200_000,
        signal_id="sig_new",
        pending_order_id=None,
    )
    migrated = await engine.migrate_pending_entry(refreshed, new_cfg)

    assert migrated.strategy.status is StrategyStatus.PENDING_ENTRY
    assert migrated.order is not None
    assert migrated.order.local_order_id != old_order_id
    assert migrated.order.price == Decimal("99.5")
    assert trading.canceled == [old_order_id]
    assert trading.orders[old_order_id].status is OrderStatus.CANCELED
    final = await strat_repo.get("str_mig")
    assert final is not None and final.direct is not None
    assert final.direct.entry_price == Decimal("99.5")
    assert final.direct.stop_loss_price == Decimal("97.5")
    assert final.direct.target1_price == Decimal("105.5")
    assert final.direct.signal_id == "sig_new"
    assert final.direct.pending_order_id == migrated.order.local_order_id
    old_signal = await signal_repo.get_signal("sig_old")
    assert old_signal is not None
    assert old_signal["status"] == "superseded"
    assert old_signal["reject_code"] == "STRATEGY_MIGRATED"
    events = await strat_repo.list_executions("str_mig")
    event_types = [item["event_type"] for item in events]
    assert "migrated" in event_types
    assert event_types.count("order_placed") >= 2


async def test_direct_limit_entry_watcher_fill_and_expiry(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证 DirectStrategyEngine 限价单 PENDING_ENTRY -> 成交建保护转 RUNNING / 超时撤单转 EXPIRED。"""
    strat_repo = StrategyRepository(session_factory)
    risk_repo = RiskRepository(session_factory)
    signal_repo = SignalRepository(session_factory)
    risk_mgr = RiskManager(risk_repo)
    await risk_mgr.update_config(
        RiskConfig(enable_trading=True, max_position_amount=Decimal("5000"))
    )

    class _FakeMarket:
        def __init__(self, px: Decimal) -> None:
            self.px = px

        async def price(self, symbol: str) -> Decimal:
            return self.px

        async def atr(self, symbol: str, timeframe: str, period: int) -> Decimal:
            return Decimal("2.0")

    class _FakeTrading:
        def __init__(self) -> None:
            self.orders: dict[str, OrderSnapshot] = {}
            self.canceled: list[str] = []

        async def ensure_leverage(self, **kwargs: Any) -> bool:
            return True

        async def open_position(self, request: OrderRequest) -> OrderSnapshot:
            oid = f"ord_{len(self.orders) + 1}"
            snap = OrderSnapshot(
                local_order_id=oid,
                exchange_order_id=f"ex_{oid}",
                client_order_id=oid,
                idempotency_key=request.idempotency_key or oid,
                request_id=oid,
                symbol=request.symbol,
                side=request.side,
                position_side=request.position_side,
                order_type=request.order_type,
                status=OrderStatus.NEW,
                margin_mode="cross",
                time_in_force=TimeInForce.GTC,
                volume=request.volume,
                filled_volume=Decimal("0"),
                price=request.price,
                avg_price=Decimal("0"),
                reduce_only=False,
                strategy_id=request.strategy_id,
                error_message="",
                created_at_ms=0,
                updated_at_ms=0,
            )
            self.orders[oid] = snap
            return snap

        async def get_order(self, local_order_id: str) -> OrderSnapshot | None:
            return self.orders.get(local_order_id)

        async def cancel(self, local_order_id: str) -> OrderSnapshot:
            self.canceled.append(local_order_id)
            old = self.orders[local_order_id]
            new = replace(old, status=OrderStatus.CANCELED)
            self.orders[local_order_id] = new
            return new

    market = _FakeMarket(Decimal("100.2"))
    trading = _FakeTrading()
    engine = DirectStrategyEngine(
        strat_repo,
        trading,  # type: ignore[arg-type]
        risk_mgr,
        market,  # type: ignore[arg-type]
        signal_status=signal_repo,
    )

    # 1) 限价挂单 -> PENDING_ENTRY，此时不提前建止损保护。
    now = utc_now_ms()
    s1 = await strat_repo.create(
        StrategyDefinition(
            strategy_id="str_lim_fill",
            name="Limit Fill",
            symbol="BTC-USDT",
            mode=StrategyMode.DIRECT,
            status=StrategyStatus.DRAFT,
            source=StrategySource.AGENT,
            source_execution_id="ex_lim_1",
            source_decision_id="dec_lim_1",
            direct=DirectConfig(
                direction="long",
                amount=Decimal("200"),
                leverage=3,
                take_profit_mode=TakeProfitMode.AGENT,
                entry_type="limit",
                entry_price=Decimal("100"),
                stop_loss_price=Decimal("98"),
                target1_price=Decimal("106"),
                expire_at_ms=now + 3_600_000,
            ),
        )
    )
    run_res = await engine.start(s1)
    assert run_res.strategy.status is StrategyStatus.PENDING_ENTRY
    assert await risk_mgr.latest_protection("str_lim_fill") is None

    # 模拟交易所限价成交 -> check_pending_entries 自动挂结构止损并转 RUNNING。
    oid = run_res.order.local_order_id  # type: ignore[union-attr]
    old = trading.orders[oid]
    trading.orders[oid] = replace(
        old,
        status=OrderStatus.FILLED,
        filled_volume=old.volume,
        avg_price=Decimal("100"),
    )
    handled = await engine.check_pending_entries(now_ms=now + 60_000)
    assert handled == 1
    refreshed = await strat_repo.get("str_lim_fill")
    assert refreshed is not None and refreshed.status is StrategyStatus.RUNNING
    prot = await risk_mgr.latest_protection("str_lim_fill")
    assert prot is not None and prot.stop_loss_price == Decimal("98")

    # 2) 超时未成交 -> 自动撤单并置 EXPIRED。
    s2 = await strat_repo.create(
        StrategyDefinition(
            strategy_id="str_lim_exp",
            name="Limit Expire",
            symbol="ETH-USDT",
            mode=StrategyMode.DIRECT,
            status=StrategyStatus.DRAFT,
            source=StrategySource.AGENT,
            source_execution_id="ex_lim_1",
            source_decision_id="dec_lim_1",
            direct=DirectConfig(
                direction="long",
                amount=Decimal("200"),
                leverage=3,
                take_profit_mode=TakeProfitMode.AGENT,
                entry_type="limit",
                entry_price=Decimal("100"),
                stop_loss_price=Decimal("98"),
                expire_at_ms=now + 1000,
            ),
        )
    )
    r2 = await engine.start(s2)
    assert r2.strategy.status is StrategyStatus.PENDING_ENTRY
    handled2 = await engine.check_pending_entries(now_ms=now + 5000)
    assert handled2 == 1
    refreshed2 = await strat_repo.get("str_lim_exp")
    assert refreshed2 is not None and refreshed2.status is StrategyStatus.EXPIRED
    assert len(trading.canceled) == 1


async def test_reverse_probe_scanner_driven_and_intel_ignores_funding_rate(
    session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
) -> None:
    """平仓反手在无反向结构候选时 0 Token 跳过；Intel 不再因资金费率极值唤醒 Agent。"""
    agent_repo = AgentRepository(session_factory)
    signal_repo = SignalRepository(session_factory)
    await signal_repo.update_setup_config({"mode": "live"})

    class _NoSetupScanner:
        async def scan_symbol(self, symbol: str, **kwargs: Any) -> ScanSymbolResult:
            return ScanSymbolResult(
                symbol=symbol,
                profile=resolve_scan_profile("swing"),
                regime=MarketRegime.TREND_DOWN,
                mode="live",
                winner=None,
            )

    class _Backend:
        async def get_risk_config(self) -> dict[str, Any]:
            return {"reverse_probe_enabled": True, "reverse_min_confidence": "0.6"}

        async def get_strategies(self) -> list[dict[str, Any]]:
            return []

        async def get_position(self, symbol: str | None = None) -> list[dict[str, Any]]:
            return []

    llm_called = 0

    class _Workflow:
        async def run(self, context: AgentContext) -> WorkflowResult:
            nonlocal llm_called
            llm_called += 1
            return WorkflowResult(decision=AgentDecision(action=AgentAction.HOLD), model="t")

    svc = AgentService(
        agent_repo,
        _Backend(),  # type: ignore[arg-type]
        _Workflow(),  # type: ignore[arg-type]
        signal_repository=signal_repo,
        scanner=_NoSetupScanner(),
    )
    await svc._maybe_reverse_probe(
        AgentDecision(action=AgentAction.EARLY_EXIT, symbol="BTC-USDT", strategy_id="str_1"),
        closed_side="long",
        trade_mode=AgentTradeMode.AUTO,
        execution_id="ex_1",
    )
    assert llm_called == 0

    # Intel AnomalyDetector：极端资金费率不再触发唤醒。
    intel_engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'intel.db').as_posix()}")
    async with intel_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    intel_sf = async_sessionmaker(intel_engine, expire_on_commit=False)
    intel_repo = IntelRepository(intel_sf)
    detector = AnomalyDetector(intel_repo)
    triggered = await detector.evaluate_and_trigger(
        watched_symbols=["BTC-USDT"],
        new_items=[],
        derivatives_by_symbol={"BTC-USDT": {"funding_rate": "0.005"}},
    )
    await intel_engine.dispose()
    assert triggered is False


async def test_direct_signal_lifecycle_sync_on_fill_stop_and_close(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """限价成交、止损后停止以及手动平仓均应同步推进关联信号状态，避免停留在 pending_entry。"""
    strat_repo = StrategyRepository(session_factory)
    risk_repo = RiskRepository(session_factory)
    signal_repo = SignalRepository(session_factory)
    risk_mgr = RiskManager(risk_repo, strategy_repository=strat_repo)
    await risk_mgr.update_config(
        RiskConfig(enable_trading=True, max_position_amount=Decimal("5000"))
    )

    class _FakeMarket:
        def __init__(self, price: Decimal) -> None:
            self.p = price

        async def price(self, symbol: str) -> Decimal:
            return self.p

        async def atr(self, symbol: str, timeframe: str = "1h", period: int = 14) -> Decimal:
            return Decimal("2")

    class _FakeTrading:
        def __init__(self) -> None:
            self.orders: dict[str, OrderSnapshot] = {}

        async def ensure_leverage(self, **kwargs: Any) -> bool:
            return True

        async def open_position(self, request: OrderRequest) -> OrderSnapshot:
            oid = f"ord_{len(self.orders) + 1}"
            snap = OrderSnapshot(
                local_order_id=oid,
                exchange_order_id=f"ex_{oid}",
                client_order_id=oid,
                idempotency_key=request.idempotency_key or oid,
                request_id=oid,
                symbol=request.symbol,
                side=request.side,
                position_side=request.position_side,
                order_type=request.order_type,
                status=OrderStatus.NEW,
                margin_mode="cross",
                time_in_force=TimeInForce.GTC,
                volume=request.volume,
                filled_volume=Decimal("0"),
                price=request.price,
                avg_price=Decimal("0"),
                reduce_only=False,
                strategy_id=request.strategy_id,
                error_message="",
                created_at_ms=0,
                updated_at_ms=0,
            )
            self.orders[oid] = snap
            return snap

        async def get_order(self, local_order_id: str) -> OrderSnapshot | None:
            return self.orders.get(local_order_id)

        async def positions(self, symbol: str | None = None) -> list[Any]:
            return []

    now = utc_now_ms()
    await signal_repo.create_signal(
        {
            "signal_id": "sig_sync_1",
            "dedup_key": "DOGE-USDT:trend_pullback:short:1",
            "symbol": "DOGE-USDT",
            "setup_type": "trend_pullback",
            "direction": "short",
            "regime": "TREND_DOWN",
            "score": 85,
            "entry_low": 0.044,
            "entry_high": 0.045,
            "suggested_entry": 0.0445,
            "stop_price": 0.0455,
            "target1": 0.042,
            "target2": 0.041,
            "rr_t1": 2.5,
            "status": "pending_entry",
            "anchor_open_time_ms": now - 900_000,
            "created_at_ms": now,
            "valid_until_ms": now + 3_600_000,
        }
    )
    await signal_repo.create_signal(
        {
            "signal_id": "sig_sync_2",
            "dedup_key": "ETH-USDT:trend_pullback:long:1",
            "symbol": "ETH-USDT",
            "setup_type": "trend_pullback",
            "direction": "long",
            "regime": "TREND_UP",
            "score": 80,
            "entry_low": 2000,
            "entry_high": 2010,
            "suggested_entry": 2005,
            "stop_price": 1980,
            "target1": 2060,
            "target2": 2090,
            "rr_t1": 2.2,
            "status": "pending_entry",
            "anchor_open_time_ms": now - 900_000,
            "created_at_ms": now,
            "valid_until_ms": now + 3_600_000,
        }
    )

    trading = _FakeTrading()
    engine = DirectStrategyEngine(
        strat_repo,
        trading,  # type: ignore[arg-type]
        risk_mgr,
        _FakeMarket(Decimal("100")),  # type: ignore[arg-type]
        signal_status=signal_repo,
    )

    # 1) 限价单成交 -> filled，随后止损清仓并 stop() -> closed
    s1 = await strat_repo.create(
        StrategyDefinition(
            strategy_id="str_sync_1",
            name="Sync Fill Stop",
            symbol="DOGE-USDT",
            mode=StrategyMode.DIRECT,
            status=StrategyStatus.DRAFT,
            source=StrategySource.AGENT,
            source_execution_id="ex_sync_1",
            source_decision_id="dec_sync_1",
            direct=DirectConfig(
                direction="short",
                amount=Decimal("200"),
                leverage=3,
                take_profit_mode=TakeProfitMode.AGENT,
                entry_type="limit",
                entry_price=Decimal("100"),
                stop_loss_price=Decimal("102"),
                target1_price=Decimal("94"),
                expire_at_ms=now + 3_600_000,
                signal_id="sig_sync_1",
            ),
        )
    )
    res1 = await engine.start(s1)
    assert res1.order is not None
    old = trading.orders[res1.order.local_order_id]
    trading.orders[res1.order.local_order_id] = replace(
        old, status=OrderStatus.FILLED, filled_volume=old.volume, avg_price=Decimal("100")
    )
    await engine.check_pending_entries(now_ms=now + 60_000)
    sig1_filled = await signal_repo.get_signal("sig_sync_1")
    assert sig1_filled is not None and sig1_filled["status"] == "filled"

    running_s1 = await strat_repo.get("str_sync_1")
    assert running_s1 is not None
    await engine.stop(running_s1, reason="agent")
    sig1_closed = await signal_repo.get_signal("sig_sync_1")
    assert sig1_closed is not None and sig1_closed["status"] == "closed"

    # 2) 未成交的挂单策略直接 stop() -> invalidated
    s2 = await strat_repo.create(
        StrategyDefinition(
            strategy_id="str_sync_2",
            name="Sync Stop Pending",
            symbol="ETH-USDT",
            mode=StrategyMode.DIRECT,
            status=StrategyStatus.DRAFT,
            source=StrategySource.AGENT,
            source_execution_id="ex_sync_2",
            source_decision_id="dec_sync_2",
            direct=DirectConfig(
                direction="long",
                amount=Decimal("200"),
                leverage=3,
                take_profit_mode=TakeProfitMode.AGENT,
                entry_type="limit",
                entry_price=Decimal("100"),
                stop_loss_price=Decimal("98"),
                expire_at_ms=now + 3_600_000,
                signal_id="sig_sync_2",
            ),
        )
    )
    res2 = await engine.start(s2)
    await engine.stop(res2.strategy, reason="manual")
    sig2 = await signal_repo.get_signal("sig_sync_2")
    assert sig2 is not None and sig2["status"] == "invalidated"
