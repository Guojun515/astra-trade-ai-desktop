"""账户级入场闸门独立配置仓储（``gate_config``）。"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.infra.db import BaseRepository
from astra_trade.backend.modules.agent.models.entity import GateConfigRow
from astra_trade.backend.modules.market.service import (
    GATE_RULE_SPECS,
    default_gate_params,
    get_gate_spec,
)
from astra_trade.common.utils.time import utc_now_ms


def _row_to_dict(row: GateConfigRow) -> dict[str, Any]:
    """将 ``GateConfigRow`` ORM 行转换为配置字典。"""
    try:
        params = json.loads(row.params_json or "{}")
    except ValueError:
        params = {}
    if not isinstance(params, dict):
        params = {}
    return {
        "exchange_id": row.exchange_id,
        "account_id": row.account_id,
        "gate_code": row.gate_code,
        "priority_order": row.priority_order,
        "enabled": bool(row.enabled),
        "params": params,
        "updated_at_ms": row.updated_at_ms,
    }


class GateRepository(BaseRepository[GateConfigRow]):
    """账户级入场闸门独立配置异步仓储。"""

    model = GateConfigRow

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """绑定异步会话工厂。"""
        super().__init__(session_factory)
        self._session_factory = session_factory

    async def list_for_account(
        self,
        *,
        exchange_id: int = 0,
        account_id: int = 0,
    ) -> list[dict[str, Any]]:
        """按 ``priority_order`` 升序返回指定账户的全部闸门配置。"""

        async def _op(session: AsyncSession) -> list[dict[str, Any]]:
            rows = (
                await session.scalars(
                    select(GateConfigRow)
                    .where(
                        GateConfigRow.exchange_id == int(exchange_id),
                        GateConfigRow.account_id == int(account_id),
                    )
                    .order_by(GateConfigRow.priority_order.asc(), GateConfigRow.gate_code.asc())
                )
            ).all()
            return [_row_to_dict(row) for row in rows]

        return await self._read(_op)

    async def get_for_account(
        self,
        gate_code: str,
        *,
        exchange_id: int = 0,
        account_id: int = 0,
    ) -> dict[str, Any] | None:
        """读取指定账户下的单条闸门配置；不存在返回 ``None``。"""
        code = str(gate_code or "").strip().upper()

        async def _op(session: AsyncSession) -> dict[str, Any] | None:
            row = await session.scalar(
                select(GateConfigRow).where(
                    GateConfigRow.exchange_id == int(exchange_id),
                    GateConfigRow.account_id == int(account_id),
                    GateConfigRow.gate_code == code,
                )
            )
            return _row_to_dict(row) if row is not None else None

        return await self._read(_op)

    async def ensure_defaults(
        self,
        *,
        exchange_id: int = 0,
        account_id: int = 0,
    ) -> int:
        """为指定账户幂等补齐缺失的闸门默认行（返回新增行数）。"""
        now = utc_now_ms()
        ex_id = int(exchange_id)
        acc_id = int(account_id)

        async def _op(session: AsyncSession) -> int:
            existing = set(
                (
                    await session.scalars(
                        select(GateConfigRow.gate_code).where(
                            GateConfigRow.exchange_id == ex_id,
                            GateConfigRow.account_id == acc_id,
                        )
                    )
                ).all()
            )
            added = 0
            for spec in GATE_RULE_SPECS:
                if spec.code in existing:
                    continue
                stmt = (
                    sqlite_insert(GateConfigRow)
                    .values(
                        exchange_id=ex_id,
                        account_id=acc_id,
                        gate_code=spec.code,
                        priority_order=spec.priority_order,
                        enabled=spec.default_enabled,
                        params_json=json.dumps(default_gate_params(spec.code), ensure_ascii=False),
                        updated_at_ms=now,
                    )
                    .on_conflict_do_nothing(
                        index_elements=[
                            GateConfigRow.exchange_id,
                            GateConfigRow.account_id,
                            GateConfigRow.gate_code,
                        ]
                    )
                )
                await session.execute(stmt)
                added += 1
            return added

        return await self._write(_op)

    async def upsert_gate(
        self,
        gate_code: str,
        *,
        exchange_id: int = 0,
        account_id: int = 0,
        enabled: bool | None = None,
        priority_order: int | None = None,
        params: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """写入或更新单条闸门配置并返回最新记录。"""
        spec = get_gate_spec(gate_code)
        now = utc_now_ms()
        ex_id = int(exchange_id)
        acc_id = int(account_id)

        async def _op(session: AsyncSession) -> dict[str, Any]:
            row = await session.scalar(
                select(GateConfigRow).where(
                    GateConfigRow.exchange_id == ex_id,
                    GateConfigRow.account_id == acc_id,
                    GateConfigRow.gate_code == spec.code,
                )
            )
            if row is None:
                final_params = (
                    dict(params) if params is not None else default_gate_params(spec.code)
                )
                row = GateConfigRow(
                    exchange_id=ex_id,
                    account_id=acc_id,
                    gate_code=spec.code,
                    priority_order=priority_order
                    if priority_order is not None
                    else spec.priority_order,
                    enabled=enabled if enabled is not None else spec.default_enabled,
                    params_json=json.dumps(final_params, ensure_ascii=False),
                    updated_at_ms=now,
                )
                session.add(row)
                await session.flush()
                return _row_to_dict(row)
            if enabled is not None:
                row.enabled = bool(enabled)
            if priority_order is not None:
                row.priority_order = int(priority_order)
            if params is not None:
                row.params_json = json.dumps(dict(params), ensure_ascii=False)
            row.updated_at_ms = now
            await session.flush()
            return _row_to_dict(row)

        return await self._write(_op)


__all__ = ["GateRepository"]
