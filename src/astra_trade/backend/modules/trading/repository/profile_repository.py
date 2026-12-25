"""统一交易方案（Trading Profile）仓储：内置默认自动填充，支持编辑内置/自定义方案。"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.modules.trading.common import (
    DEFAULT_TRADING_PROFILES,
    default_profile_for_cycle,
    default_profile_for_id,
    sanitize_risk_params,
    sanitize_setup_params,
)
from astra_trade.backend.modules.trading.models.entity import TradingProfileRow
from astra_trade.common.utils.ids import new_id
from astra_trade.common.utils.time import utc_now_ms


def _loads_dict(raw: str | None) -> dict[str, Any]:
    try:
        parsed = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}
    return dict(parsed) if isinstance(parsed, dict) else {}


def _to_dict(row: TradingProfileRow) -> dict[str, Any]:
    raw_setup = _loads_dict(row.setup_params_json)
    raw_risk = _loads_dict(row.risk_params_json)
    fallback = default_profile_for_id(row.profile_id) or default_profile_for_cycle(
        str(raw_setup.get("scan_profile") or "swing")
    )
    return {
        "profile_id": row.profile_id,
        "name": row.name,
        "description": row.description,
        "is_builtin": bool(row.is_builtin),
        "sort_order": int(row.sort_order),
        "setup_params": sanitize_setup_params(raw_setup, fallback=fallback["setup_params"]),
        "risk_params": sanitize_risk_params(raw_risk, fallback=fallback["risk_params"]),
        "created_at_ms": row.created_at_ms,
        "updated_at_ms": row.updated_at_ms,
    }


class TradingProfileRepository:
    """交易方案 CRUD 与默认内置预设幂等填充。"""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """绑定异步会话工厂。"""
        self._session_factory = session_factory

    async def ensure_defaults(self) -> int:
        """幂等补齐缺失的内置周期方案；绝不覆盖用户已修改过的配置。"""
        now_ms = utc_now_ms()
        inserted = 0
        async with self._session_factory() as session:
            existing_ids = set(
                await session.scalars(select(TradingProfileRow.profile_id))
            )
            for item in DEFAULT_TRADING_PROFILES:
                pid = str(item["profile_id"])
                if pid in existing_ids:
                    continue
                session.add(
                    TradingProfileRow(
                        profile_id=pid,
                        name=str(item["name"]),
                        description=str(item.get("description") or ""),
                        is_builtin=True,
                        sort_order=int(item.get("sort_order") or 10),
                        setup_params_json=json.dumps(item["setup_params"], ensure_ascii=False),
                        risk_params_json=json.dumps(item["risk_params"], ensure_ascii=False),
                        created_at_ms=now_ms,
                        updated_at_ms=now_ms,
                    )
                )
                inserted += 1
            if inserted:
                await session.commit()
        return inserted

    async def list_profiles(self) -> list[dict[str, Any]]:
        """按排序列出全部交易方案（先确保默认周期方案存在）。"""
        await self.ensure_defaults()
        async with self._session_factory() as session:
            rows = await session.scalars(
                select(TradingProfileRow).order_by(
                    TradingProfileRow.sort_order.asc(),
                    TradingProfileRow.created_at_ms.asc(),
                )
            )
            return [_to_dict(row) for row in rows]

    async def get_profile(self, profile_id: str) -> dict[str, Any] | None:
        """按 ID 读取单个方案。"""
        await self.ensure_defaults()
        async with self._session_factory() as session:
            row = await session.scalar(
                select(TradingProfileRow).where(TradingProfileRow.profile_id == profile_id)
            )
            return _to_dict(row) if row is not None else None

    async def create_profile(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """创建自定义方案；未提供的风格参数自动按对应周期默认值补齐。"""
        await self.ensure_defaults()
        name = str(payload.get("name") or "").strip()
        if not name:
            raise ValueError("方案名称不能为空")
        if len(name) > 64:
            raise ValueError("方案名称不能超过 64 个字符")
        raw_setup = payload.get("setup_params")
        raw_risk = payload.get("risk_params")
        cycle = (
            str(raw_setup.get("scan_profile") or "swing")
            if isinstance(raw_setup, Mapping)
            else "swing"
        )
        fallback = default_profile_for_cycle(cycle)
        setup_params = sanitize_setup_params(
            raw_setup if isinstance(raw_setup, Mapping) else None,
            fallback=fallback["setup_params"],
        )
        risk_params = sanitize_risk_params(
            raw_risk if isinstance(raw_risk, Mapping) else None,
            fallback=fallback["risk_params"],
        )
        now_ms = utc_now_ms()
        async with self._session_factory() as session:
            dup = await session.scalar(
                select(TradingProfileRow).where(TradingProfileRow.name == name)
            )
            if dup is not None:
                raise ValueError(f"已存在同名方案: {name}")
            row = TradingProfileRow(
                profile_id=new_id("prof"),
                name=name,
                description=str(payload.get("description") or "").strip()[:256],
                is_builtin=False,
                sort_order=int(payload.get("sort_order") or 100),
                setup_params_json=json.dumps(setup_params, ensure_ascii=False),
                risk_params_json=json.dumps(risk_params, ensure_ascii=False),
                created_at_ms=now_ms,
                updated_at_ms=now_ms,
            )
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return _to_dict(row)

    async def update_profile(
        self,
        profile_id: str,
        payload: Mapping[str, Any],
    ) -> dict[str, Any]:
        """更新方案（内置与自定义方案均允许修改，修改后以修改值为准）。"""
        await self.ensure_defaults()
        async with self._session_factory() as session:
            row = await session.scalar(
                select(TradingProfileRow).where(TradingProfileRow.profile_id == profile_id)
            )
            if row is None:
                raise KeyError(f"交易方案不存在: {profile_id}")
            if "name" in payload and payload["name"] is not None:
                new_name = str(payload["name"]).strip()
                if not new_name:
                    raise ValueError("方案名称不能为空")
                if new_name != row.name:
                    dup = await session.scalar(
                        select(TradingProfileRow).where(TradingProfileRow.name == new_name)
                    )
                    if dup is not None:
                        raise ValueError(f"已存在同名方案: {new_name}")
                    row.name = new_name[:64]
            if "description" in payload and payload["description"] is not None:
                row.description = str(payload["description"]).strip()[:256]
            cur_setup = _loads_dict(row.setup_params_json)
            cur_risk = _loads_dict(row.risk_params_json)
            if isinstance(payload.get("setup_params"), Mapping):
                merged_setup = sanitize_setup_params(payload["setup_params"], fallback=cur_setup)
                row.setup_params_json = json.dumps(merged_setup, ensure_ascii=False)
            if isinstance(payload.get("risk_params"), Mapping):
                merged_risk = sanitize_risk_params(payload["risk_params"], fallback=cur_risk)
                row.risk_params_json = json.dumps(merged_risk, ensure_ascii=False)
            row.updated_at_ms = utc_now_ms()
            await session.commit()
            await session.refresh(row)
            return _to_dict(row)

    async def reset_builtin_profile(self, profile_id: str) -> dict[str, Any]:
        """将内置方案恢复为出厂默认值。"""
        default = default_profile_for_id(profile_id)
        if default is None:
            raise ValueError("仅内置方案支持恢复默认")
        await self.ensure_defaults()
        async with self._session_factory() as session:
            row = await session.scalar(
                select(TradingProfileRow).where(TradingProfileRow.profile_id == profile_id)
            )
            if row is None:
                raise KeyError(f"交易方案不存在: {profile_id}")
            row.name = str(default["name"])
            row.description = str(default["description"])
            row.setup_params_json = json.dumps(default["setup_params"], ensure_ascii=False)
            row.risk_params_json = json.dumps(default["risk_params"], ensure_ascii=False)
            row.updated_at_ms = utc_now_ms()
            await session.commit()
            await session.refresh(row)
            return _to_dict(row)

    async def delete_profile(self, profile_id: str) -> bool:
        """删除自定义方案（禁止删除内置方案）。"""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(TradingProfileRow).where(TradingProfileRow.profile_id == profile_id)
            )
            if row is None:
                return False
            if row.is_builtin:
                raise ValueError("内置方案不可删除，可修改参数或点击「恢复默认」")
            await session.delete(row)
            await session.commit()
            return True


__all__ = ["TradingProfileRepository"]
