"""Exchange provider context."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.common.config import Settings
from astra_trade.trading.account.config import ExchangeAccountConfig


@dataclass(frozen=True, slots=True)
class ProviderContext:
    """Dependencies required to build an exchange implementation."""

    settings: Settings
    config: ExchangeAccountConfig
    session_factory: async_sessionmaker[AsyncSession]


__all__ = ["ProviderContext"]
