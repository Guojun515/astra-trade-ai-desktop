"""跨进程通信的严格基础模型。

所有进程间命令/事件/HTTP 请求都应继承 ContractModel，
以统一开启：禁止未知字段、不可变对象、字段别名支持。
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class ContractModel(BaseModel):
    """跨进程契约的基类。

    配置说明：
    - extra="forbid"：拒绝未声明字段，避免协议悄悄漂移；
    - frozen=True：实例不可变，防止消息被中途篡改；
    - populate_by_name=True：允许用字段名或别名填充。
    """

    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)


class RequestEnvelope(ContractModel):
    """所有跨进程命令都必须携带的请求信封字段。

    Attributes:
        request_id: 请求唯一 ID，用于全链路追踪。
        idempotency_key: 幂等键；交易类请求必须提供，
            重复键只能生效一次。
    """

    request_id: str
    idempotency_key: str | None = None
