"""交易所与账户配置辅助服务。"""

from __future__ import annotations

import builtins
from collections.abc import Awaitable, Callable, Mapping, Sequence
from decimal import Decimal
from typing import Any

from fastapi import HTTPException

from astra_trade.backend.modules.exchange.repository import ExchangeRepository, LeverageRepository
from astra_trade.common.config import Settings
from astra_trade.common.domain.account import ExchangeAccountConfig
from astra_trade.common.utils.symbols import DEFAULT_EXCHANGE_SYMBOLS


def _exchange_repository() -> ExchangeRepository:
    """延迟创建交易所与账户仓储。"""
    return ExchangeRepository.default()


async def account_key(account_id: int | None) -> str | None:
    """公开账户键解析入口（供其他模块服务层调用）。"""
    return await _account_key(account_id)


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


class LeverageConfigService:
    """账户 × 合约杠杆配置服务门面（跨模块只暴露服务，不直接暴露仓储类）。"""

    def __init__(self, repository: LeverageRepository) -> None:
        """绑定内部仓储。"""
        self._repository = repository

    @property
    def account_id(self) -> int:
        """当前账户主键。"""
        return self._repository.account_id

    async def list(self) -> builtins.list[dict[str, Any]]:
        """列出当前账户杠杆配置。"""
        return await self._repository.list()

    async def ensure(
        self,
        symbols: Sequence[str],
        *,
        margin_mode: str = "cross",
        position_side: str = "both",
    ) -> Any:
        """补齐缺失的合约杠杆行。"""
        return await self._repository.ensure(
            symbols,
            margin_mode=margin_mode,
            position_side=position_side,
        )

    async def save(self, items: Any) -> Any:
        """保存期望杠杆。"""
        return await self._repository.save(items)

    async def rate(self, symbol: str, *, fallback: int = 3) -> int:
        """读取某合约的期望杠杆。"""
        return await self._repository.rate(symbol, fallback=fallback)

    async def max_rate(self) -> int:
        """读取当前账户杠杆最大值。"""
        return await self._repository.max_rate()

    async def mark_sync(
        self,
        symbol: str,
        *,
        status: str,
        actual: int | None = None,
        message: str = "",
    ) -> None:
        """记录一次杠杆下发结果。"""
        await self._repository.mark_sync(
            symbol,
            status=status,
            actual=actual,
            message=message,
        )


def leverage_service_for(
    session_factory: Any,
    *,
    account_id: int = 0,
    exchange_id: int = 0,
) -> LeverageConfigService:
    """构造账户维度杠杆配置服务。"""
    return LeverageConfigService(
        LeverageRepository(
            session_factory,
            account_id=account_id,
            exchange_id=exchange_id,
        )
    )


def demo_balance_provider(
    session_factory: Any,
    account_id: int,
) -> Callable[[], Awaitable[Decimal]]:
    """构造读取模拟账户虚拟资金的回调。

    模拟交易适配器属于 ``adapters/`` 层，不得直接访问数据库；由本服务层读取
    账户配置并以回调形式注入。

    Args:
        session_factory: 主库会话工厂。
        account_id: 账户主键。

    Returns:
        异步返回当前虚拟资金的回调。
    """
    repository = ExchangeRepository(session_factory)

    async def _read() -> Decimal:
        account = await repository.get_account(account_id, include_secret=False)
        if account is None:
            return Decimal("0")
        return account.demo_balance

    return _read


async def _account_key(account_id: int | None) -> str | None:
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


def _worker_params(account: str | None, **extra: Any) -> dict[str, Any]:
    """构造转发给后台的查询参数；未指定账户时不附带 ``account``。"""
    params = dict(extra)
    if account:
        params["account"] = account
    return params


