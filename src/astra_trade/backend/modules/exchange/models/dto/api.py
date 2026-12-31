"""交易所模块 HTTP API 请求与响应 DTO。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ExchangeStatusDTO(BaseModel):
    """默认交易所连接配置摘要（不含密钥）。"""

    model_config = ConfigDict(extra="allow")

    exchange_id: int | None = None
    account_id: int | None = None
    exchange_code: str = ""


class ExchangeTestResponse(BaseModel):
    """交易所连接测试结果。"""

    model_config = ConfigDict(extra="allow")


class ExchangeDTO(BaseModel):
    """交易所对接配置视图（不返回明文凭证）。"""

    model_config = ConfigDict(extra="allow")

    exchange_id: int | None = None
    exchange_code: str = ""
    exchange_name: str = ""
    enabled: bool = True
    is_default: bool = False


class ExchangeWriteRequest(BaseModel):
    """创建或更新交易所对接请求体。"""

    model_config = ConfigDict(extra="allow")

    exchange_id: int | None = None
    exchange_code: str | None = None
    exchange_name: str | None = None
    rest_host: str | None = None
    ws_public_url: str | None = None
    ws_private_url: str | None = None
    request_timeout_seconds: float | None = None
    enabled: bool | None = None
    is_default: bool | None = None


class ExchangeAccountDTO(BaseModel):
    """交易所账户视图。"""

    model_config = ConfigDict(extra="allow")

    account_id: int | None = None
    exchange_id: int | None = None
    account_code: str = ""
    account_name: str = ""
    account_type: str = ""
    enabled: bool = True
    is_default: bool = False


class ExchangeAccountWriteRequest(BaseModel):
    """创建或更新交易所账户请求体。"""

    model_config = ConfigDict(extra="allow")

    account_id: int | None = None
    exchange_id: int | None = None
    account_code: str | None = None
    account_name: str | None = None
    account_type: str | None = None
    margin_mode: str | None = None
    position_mode: str | None = None
    demo: bool | None = None
    enabled: bool | None = None
    is_default: bool | None = None


class DemoDepositRequest(BaseModel):
    """模拟账户资金充值/划出请求体。"""

    model_config = ConfigDict(extra="allow")

    amount: float | str | None = None
    currency: str | None = None
    note: str | None = None


class DemoDepositResponse(BaseModel):
    """模拟账户资金充值/划出结果。"""

    model_config = ConfigDict(extra="allow")


class CashFlowDTO(BaseModel):
    """账户资金流水条目。"""

    model_config = ConfigDict(extra="allow")


class AccountSwitchRequest(BaseModel):
    """切换全局默认账户请求体。"""

    model_config = ConfigDict(extra="ignore")

    account_id: int = Field(..., gt=0)


class AccountSwitchResponse(BaseModel):
    """切换默认账户响应。"""

    model_config = ConfigDict(extra="allow")


class LeverageSnapshotDTO(BaseModel):
    """账户-合约杠杆配置与同步响应。"""

    model_config = ConfigDict(extra="allow")


class LeverageWriteRequest(BaseModel):
    """保存或同步杠杆配置请求体。"""

    model_config = ConfigDict(extra="allow")

    items: list[dict[str, Any]] | None = None
    symbol: str | None = None
    leverage: int | float | str | None = None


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
