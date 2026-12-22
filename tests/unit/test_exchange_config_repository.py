"""交易所对接与账户两级仓储测试。"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.infra.security.secrets import SecretBox, generate_fernet_key
from astra_trade.backend.modules.exchange.models.entity.exchange import ExchangeAccount
from astra_trade.backend.modules.exchange.repository.exchange_repository import ExchangeRepository


def _repository(
    session_factory: async_sessionmaker[AsyncSession],
) -> ExchangeRepository:
    """构造使用临时密钥的仓储。"""
    return ExchangeRepository(session_factory, secret_box=SecretBox(generate_fernet_key()))


async def test_exchange_credentials_are_encrypted(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证凭证只保存密文，列表不泄露。"""
    repository = _repository(session_factory)
    saved = await repository.save_exchange(
        exchange_code="htx",
        exchange_name="HTX 主账户",
        api_key="key-12345678",
        api_secret="secret-abcdefgh",
        is_default=True,
    )
    assert saved.api_key_hint == "key-****5678"
    assert saved.exchange_no == "htx-1"

    listed = await repository.list_exchanges()
    assert listed[0].api_key == ""
    full = await repository.get_exchange(saved.id)
    assert full is not None
    assert full.api_key == "key-12345678"
    assert full.api_secret == "secret-abcdefgh"


