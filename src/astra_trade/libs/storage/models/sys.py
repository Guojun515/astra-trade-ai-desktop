"""系统级配置模型。

``sys_config`` 由 Supervisor 负责写入，用于保存非敏感的系统配置项。

Note:
    API Key/Secret 不允许明文存入本表，后续使用加密存储。
"""

from __future__ import annotations

from sqlalchemy import BigInteger, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from astra_trade.libs.common.time import utc_now_ms
from astra_trade.libs.storage.models.base import Base


class SysConfig(Base):
    """键值形式存储的系统配置。

    Attributes:
        id: 自增主键。
        key: 配置键，全局唯一。
        value: 配置值，统一以文本存储。
        description: 配置说明，可为空。
        created_at_ms: 创建时间（UTC Unix 毫秒）。
        updated_at_ms: 更新时间（UTC Unix 毫秒）。
    """

    __tablename__ = "sys_config"

    # 自增主键。
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # 配置键，全局唯一，便于按 key 查询。
    key: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    # 配置值，统一以文本存储，读取时按需转换类型。
    value: Mapped[str] = mapped_column(Text)
    # 配置说明，可为空。
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 创建时间：UTC Unix 毫秒。
    created_at_ms: Mapped[int] = mapped_column(BigInteger, default=utc_now_ms)
    # 更新时间：每次 ORM 更新时自动刷新。
    updated_at_ms: Mapped[int] = mapped_column(
        BigInteger,
        default=utc_now_ms,
        onupdate=utc_now_ms,
    )
