"""交易所与连接配置管理服务。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from astra_trade.backend.modules.exchange.repository import ExchangeRepository
from astra_trade.common.config import Settings
from astra_trade.common.utils.symbols import DEFAULT_EXCHANGE_SYMBOLS


def _exchange_repository() -> ExchangeRepository:
    """延迟创建交易所与账户仓储。"""
    return ExchangeRepository.default()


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