async def test_exchange_no_is_never_reused(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证删除交易所后编号不复用。"""
    repository = _repository(session_factory)
    first = await repository.save_exchange(exchange_code="htx")
    await repository.delete_exchange(first.id)
    second = await repository.save_exchange(exchange_code="htx")
    assert first.exchange_no == "htx-1"
    assert second.exchange_no == "htx-2"


async def test_exchange_delete_cascades_accounts(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证删除交易所时连同账户与凭证一起移除。"""
    repository = _repository(session_factory)
    exchange = await repository.save_exchange(exchange_code="htx", api_key="key-1")
    await repository.save_account(exchange_id=exchange.id, account_type="futures")

    await repository.delete_exchange(exchange.id)
    assert await repository.get_exchange(exchange.id) is None
    assert await repository.list_accounts() == []

    async with session_factory() as session:
        rows = await session.scalars(select(ExchangeAccount))
        assert rows.all() == []

    with pytest.raises(KeyError):
        await repository.delete_exchange(exchange.id)


async def test_account_defaults_are_scoped_per_exchange(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证交易所默认全局唯一、账户默认在交易所内唯一。"""
    repository = _repository(session_factory)
    first = await repository.save_exchange(exchange_code="htx", is_default=True)
    second = await repository.save_exchange(exchange_code="htx", is_default=True)

    exchanges = {item.id: item for item in await repository.list_exchanges()}
    assert exchanges[first.id].is_default is False
    assert exchanges[second.id].is_default is True

    account = await repository.save_account(
        exchange_id=second.id, account_type="futures", is_default=True
    )
    assert account.account_code == f"{second.exchange_no}-futures"
    assert account.is_default is True

    with pytest.raises(ValueError):
        await repository.save_account(exchange_id=second.id, account_type="futures")


async def test_switch_account_updates_both_defaults(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证切换账户会同时改写默认交易所与交易所内默认账户。"""
    repository = _repository(session_factory)
    first = await repository.save_exchange(exchange_code="htx", api_key="key-1", is_default=True)
    second = await repository.save_exchange(exchange_code="htx", api_key="key-2")
    first_account = await repository.save_account(exchange_id=first.id, is_default=True)
    target = await repository.save_account(exchange_id=second.id, is_default=True)
    sibling = await repository.save_account(
        exchange_id=second.id, account_type="spot", is_default=True
    )

    switched = await repository.switch_account(target.id)
    assert switched.id == target.id
    assert switched.exchange.is_default is True
    assert switched.is_default is True

    accounts = {item.id: item for item in await repository.list_accounts()}
    # 同一交易所内只保留一个默认账户。
    assert accounts[sibling.id].is_default is False
    # 其他交易所不再是默认交易所，但其内部默认账户不受影响。
    assert accounts[first_account.id].is_default is True
    assert accounts[first_account.id].exchange.is_default is False


async def test_switch_rejects_account_without_credentials(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证未配置凭证的交易所账户不可切换。"""
    repository = _repository(session_factory)
    exchange = await repository.save_exchange(exchange_code="htx")
    account = await repository.save_account(exchange_id=exchange.id)

    with pytest.raises(ValueError):
        await repository.switch_account(account.id)


async def test_selectable_accounts_exclude_unconfigured(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证可切换列表只包含已启用且已配置凭证的账户。"""
    repository = _repository(session_factory)
    configured = await repository.save_exchange(exchange_code="htx", api_key="key-1")
    plain = await repository.save_exchange(exchange_code="htx")
    await repository.save_account(exchange_id=configured.id)
    await repository.save_account(exchange_id=plain.id)

    selectable = await repository.list_selectable()
    assert [item.exchange_id for item in selectable] == [configured.id]


async def test_demo_exchange_is_selectable_without_credentials(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证模拟交易所不填凭证也能进入顶部栏并切换为默认。"""
    repository = _repository(session_factory)
    demo = await repository.save_exchange(exchange_code="htx", demo=True)
    account = await repository.save_account(exchange_id=demo.id, demo_balance="500")

    # 无 api_key_hint，但因为模拟盘仍然可被选择。
    selectable = await repository.list_selectable()
    assert [item.id for item in selectable] == [account.id]

    switched = await repository.switch_account(account.id)
    assert switched.exchange.is_default is True
    assert switched.demo is True


async def test_demo_exchange_marks_accounts_and_gates_balances(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证模拟标记属于交易所层，且只有模拟账户可充入金额。"""
    from decimal import Decimal

    repository = _repository(session_factory)
    demo = await repository.save_exchange(exchange_code="htx", demo=True)
    real = await repository.save_exchange(exchange_code="htx")
    assert demo.demo is True
    assert real.demo is False

    demo_account = await repository.save_account(exchange_id=demo.id, demo_balance="1000")
    # 账户继承交易所的模拟标记，并保存初始虚拟资金。
    assert demo_account.demo is True
    assert demo_account.demo_balance == Decimal("1000.000000000000000000")

    # 非模拟交易所即使传了金额也不保存余额。
    real_account = await repository.save_account(
        exchange_id=real.id, account_type="spot", demo_balance="500"
    )
    assert real_account.demo is False
    assert real_account.demo_balance == Decimal("0")

    with pytest.raises(ValueError):
        await repository.deposit_demo_funds(real_account.id, "100")


async def test_deposit_demo_funds_accumulates(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证充入金额累加到虚拟资金，且拒绝非正金额。"""
    from decimal import Decimal

    repository = _repository(session_factory)
    exchange = await repository.save_exchange(exchange_code="htx", demo=True)
    account = await repository.save_account(exchange_id=exchange.id, demo_balance="100")

    first = await repository.deposit_demo_funds(account.id, "250.5")
    assert first.demo_balance == Decimal("350.500000000000000000")
    second = await repository.deposit_demo_funds(account.id, Decimal("0.5"))
    assert second.demo_balance == Decimal("351.000000000000000000")

    with pytest.raises(ValueError):
        await repository.deposit_demo_funds(account.id, "0")
    with pytest.raises(ValueError):
        await repository.deposit_demo_funds(account.id, "-1")
    with pytest.raises(KeyError):
        await repository.deposit_demo_funds(999_999, "1")


async def test_deposit_writes_cash_flow_ledger(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证每次充入都写一条资金流水，划转后余额可与虚拟资金逐笔对账。"""
    from decimal import Decimal

    repository = _repository(session_factory)
    exchange = await repository.save_exchange(exchange_code="htx", demo=True)
    account = await repository.save_account(exchange_id=exchange.id, demo_balance="100")

    await repository.deposit_demo_funds(account.id, "250.5")
    await repository.deposit_demo_funds(account.id, "0.5")
    # 被拒绝的金额不能留下流水。
    with pytest.raises(ValueError):
        await repository.deposit_demo_funds(account.id, "0")

    flows = await repository.list_cash_flows(account.id)
    assert len(flows) == 2
    # 时间倒序：最新一笔在最前。
    latest, earliest = flows
    assert latest["flow_type"] == "deposit"
    assert Decimal(latest["amount"]) == Decimal("0.5")
    assert Decimal(latest["balance_after"]) == Decimal("351")
    assert latest["currency"] == "USDT"
    assert Decimal(earliest["amount"]) == Decimal("250.5")
    assert Decimal(earliest["balance_after"]) == Decimal("350.5")
    # 最后一笔的划转后余额必须等于账户当前虚拟资金。
    assert (
        Decimal(latest["balance_after"]) == (await repository.get_account(account.id)).demo_balance
    )

    with pytest.raises(KeyError):
        await repository.list_cash_flows(999_999)


async def test_editing_account_keeps_demo_balance(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证编辑账户时 ``demo_balance`` 不会覆盖已充入的余额。"""
    from decimal import Decimal

    repository = _repository(session_factory)
    exchange = await repository.save_exchange(exchange_code="htx", demo=True)
    account = await repository.save_account(exchange_id=exchange.id, demo_balance="100")
    await repository.deposit_demo_funds(account.id, "400")

    updated = await repository.save_account(
        exchange_id=exchange.id,
        account_id=account.id,
        account_name="重命名",
        demo_balance="999999",
    )
    assert updated.demo_balance == Decimal("500.000000000000000000")
    assert updated.account_name == "重命名"


async def test_account_scoping_isolates_orders(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证不同账户的订单与持仓互不干扰。"""
    from decimal import Decimal

    from astra_trade.backend.modules.trading.repository.trading_repository import TradingRepository
    from astra_trade.common.domain.trading import (
        OrderRequest,
        OrderSide,
        OrderType,
        PositionSide,
        PositionSnapshot,
    )

    account_a = TradingRepository(session_factory, exchange_id=1, account_id=1)
    account_b = TradingRepository(session_factory, exchange_id=1, account_id=2)
    request = OrderRequest(
        symbol="BTC-USDT",
        side=OrderSide.BUY,
        volume=Decimal("1"),
        order_type=OrderType.MARKET,
        idempotency_key="key-a",
    )
    await account_a.insert_order(
        request,
        local_order_id="order-a",
        request_id="req-a",
        idempotency_key="key-a",
        client_order_id="1",
    )
    assert len(await account_a.list_orders()) == 1
    assert await account_b.list_orders() == []

    position = PositionSnapshot(
        symbol="BTC-USDT",
        position_side=PositionSide.LONG,
        margin_mode="cross",
        volume=Decimal("1"),
        available=Decimal("1"),
        entry_price=Decimal("100"),
        mark_price=Decimal("100"),
        unrealized_pnl=Decimal("0"),
        leverage=2,
    )
    await account_a.replace_positions([position])
    assert len(await account_a.list_positions()) == 1
    assert await account_b.list_positions() == []


async def test_delete_account_cascades_scoped_data(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """验证删除账户会级联清空其策略/交易/风控/杠杆记录，且不影响其他账户。"""
    from decimal import Decimal

    from sqlalchemy import func

    from astra_trade.backend.modules.exchange.models.entity.exchange import AccountLeverage
    from astra_trade.backend.modules.trading.models.entity.risk import RiskRecord
    from astra_trade.backend.modules.trading.models.entity.strategy import (
        StrategyDirectConfig,
        StrategyExecution,
        StrategyInfo,
    )
    from astra_trade.backend.modules.trading.models.entity.trading import (
        TradeAccountSnapshot,
        TradeEvent,
        TradeFill,
        TradeOrder,
        TradePosition,
    )

    repository = _repository(session_factory)
    exchange = await repository.save_exchange(exchange_code="htx", demo=True)
    target = await repository.save_account(exchange_id=exchange.id, account_type="futures")
    control = await repository.save_account(exchange_id=exchange.id, account_type="spot")

    async def _count(model: type, column: Any, value: Any) -> int:
        async with session_factory() as session:
            return int(
                await session.scalar(select(func.count()).select_from(model).where(column == value))
                or 0
            )

    # 策略子表无 account_id，按 strategy_id 计数。
    account_scoped = (
        StrategyInfo,
        TradeOrder,
        TradeFill,
        TradePosition,
        TradeAccountSnapshot,
        TradeEvent,
        RiskRecord,
        AccountLeverage,
    )
    strategy_owned = (StrategyDirectConfig, StrategyExecution)

    # 给两个账户各灌一份同构数据，验证只清目标账户。
    async with session_factory() as session:
        for account, tag in ((target.id, "t"), (control.id, "c")):
            session.add(
                StrategyInfo(
                    strategy_id=f"s-{tag}",
                    name=f"strategy-{tag}",
                    exchange_id=exchange.id,
                    account_id=account,
                    symbol="BTC-USDT",
                    mode="DIRECT",
                    budget=Decimal("0"),
                )
            )
            session.add(
                StrategyDirectConfig(
                    strategy_id=f"s-{tag}",
                    direction="long",
                    amount=Decimal("10"),
                    leverage=3,
                )
            )
            session.add(
                StrategyExecution(
                    execution_id=f"e-{tag}",
                    strategy_id=f"s-{tag}",
                    event_type="CREATED",
                )
            )
            session.add(
                TradeOrder(
                    local_order_id=f"o-{tag}",
                    account_id=account,
                    exchange_id=exchange.id,
                    client_order_id=f"c-{tag}",
                    idempotency_key=f"k-{tag}",
                    request_id=f"r-{tag}",
                    symbol="BTC-USDT",
                    side="buy",
                    position_side="long",
                    order_type="market",
                    status="filled",
                    margin_mode="cross",
                    time_in_force="ioc",
                    volume=Decimal("1"),
                )
            )
            session.add(
                TradeFill(
                    account_id=account,
                    exchange_id=exchange.id,
                    exchange_trade_id=f"ft-{tag}",
                    exchange_order_id=f"eo-{tag}",
                    local_order_id=f"o-{tag}",
                    symbol="BTC-USDT",
                    side="buy",
                    position_side="long",
                    price=Decimal("100"),
                    volume=Decimal("1"),
                )
            )
            session.add(
                TradePosition(
                    account_id=account,
                    exchange_id=exchange.id,
                    symbol="BTC-USDT",
                    position_side="long",
                    margin_mode="cross",
                )
            )
            session.add(
                TradeAccountSnapshot(
                    account_id=account,
                    exchange_id=exchange.id,
                    currency="USDT",
                    equity=Decimal("100"),
                    available=Decimal("100"),
                    margin=Decimal("0"),
                    unrealized_pnl=Decimal("0"),
                    updated_at_ms=1,
                )
            )
            session.add(
                TradeEvent(
                    account_id=account,
                    exchange_id=exchange.id,
                    event_id=f"ev-{tag}",
                    event_type="ORDER_FILLED",
                )
            )
            session.add(
                RiskRecord(
                    account_id=account,
                    exchange_id=exchange.id,
                    record_id=f"rr-{tag}",
                    record_type="preflight",
                )
            )
            session.add(AccountLeverage(account_id=account, symbol="BTC-USDT"))
        await session.commit()

    # 前置条件：两个账户都有数据。
    assert await _count(StrategyInfo, StrategyInfo.account_id, target.id) == 1
    assert await _count(TradeOrder, TradeOrder.account_id, control.id) == 1

    await repository.delete_account(target.id)

    # 目标账户：账户作用域表与策略子表全部清空。
    for model in account_scoped:
        assert await _count(model, model.account_id, target.id) == 0, model
    for model in strategy_owned:
        assert await _count(model, model.strategy_id, "s-t") == 0, model

    # 控制账户：一份都不能被误删。
    for model in account_scoped:
        assert await _count(model, model.account_id, control.id) == 1, model
    for model in strategy_owned:
        assert await _count(model, model.strategy_id, "s-c") == 1, model

    assert await repository.get_account(target.id) is None

    with pytest.raises(KeyError):
        await repository.delete_account(target.id)
