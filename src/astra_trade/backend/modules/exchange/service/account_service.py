"""交易所账户配置与资金流水服务。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from decimal import Decimal
from typing import Any

from fastapi import HTTPException

from astra_trade.backend.modules.exchange.repository import ExchangeRepository
from astra_trade.common.domain.account import ExchangeAccountConfig
from astra_trade.common.utils.symbols import DEFAULT_EXCHANGE_SYMBOLS


def _exchange_repository() -> ExchangeRepository:
    """延迟创建交易所与账户仓储。"""
    return ExchangeRepository.default()


async def account_key(account_id: int | None) -> str | None:
    """把账户主键解析为后台运行时键；未指定账户时返回 ``None``。

    桌面端只持有 ``account_id``，而后台运行时按
    ``exchange_no:account_code`` 索引账户，这里统一做一次映射。

    Raises:
        HTTPException: 账户不存在。
    """
    if not account_id:
        return None
    item = await _exchange_repository().get_account(int(account_id), include_secret=False)
    if item is None:
        raise HTTPException(status_code=404, detail=f"账户不存在: {account_id}")
    return item.key


async def list_account_configs(
    *,
    session_factory: Any | None = None,
    include_secret: bool = True,
) -> list[ExchangeAccountConfig]:
    """读取账户配置列表（供交易运行时装配账户使用）。"""
    repository = (
        ExchangeRepository(session_factory)
        if session_factory is not None
        else _exchange_repository()
    )
    return await repository.list_accounts(include_secret=include_secret)


def demo_balance_provider(
    session_factory: Any,
    account_id: int,
) -> Callable[[], Awaitable[Decimal]]:
    """构造读取模拟账户虚拟资金的回调。

    模拟交易适配器属于 ``adapters/`` 层，不得直接访问数据库；由本服务层读取
    账户配置并以回调形式注入。
    """
    repository = ExchangeRepository(session_factory)

    async def _read() -> Decimal:
        account = await repository.get_account(account_id, include_secret=False)
        if account is None:
            return Decimal("0")
        return account.demo_balance

    return _read


def _account_payload(item: Any) -> dict[str, Any]:
    """序列化交易所账户，并附带所属交易所摘要。"""
    return {
        "account_id": item.id,
        "exchange_id": item.exchange_id,
        "account_code": item.account_code,
        "account_name": item.account_name,
        "account_type": item.account_type,
        "margin_mode": item.margin_mode,
        "position_mode": item.position_mode,
        "demo": item.demo,
        "demo_balance": str(item.demo_balance),
        "enabled": item.enabled,
        "trading_enabled": item.trading_enabled,
        "is_default": item.is_default,
        "extra": item.extra,
        "exchange_code": item.exchange.exchange_code,
        "exchange_no": item.exchange.exchange_no,
        "exchange_name": item.exchange.exchange_name,
        "exchange_enabled": item.exchange.enabled,
        "exchange_is_default": item.exchange.is_default,
        "symbols": list(getattr(item.exchange, "symbols", DEFAULT_EXCHANGE_SYMBOLS)),
        "has_credentials": bool(item.exchange.api_key_hint),
        "api_key_hint": item.exchange.api_key_hint,
    }


async def list_exchange_accounts(exchange_id: int | None = None) -> list[dict[str, Any]]:
    """列出交易所账户。"""
    repository = _exchange_repository()
    items = await repository.list_accounts(exchange_id=exchange_id)
    return [_account_payload(item) for item in items]


async def save_exchange_account(body: Mapping[str, Any]) -> dict[str, Any]:
    """创建或更新交易所账户。"""
    account_id = body.get("account_id")
    item = await _exchange_repository().save_account(
        exchange_id=int(body.get("exchange_id") or 0),
        account_id=int(account_id) if account_id else None,
        account_type=str(body.get("account_type") or "futures"),
        account_name=str(body.get("account_name") or ""),
        margin_mode=str(body.get("margin_mode") or "cross"),
        position_mode=str(body.get("position_mode") or "single_side"),
        demo_balance=body.get("demo_balance"),
        enabled=bool(body.get("enabled", True)),
        trading_enabled=bool(body.get("trading_enabled", False)),
        is_default=bool(body.get("is_default", False)),
        extra=body.get("extra") if isinstance(body.get("extra"), dict) else {},
    )
    return _account_payload(item)


async def set_default_exchange_account(account_id: int) -> dict[str, Any]:
    """设置交易所内默认账户。"""
    item = await _exchange_repository().set_default_account(account_id)
    return _account_payload(item)


async def deposit_demo_funds(account_id: int, body: Mapping[str, Any]) -> dict[str, Any]:
    """给模拟交易所的账户充入虚拟资金。"""
    amount = body.get("amount")
    if amount is None:
        raise ValueError("缺少充入金额")
    item = await _exchange_repository().deposit_demo_funds(account_id, amount)
    return _account_payload(item)


async def list_account_cash_flows(
    account_id: int,
    *,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """列出账户的资金流水（充入 / 划出），按时间倒序。"""
    return await _exchange_repository().list_cash_flows(account_id, limit=limit)


async def delete_exchange_account(account_id: int) -> None:
    """删除交易所账户。"""
    await _exchange_repository().delete_account(account_id)


async def list_selectable_accounts() -> list[dict[str, Any]]:
    """列出可切换的账户：已启用，且已配置凭证或属于模拟交易所。"""
    try:
        items = await _exchange_repository().list_selectable()
    except Exception:
        return []
    return [_account_payload(item) for item in items]


async def switch_account(account_id: int) -> dict[str, Any]:
    """切换全局默认账户；跨交易所时同时切换默认交易所。"""
    item = await _exchange_repository().switch_account(account_id)
    return _account_payload(item)