def _exchange_payload(item: Any) -> dict[str, Any]:
    """序列化交易所对接，不输出明文凭证。"""
    return {
        "exchange_id": item.id,
        "exchange_code": item.exchange_code,
        "exchange_no": item.exchange_no,
        "exchange_name": item.exchange_name,
        "rest_host": item.rest_host,
        "ws_public_url": item.ws_public_url,
        "ws_private_url": item.ws_private_url,
        "request_timeout_seconds": item.request_timeout_seconds,
        "rate_limit_enabled": item.rate_limit_enabled,
        "read_rate_limit": item.read_rate_limit,
        "trade_rate_limit": item.trade_rate_limit,
        "public_rate_limit": item.public_rate_limit,
        "rate_limit_period_seconds": item.rate_limit_period_seconds,
        "max_retries": item.max_retries,
        "retry_backoff_seconds": item.retry_backoff_seconds,
        "enabled": item.enabled,
        "is_default": item.is_default,
        "demo": item.demo,
        "symbols": list(getattr(item, "symbols", DEFAULT_EXCHANGE_SYMBOLS)),
        "has_credentials": bool(item.api_key_hint),
        "api_key_hint": item.api_key_hint,
        "extra": item.extra,
    }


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


async def get_exchange_status(settings: Settings) -> dict[str, Any]:
    """返回默认账户的交易所连接配置摘要，不包含任何密钥。"""
    try:
        default = await _exchange_repository().get_default_account(include_secret=False)
    except Exception:
        default = None
    if default is not None:
        return {
            "exchange_id": default.exchange_id,
            "account_id": default.account_id,
            "exchange_code": default.exchange.exchange_code,
            "exchange_no": default.exchange.exchange_no,
            "account_code": default.account_code,
            "account_type": default.account_type,
            "rest_host": default.exchange.rest_host or settings.htx_rest_host,
            "margin_mode": default.margin_mode,
            "position_mode": default.position_mode,
            "trading_enabled": default.trading_enabled,
            "demo": default.demo,
            "demo_balance": str(default.demo_balance),
            # 模拟交易所不需要 API 凭证，配置完整即视为可用。
            "configured": bool(default.exchange.api_key_hint) or default.demo,
        }
    return {
        "exchange_id": 0,
        "account_id": 0,
        "exchange_code": "htx",
        "exchange_no": "",
        "account_code": "",
        "account_type": "futures",
        "rest_host": settings.htx_rest_host,
        "margin_mode": settings.htx_margin_mode,
        "position_mode": settings.htx_position_mode,
        "trading_enabled": False,
        "demo": settings.htx_demo,
        "demo_balance": "0",
        "configured": False,
    }


async def list_exchanges() -> list[dict[str, Any]]:
    """列出交易所对接（不返回明文凭证）。"""
    repository = _exchange_repository()
    return [_exchange_payload(item) for item in await repository.list_exchanges()]


async def save_exchange(body: Mapping[str, Any]) -> dict[str, Any]:
    """创建或更新交易所对接。"""
    exchange_id = body.get("exchange_id")
    item = await _exchange_repository().save_exchange(
        exchange_id=int(exchange_id) if exchange_id else None,
        exchange_code=str(body.get("exchange_code") or "htx").lower(),
        exchange_name=str(body.get("exchange_name") or ""),
        rest_host=str(body.get("rest_host") or ""),
        ws_public_url=str(body.get("ws_public_url") or ""),
        ws_private_url=str(body.get("ws_private_url") or ""),
        request_timeout_seconds=float(body.get("request_timeout_seconds") or 10.0),
        rate_limit_enabled=bool(body.get("rate_limit_enabled", True)),
        read_rate_limit=int(body.get("read_rate_limit") or 72),
        trade_rate_limit=int(body.get("trade_rate_limit") or 72),
        public_rate_limit=int(body.get("public_rate_limit") or 240),
        rate_limit_period_seconds=float(body.get("rate_limit_period_seconds") or 3.0),
        max_retries=int(body.get("max_retries") or 2),
        retry_backoff_seconds=float(body.get("retry_backoff_seconds") or 0.5),
        enabled=bool(body.get("enabled", True)),
        is_default=bool(body.get("is_default", False)),
        demo=bool(body.get("demo", False)),
        symbols=body.get("symbols") if "symbols" in body else None,
        extra=body.get("extra") if isinstance(body.get("extra"), dict) else {},
        api_key=body.get("api_key"),
        api_secret=body.get("api_secret"),
    )
    return _exchange_payload(item)


async def set_default_exchange(exchange_id: int) -> dict[str, Any]:
    """设置默认交易所对接。"""
    item = await _exchange_repository().set_default_exchange(exchange_id)
    return _exchange_payload(item)


async def delete_exchange(exchange_id: int) -> None:
    """删除交易所对接及其下属账户与加密凭证。"""
    await _exchange_repository().delete_exchange(exchange_id)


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
