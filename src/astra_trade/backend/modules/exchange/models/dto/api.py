"""交易所模块 HTTP API 请求与响应 DTO（全显式强类型字段）。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ExchangeStatusDTO(BaseModel):
    """默认交易所连接配置摘要（不含密钥）。"""

    model_config = ConfigDict(extra="ignore")

    exchange_id: int = 0
    account_id: int = 0
    exchange_code: str = "htx"
    exchange_no: str = ""
    account_code: str = ""
    account_type: str = "futures"
    rest_host: str = ""
    margin_mode: str = "cross"
    position_mode: str = "single_side"
    trading_enabled: bool = False
    demo: bool = False
    demo_balance: str = "0"
    configured: bool = False


class ExchangeTestResponse(BaseModel):
    """交易所连接测试结果。"""

    model_config = ConfigDict(extra="ignore")

    ok: bool = False
    currency: str | None = None
    equity: str | None = None
    available: str | None = None
    error: str | None = None
    result: Any = None


class ExchangeDTO(BaseModel):
    """交易所对接配置视图（不返回明文凭证）。"""

    model_config = ConfigDict(extra="ignore")

    exchange_id: int | None = None
    exchange_code: str = ""
    exchange_no: str = ""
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
    symbols: list[str] = Field(default_factory=list)
    has_credentials: bool = False
    api_key_hint: str = ""
    extra: dict[str, Any] = Field(default_factory=dict)


class ExchangeWriteRequest(BaseModel):
    """创建或更新交易所对接请求体。"""

    model_config = ConfigDict(extra="ignore")

    exchange_id: int | None = None
    exchange_code: str | None = None
    exchange_name: str | None = None
    rest_host: str | None = None
    ws_public_url: str | None = None
    ws_private_url: str | None = None
    request_timeout_seconds: float | None = None
    rate_limit_enabled: bool | None = None
    read_rate_limit: int | None = None
    trade_rate_limit: int | None = None
    public_rate_limit: int | None = None
    rate_limit_period_seconds: float | None = None
    max_retries: int | None = None
    retry_backoff_seconds: float | None = None
    enabled: bool | None = None
    is_default: bool | None = None
    demo: bool | None = None
    symbols: list[str] | None = None
    extra: dict[str, Any] | None = None
    api_key: str | None = None
    api_secret: str | None = None


class ExchangeAccountDTO(BaseModel):
    """交易所账户视图。"""

    model_config = ConfigDict(extra="ignore")

    account_id: int | None = None
    exchange_id: int | None = None
    account_code: str = ""
    account_name: str = ""
    account_type: str = ""
    margin_mode: str = "cross"
    position_mode: str = "single_side"
    demo: bool = False
    demo_balance: str = "0"
    enabled: bool = True
    trading_enabled: bool = False
    is_default: bool = False
    extra: dict[str, Any] = Field(default_factory=dict)
    exchange_code: str = ""
    exchange_no: str = ""
    exchange_name: str = ""
    exchange_enabled: bool = True
    exchange_is_default: bool = False
    symbols: list[str] = Field(default_factory=list)
    has_credentials: bool = False
    api_key_hint: str = ""


class ExchangeAccountWriteRequest(BaseModel):
    """创建或更新交易所账户请求体。"""

    model_config = ConfigDict(extra="ignore")

    account_id: int | None = None
    exchange_id: int | None = None
    account_code: str | None = None
    account_name: str | None = None
    account_type: str | None = None
    margin_mode: str | None = None
    position_mode: str | None = None
    demo: bool | None = None
    demo_balance: float | str | None = None
    enabled: bool | None = None
    trading_enabled: bool | None = None
    is_default: bool | None = None
    extra: dict[str, Any] | None = None


class DemoDepositRequest(BaseModel):
    """模拟账户资金充值/划出请求体。"""

    model_config = ConfigDict(extra="ignore")

    amount: float | str | None = None
    currency: str | None = None
    note: str | None = None


class DemoDepositResponse(ExchangeAccountDTO):
    """模拟账户资金充值/划出结果（返回最新账户视图）。"""


class CashFlowDTO(BaseModel):
    """账户资金流水条目。"""

    model_config = ConfigDict(extra="ignore")

    flow_id: int | None = None
    exchange_id: int = 0
    account_id: int = 0
    flow_type: str = ""
    amount: str = "0"
    balance_after: str = "0"
    currency: str = "USDT"
    remark: str = ""
    created_at_ms: int = 0


class AccountSwitchRequest(BaseModel):
    """切换全局默认账户请求体。"""

    model_config = ConfigDict(extra="ignore")

    account_id: int = Field(..., gt=0)


class AccountSwitchResponse(ExchangeAccountDTO):
    """切换默认账户响应（返回切换后的账户视图）。"""


class LeverageSnapshotDTO(BaseModel):
    """账户-合约杠杆配置与同步响应。"""

    model_config = ConfigDict(extra="ignore")

    account_id: int | None = None
    exchange_id: int | None = None
    margin_mode: str | None = None
    position_mode: str | None = None
    trading_enabled: bool | None = None
    items: list[dict[str, Any]] = Field(default_factory=list)
    rows: list[dict[str, Any]] | None = None


class LeverageWriteRequest(BaseModel):
    """保存或同步杠杆配置请求体。"""

    model_config = ConfigDict(extra="ignore")

    items: list[dict[str, Any]] | None = None
    symbol: str | None = None
    symbols: list[str] | None = None
    leverage: int | float | str | None = None
    force: bool | None = None


__all__ = [
    "AccountSwitchRequest",
    "AccountSwitchResponse",
    "CashFlowDTO",
    "DemoDepositRequest",
    "DemoDepositResponse",
    "ExchangeAccountDTO",
    "ExchangeAccountWriteRequest",
    "ExchangeDTO",
    "ExchangeStatusDTO",
    "ExchangeTestResponse",
    "ExchangeWriteRequest",
    "LeverageSnapshotDTO",
    "LeverageWriteRequest",
]
