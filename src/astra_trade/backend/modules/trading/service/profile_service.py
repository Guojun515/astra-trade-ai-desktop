"""统一交易方案（Trading Profile）服务门面：供 API 与 Agent 对话工具复用。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from astra_trade.backend.infra.db import SessionFactory, get_sessionmaker
from astra_trade.backend.modules.trading.common import (
    FORBIDDEN_SAFETY_KEYS,
    matches_profile,
)
from astra_trade.backend.modules.trading.repository import TradingProfileRepository


def resolve_profile_session_factory(worker_runtime: Any | None = None) -> SessionFactory:
    """优先复用交易运行时的会话工厂，否则回退至进程级默认工厂。"""
    sf = getattr(worker_runtime, "_session_factory", None) if worker_runtime is not None else None
    return sf if sf is not None else get_sessionmaker()


async def list_trading_profiles(session_factory: SessionFactory) -> list[dict[str, Any]]:
    """列出全部交易方案（内置缺失自动填充默认）。"""
    return await TradingProfileRepository(session_factory).list_profiles()


async def get_trading_profile(
    session_factory: SessionFactory, profile_id: str
) -> dict[str, Any] | None:
    """按 ID 读取单个交易方案。"""
    return await TradingProfileRepository(session_factory).get_profile(profile_id)


async def create_trading_profile(
    session_factory: SessionFactory, payload: Mapping[str, Any]
) -> dict[str, Any]:
    """创建自定义交易方案。"""
    return await TradingProfileRepository(session_factory).create_profile(payload)


async def update_trading_profile(
    session_factory: SessionFactory, profile_id: str, payload: Mapping[str, Any]
) -> dict[str, Any]:
    """更新交易方案（内置与自定义均允许修改）。"""
    return await TradingProfileRepository(session_factory).update_profile(profile_id, payload)


async def reset_trading_profile(session_factory: SessionFactory, profile_id: str) -> dict[str, Any]:
    """恢复内置交易方案为出厂默认配置。"""
    return await TradingProfileRepository(session_factory).reset_builtin_profile(profile_id)


async def delete_trading_profile(session_factory: SessionFactory, profile_id: str) -> bool:
    """删除自定义交易方案。"""
    return await TradingProfileRepository(session_factory).delete_profile(profile_id)


__all__ = [
    "FORBIDDEN_SAFETY_KEYS",
    "create_trading_profile",
    "delete_trading_profile",
    "get_trading_profile",
    "list_trading_profiles",
    "matches_profile",
    "reset_trading_profile",
    "resolve_profile_session_factory",
    "update_trading_profile",
]
