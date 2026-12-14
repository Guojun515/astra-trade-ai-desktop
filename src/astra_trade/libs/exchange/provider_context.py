"""交易所 Provider 上下文。"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.libs.common.config import Settings
from astra_trade.libs.domain.account import ExchangeAccountConfig


@dataclass(frozen=True, slots=True)
class ProviderContext:
    """构建交易所实现所需的依赖。"""

    settings: Settings
    config: ExchangeAccountConfig
    session_factory: async_sessionmaker[AsyncSession]


__all__ = ["ProviderContext"]
