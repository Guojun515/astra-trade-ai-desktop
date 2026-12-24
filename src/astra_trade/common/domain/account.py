"""交易所对接与账户配置 DTO。"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from astra_trade.common.utils.symbols import DEFAULT_EXCHANGE_SYMBOLS


@dataclass(frozen=True, slots=True)
class ExchangeConfig:
    """一个交易所对接（一个 UID 及其 API 凭证与限频参数）。"""

    exchange_code: str
    exchange_no: str
    id: int = 0
    exchange_name: str = ""
    rest_host: str = ""
    ws_public_url: str = ""
    ws_private_url: str = ""
    request_timeout_seconds: float = 10.0
    rate_limit_enabled: bool = True
    read_rate_limit: int = 72
    trade_rate_limit: int = 72
    public_rate_limit: int = 240
    rate_limit_period_seconds: float = 3.0
    max_retries: int = 2
    retry_backoff_seconds: float = 0.5
    enabled: bool = True
    is_default: bool = False
    demo: bool = False
    extra: dict[str, Any] = field(default_factory=dict)
    api_key: str = ""
    api_secret: str = ""
    api_key_hint: str = ""
    symbols: tuple[str, ...] = DEFAULT_EXCHANGE_SYMBOLS

    @property
    def display_name(self) -> str:
        """展示名称；未填写时回退到编码与编号。"""
        return self.exchange_name or f"{self.exchange_code.upper()} {self.exchange_no}"

    @property
    def has_credentials(self) -> bool:
        """是否配置了完整凭证。"""
        return bool(self.api_key and self.api_secret)


@dataclass(frozen=True, slots=True)
class ExchangeAccountConfig:
    """交易所下的一个资金账户。"""

    exchange: ExchangeConfig
    id: int = 0
    account_code: str = ""
    account_name: str = ""
    account_type: str = "futures"
    margin_mode: str = "cross"
    position_mode: str = "single_side"
    demo_balance: Decimal = Decimal("0")
    enabled: bool = True
    trading_enabled: bool = False
    is_default: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def demo(self) -> bool:
        """是否模拟账户：模拟标记属于交易所对接层，账户继承。"""
        return self.exchange.demo

    @property
    def exchange_id(self) -> int:
        """所属交易所对接主键。"""
        return self.exchange.id

    @property
    def account_id(self) -> int:
        """账户主键。"""
        return self.id

    @property
    def key(self) -> str:
        """账户唯一键。"""
        return f"{self.exchange.exchange_no}:{self.account_code}"

    @property
    def display_name(self) -> str:
        """展示名称；未填写时回退到账户编码。"""
        return self.account_name or self.account_code

    @property
    def has_credentials(self) -> bool:
        """凭证属于交易所对接层，账户只做透传。"""
        return self.exchange.has_credentials


__all__ = ["ExchangeAccountConfig", "ExchangeConfig"]
