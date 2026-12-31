"""统一交易方案（Trading Profile）与止损保护参数快照单元测试。"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from astra_trade.backend.infra.db.base import Base
from astra_trade.backend.modules.trading.common.profiles import (
    DEFAULT_TRADING_PROFILES,
    FORBIDDEN_SAFETY_KEYS,
    matches_profile,
    sanitize_risk_params,
    sanitize_setup_params,
)
from astra_trade.backend.modules.trading.job.stop_loss_monitor import StopLossMonitor
from astra_trade.backend.modules.trading.models.entity import TradingProfileRow  # noqa: F401
from astra_trade.backend.modules.trading.repository import RiskRepository, TradingProfileRepository
from astra_trade.common.domain.risk import (
    ProtectionSource,
    ProtectionStatus,
    RiskConfig,
    StopProtection,
)


def test_sanitize_strips_safety_floors_and_fills_defaults() -> None:
    """风控方案清洗必须剥离全部安全底线字段，并用默认预设补齐缺失项。"""
    raw_risk = {
        "atr_timeframe": "15m",
        "enable_trading": True,
        "global_stop": True,
        "stop_loss_enabled": False,
        "max_leverage": 125,
        "max_total_position_amount": "999999",
    }
    cleaned = sanitize_risk_params(raw_risk)
    for forbidden in FORBIDDEN_SAFETY_KEYS:
        assert forbidden not in cleaned
    assert cleaned["atr_timeframe"] == "15m"
    assert cleaned["atr_period"] == 14
    assert cleaned["trailing_stop_enabled"] is True
    assert cleaned["breakeven_fee_buffer"] == "0.0015"

    # 信号参数缺失时按对应周期（intraday）自动填充默认，并以按 gate_code 组织的 gates 字典返回
    setup_clean = sanitize_setup_params(
        {"scan_profile": "intraday", "gates": {"G0_SCORE": {"params": {"min_score": 52}}}}
    )
    assert setup_clean["scan_profile"] == "intraday"
    assert setup_clean["trigger_timeframe"] == "15m"
    assert setup_clean["signal_valid_bars"] == 4
    assert setup_clean["gates"]["G0_SCORE"]["params"]["min_score"] == 52
    assert "G0_SCORE" in setup_clean["gates"]


@pytest.mark.asyncio
async def test_profile_repo_seeds_edits_and_resets_builtin(tmp_path: Path) -> None:
    """内置三套默认方案自动填充；修改内置方案后以用户修改为准，且支持恢复默认。"""
    db_file = tmp_path / "profiles.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sf = async_sessionmaker(engine, expire_on_commit=False)
    repo = TradingProfileRepository(sf)

    items = await repo.list_profiles()
    assert len(items) == len(DEFAULT_TRADING_PROFILES)
    ids = [x["profile_id"] for x in items]
    assert ids == ["builtin_intraday", "builtin_swing", "builtin_position"]

    # 直接修改内置方案，再次 ensure_defaults() 不得覆盖用户改动
    updated = await repo.update_profile(
        "builtin_intraday",
        {
            "setup_params": {"gates": {"G0_SCORE": {"params": {"min_score": 72}}}},
            "risk_params": {"trailing_stop_atr": "0.6"},
        },
    )
    assert updated["setup_params"]["gates"]["G0_SCORE"]["params"]["min_score"] == 72
    assert updated["risk_params"]["trailing_stop_atr"] == "0.6"
    await repo.ensure_defaults()
    reloaded = await repo.get_profile("builtin_intraday")
    assert reloaded is not None
    assert reloaded["setup_params"]["gates"]["G0_SCORE"]["params"]["min_score"] == 72
    assert reloaded["risk_params"]["trailing_stop_atr"] == "0.6"

    # 内置方案不可删除
    with pytest.raises(ValueError, match="内置方案不可删除"):
        await repo.delete_profile("builtin_intraday")

    # 恢复默认后回到出厂配置
    reset = await repo.reset_builtin_profile("builtin_intraday")
    assert reset["setup_params"]["gates"]["G0_SCORE"]["params"]["min_score"] == 55
    assert reset["risk_params"]["trailing_stop_atr"] == "1.0"

    # 自定义方案创建与删除
    custom = await repo.create_profile(
        {
            "name": "我的激进日内",
            "setup_params": {
                "scan_profile": "intraday",
                "gates": {"G3_NET_RR": {"params": {"min_rr": "1.3"}}},
            },
        }
    )
    assert custom["is_builtin"] is False
    assert custom["setup_params"]["trigger_timeframe"] == "15m"
    assert await repo.delete_profile(custom["profile_id"]) is True
    assert await repo.get_profile(custom["profile_id"]) is None
    await engine.dispose()


def test_matches_profile_detects_modifications() -> None:
    """能正确判断账户当前配置是否与方案匹配（用于 UI 展示已微调状态）。"""
    swing = DEFAULT_TRADING_PROFILES[1]
    assert matches_profile(swing, swing["setup_params"], swing["risk_params"]) is True
    modified_setup = {
        **swing["setup_params"],
        "gates": {
            **swing["setup_params"]["gates"],
            "G0_SCORE": {"enabled": True, "params": {"min_score": 99}},
        },
    }
    assert matches_profile(swing, modified_setup, swing["risk_params"]) is False


@pytest.mark.asyncio
async def test_protection_snapshot_persists_and_isolates_from_live_config(tmp_path: Path) -> None:
    """开仓保护单快照追踪参数后，切换全局风控不影响已有持仓的追踪/保本规则。"""
    db_file = tmp_path / "prot.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sf = async_sessionmaker(engine, expire_on_commit=False)
    repo = RiskRepository(sf, exchange_id=1, account_id=1)

    prot = StopProtection(
        protection_id="prot_snap_1",
        strategy_id="str_1",
        symbol="BTC-USDT",
        position_side="long",
        entry_price=Decimal("100"),
        atr=Decimal("2"),
        atr_timeframe="4h",
        atr_period=14,
        atr_multiplier=Decimal("2"),
        stop_loss_price=Decimal("96"),
        status=ProtectionStatus.ACTIVE,
        source=ProtectionSource.LOCAL,
        initial_stop_loss_price=Decimal("96"),
        trailing_stop_enabled=True,
        breakeven_trigger_atr=Decimal("2.0"),
        breakeven_fee_buffer=Decimal("0.002"),
        trailing_stop_atr=Decimal("1.5"),
    )
    await repo.add_protection(prot)
    loaded = await repo.latest_protection("str_1")
    assert loaded is not None
    assert loaded.trailing_stop_enabled is True
    assert loaded.breakeven_trigger_atr == Decimal("2.0")
    assert loaded.breakeven_fee_buffer == Decimal("0.002")
    assert loaded.trailing_stop_atr == Decimal("1.5")

    # 全局配置已切换到日内（保本 0.5×ATR），但老持仓快照是 2.0×ATR，在 102（+1×ATR）不得提前收紧
    tightened: list[tuple[str, Decimal]] = []

    class _FakeRisk:
        async def config_for(self, _symbol: str) -> RiskConfig:
            return RiskConfig(
                max_position_amount=Decimal("1000"),
                max_total_position_amount=Decimal("2000"),
                trailing_stop_enabled=True,
                breakeven_trigger_atr=Decimal("0.5"),
                breakeven_fee_buffer=Decimal("0.001"),
                trailing_stop_atr=Decimal("0.5"),
            )

        async def tighten_stop(self, pid: str, candidate: Decimal) -> None:
            tightened.append((pid, candidate))

    class _FakePrices:
        async def price(self, _symbol: str) -> Decimal:
            return Decimal("102")

    monitor = StopLossMonitor(engine=object(), risk=_FakeRisk(), prices=_FakePrices())  # type: ignore[arg-type]
    await monitor._maybe_tighten_trailing(loaded, Decimal("102"))
    assert tightened == []

    # 涨到 105（+2.5×ATR >= 快照 2.0×ATR）后应按快照 trailing_stop_atr=1.5 收紧至 105 - 2*1.5 = 102
    await monitor._maybe_tighten_trailing(loaded, Decimal("105"))
    assert len(tightened) == 1
    assert tightened[0][1] == Decimal("102")
    await engine.dispose()


@pytest.mark.asyncio
async def test_chat_trading_profile_tools_respect_permissions(tmp_path: Path) -> None:
    """对话工具 list_trading_profiles 与 apply_trading_profile 应遵循三档权限与白名单。"""
    from astra_trade.backend.modules.agent.chat.service import ChatRuntime
    from astra_trade.backend.modules.agent.common import is_allowed_write_execution
    from astra_trade.common.config import get_settings

    assert is_allowed_write_execution("apply_trading_profile") is True

    db_file = tmp_path / "chat_prof.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sf = async_sessionmaker(engine, expire_on_commit=False)

    settings = get_settings().model_copy(update={"data_dir": tmp_path})
    rt = ChatRuntime(settings=settings, session_factory=sf)

    # read_only: 只可见 list_trading_profiles，不可见 apply_trading_profile
    ro_ts = rt._build_tool_service("s_ro", permission_mode="read_only", account_id=1, exchange_id=1)
    ro_names = {d["name"] for d in ro_ts.descriptors(scope="chat")}
    assert "list_trading_profiles" in ro_names
    assert "apply_trading_profile" not in ro_names

    listed = await ro_ts.call("list_trading_profiles", {}, scope="chat")
    assert len(listed["items"]) == 3

    # ask: apply_trading_profile 仅生成 L3 确认卡片而不直接写入
    ask_ts = rt._build_tool_service("s_ask", permission_mode="ask", account_id=1, exchange_id=1)
    ask_names = {d["name"] for d in ask_ts.descriptors(scope="chat")}
    assert "apply_trading_profile" in ask_names
    res = await ask_ts.call(
        "apply_trading_profile",
        {"profile_id": "builtin_intraday", "reason": "切到日内"},
        scope="chat",
    )
    assert res["status"] == "pending_confirm"
    assert res["action_card"]["risk_level"] == "L3"
    assert res["action_card"]["preview"]["profile_id"] == "builtin_intraday"
    assert "enable_trading" in res["action_card"]["preview"]["kept_safety_fields"]
    await engine.dispose()
