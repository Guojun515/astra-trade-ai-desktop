"""风控仓储。"""

from __future__ import annotations

import json
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.infra.db import BaseRepository
from astra_trade.backend.modules.trading.models.entity import (
    RiskConfigRow,
    RiskRecord,
    RiskSymbolOverride,
)
from astra_trade.common.domain.risk import (
    ProtectionSource,
    ProtectionStatus,
    RiskConfig,
    RiskRecordType,
    StopProtection,
    TakeProfitMode,
)
from astra_trade.common.utils.ids import new_id
from astra_trade.common.utils.money import to_decimal
from astra_trade.common.utils.time import utc_now_ms

# 币种覆盖允许的字段；其他字段（开关、杠杆）只能账户级。
OVERRIDE_FIELDS: tuple[str, ...] = (
    "max_position_amount",
    "atr_timeframe",
    "atr_period",
    "atr_multiplier",
    "take_profit_mode",
    "take_profit",
)
_DECIMAL_OVERRIDE_FIELDS = (
    "max_position_amount",
    "atr_multiplier",
    "take_profit",
)


def _to_config(row: RiskConfigRow) -> RiskConfig:
    """把 ORM 行转换为风控配置。"""
    take_profit_mode = TakeProfitMode(row.take_profit_mode)
    if take_profit_mode is TakeProfitMode.NONE:
        # 兼容旧版本持久化配置；新版本风控管理不再提供不启用止盈。
        take_profit_mode = TakeProfitMode.AGENT
    return RiskConfig(
        max_leverage=row.max_leverage,
        max_position_amount=row.max_position_amount,
        max_total_position_amount=row.max_total_position_amount,
        stop_loss_enabled=row.stop_loss_enabled,
        atr_timeframe=row.atr_timeframe,
        atr_period=row.atr_period,
        atr_multiplier=row.atr_multiplier,
        take_profit_mode=take_profit_mode,
        take_profit=row.take_profit,
        enable_trading=row.enable_trading,
        global_stop=row.global_stop,
        reverse_probe_enabled=bool(row.reverse_probe_enabled),
        reverse_min_confidence=(
            to_decimal(row.reverse_min_confidence)
            if row.reverse_min_confidence is not None
            else Decimal("0.6")
        ),
        reverse_cooldown_seconds=int(row.reverse_cooldown_seconds or 0),
        trailing_stop_enabled=(
            True if row.trailing_stop_enabled is None else bool(row.trailing_stop_enabled)
        ),
        breakeven_trigger_atr=(
            to_decimal(row.breakeven_trigger_atr)
            if row.breakeven_trigger_atr is not None
            else Decimal("1.0")
        ),
        breakeven_fee_buffer=(
            to_decimal(row.breakeven_fee_buffer)
            if row.breakeven_fee_buffer is not None
            else Decimal("0.001")
        ),
        trailing_stop_atr=(
            to_decimal(row.trailing_stop_atr)
            if row.trailing_stop_atr is not None
            else Decimal("1.0")
        ),
        take_profit_atr_multiplier=(
            to_decimal(row.take_profit_atr_multiplier)
            if row.take_profit_atr_multiplier is not None
            else None
        ),
    )


def _to_protection(row: RiskRecord) -> StopProtection | None:
    """把保护记录转换为领域对象。"""
    if row.record_type != RiskRecordType.PROTECTION.value:
        return None
    try:
        payload = json.loads(row.payload_json or "{}")
    except json.JSONDecodeError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    raw_t2 = payload.get("target2_price")
    raw_init_stop = payload.get("initial_stop_loss_price")
    raw_excursion = payload.get("excursion")
    raw_trail_enabled = payload.get("trailing_stop_enabled")
    raw_be_trigger = payload.get("breakeven_trigger_atr")
    raw_be_buffer = payload.get("breakeven_fee_buffer")
    raw_trail_atr = payload.get("trailing_stop_atr")
    return StopProtection(
        protection_id=row.record_id,
        strategy_id=row.strategy_id or "",
        symbol=row.symbol,
        position_side=row.position_side,
        entry_price=row.entry_price,
        atr=row.atr_value,
        atr_timeframe=row.atr_timeframe,
        atr_period=row.atr_period,
        atr_multiplier=row.atr_multiplier,
        stop_loss_price=row.stop_loss_price,
        take_profit_price=row.take_profit_price,
        target2_price=to_decimal(raw_t2) if raw_t2 is not None else None,
        t1_triggered=bool(payload.get("t1_triggered", False)),
        partial_ratio=(
            to_decimal(payload["partial_ratio"])
            if payload.get("partial_ratio") is not None
            else Decimal("0.5")
        ),
        min_volume=(
            to_decimal(payload["min_volume"])
            if payload.get("min_volume") is not None
            else Decimal("1")
        ),
        status=ProtectionStatus(row.status),
        source=ProtectionSource(row.source),
        note=row.reason,
        initial_stop_loss_price=to_decimal(raw_init_stop) if raw_init_stop is not None else None,
        excursion=dict(raw_excursion) if isinstance(raw_excursion, dict) else None,
        trailing_stop_enabled=(
            bool(raw_trail_enabled) if raw_trail_enabled is not None else None
        ),
        breakeven_trigger_atr=to_decimal(raw_be_trigger) if raw_be_trigger is not None else None,
        breakeven_fee_buffer=to_decimal(raw_be_buffer) if raw_be_buffer is not None else None,
        trailing_stop_atr=to_decimal(raw_trail_atr) if raw_trail_atr is not None else None,
    )


class RiskRepository(BaseRepository[RiskRecord]):
    """风控配置与记录仓储。"""

    model = RiskRecord

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        exchange_id: int = 0,
        account_id: int = 0,
    ) -> None:
        """绑定会话工厂、交易所与账户主键。"""
        super().__init__(session_factory)
        self._session_factory = session_factory
        self.exchange_id = exchange_id
        self.account_id = account_id

    async def get_config(self) -> RiskConfig:
        """读取风控配置；不存在时返回安全默认值。"""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(RiskConfigRow).where(
                    RiskConfigRow.exchange_id == self.exchange_id,
                    RiskConfigRow.account_id == self.account_id,
                )
            )
            return _to_config(row) if row is not None else RiskConfig()

    async def save_config(self, config: RiskConfig, *, updated_by: str = "system") -> RiskConfig:
        """保存风控配置并返回持久化后的值。"""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(RiskConfigRow).where(
                    RiskConfigRow.exchange_id == self.exchange_id,
                    RiskConfigRow.account_id == self.account_id,
                )
            )
            if row is None:
                row = RiskConfigRow(exchange_id=self.exchange_id, account_id=self.account_id)
                session.add(row)
            row.max_leverage = config.max_leverage
            row.max_position_amount = config.max_position_amount
            row.max_total_position_amount = config.max_total_position_amount
            row.stop_loss_enabled = config.stop_loss_enabled
            row.atr_timeframe = config.atr_timeframe
            row.atr_period = config.atr_period
            row.atr_multiplier = config.atr_multiplier
            row.take_profit_mode = config.take_profit_mode.value
            row.take_profit = config.take_profit
            row.enable_trading = config.enable_trading
            row.global_stop = config.global_stop
            row.reverse_probe_enabled = config.reverse_probe_enabled
            row.reverse_min_confidence = config.reverse_min_confidence
            row.reverse_cooldown_seconds = config.reverse_cooldown_seconds
            row.trailing_stop_enabled = config.trailing_stop_enabled
            row.breakeven_trigger_atr = config.breakeven_trigger_atr
            row.breakeven_fee_buffer = config.breakeven_fee_buffer
            row.trailing_stop_atr = config.trailing_stop_atr
            row.take_profit_atr_multiplier = config.take_profit_atr_multiplier
            row.updated_by = updated_by
            row.updated_at_ms = utc_now_ms()
            await session.commit()
            return _to_config(row)

    async def get_config_for(self, symbol: str) -> RiskConfig:
        """读取按币种合并后的风控配置；没有覆盖时返回账户默认。"""
        config = await self.get_config()
        row = await self._override_row(symbol)
        if row is None:
            return config
        return _merge_override(config, row)

    async def list_overrides(self) -> list[dict[str, Any]]:
        """列出账户下全部币种覆盖（含未设置字段的空值）。"""
        async with self._session_factory() as session:
            rows = await session.scalars(
                select(RiskSymbolOverride)
                .where(
                    RiskSymbolOverride.exchange_id == self.exchange_id,
                    RiskSymbolOverride.account_id == self.account_id,
                )
                .order_by(RiskSymbolOverride.symbol)
            )
            return [_override_payload(row) for row in rows]

    async def overrides_map(self) -> dict[str, dict[str, Any]]:
        """返回 ``{symbol: 已设置字段}``，供 Agent 与向导预览。"""
        result: dict[str, dict[str, Any]] = {}
        for item in await self.list_overrides():
            fields = {key: item[key] for key in OVERRIDE_FIELDS if item.get(key) is not None}
            if fields:
                result[str(item["symbol"])] = fields
        return result

    async def save_override(self, symbol: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        """保存币种覆盖；全部字段为空时删除该覆盖（回到继承）。

        Raises:
            ValueError: 交易对为空。
            RiskConfigError: 合并后的配置非法（如单策略最大名义仓位超过总名义额度）。
        """
        normalized = str(symbol or "").strip().upper()
        if not normalized:
            raise ValueError("symbol 不能为空")
        fields = _normalize_override(payload)
        merged = _merge_fields(await self.get_config(), fields)
        now_ms = utc_now_ms()
        async with self._session_factory() as session:
            row = await session.scalar(
                select(RiskSymbolOverride).where(
                    RiskSymbolOverride.exchange_id == self.exchange_id,
                    RiskSymbolOverride.account_id == self.account_id,
                    RiskSymbolOverride.symbol == normalized,
                )
            )
            if all(fields[key] is None for key in OVERRIDE_FIELDS):
                if row is not None:
                    await session.delete(row)
                    await session.commit()
                return {"symbol": normalized, "override": {}, "effective": merged.to_dict()}
            if row is None:
                row = RiskSymbolOverride(
                    exchange_id=self.exchange_id,
                    account_id=self.account_id,
                    symbol=normalized,
                    created_at_ms=now_ms,
                )
                session.add(row)
            for key in OVERRIDE_FIELDS:
                setattr(row, key, fields[key])
            row.updated_at_ms = now_ms
            await session.commit()
        return {
            "symbol": normalized,
            "override": {key: fields[key] for key in OVERRIDE_FIELDS if fields[key] is not None},
            "effective": merged.to_dict(),
        }

    async def delete_override(self, symbol: str) -> bool:
        """删除币种覆盖，返回是否存在并删除。"""
        normalized = str(symbol or "").strip().upper()
        async with self._session_factory() as session:
            row = await session.scalar(
                select(RiskSymbolOverride).where(
                    RiskSymbolOverride.exchange_id == self.exchange_id,
                    RiskSymbolOverride.account_id == self.account_id,
                    RiskSymbolOverride.symbol == normalized,
                )
            )
            if row is None:
                return False
            await session.delete(row)
            await session.commit()
            return True

    async def _override_row(self, symbol: str) -> RiskSymbolOverride | None:
        """读取单个币种覆盖行。"""
        normalized = str(symbol or "").strip().upper()
        if not normalized:
            return None
        async with self._session_factory() as session:
            return await session.scalar(
                select(RiskSymbolOverride).where(
                    RiskSymbolOverride.exchange_id == self.exchange_id,
                    RiskSymbolOverride.account_id == self.account_id,
                    RiskSymbolOverride.symbol == normalized,
                )
            )

    async def add_record(
        self,
        record_type: RiskRecordType,
        *,
        status: str,
        strategy_id: str | None = None,
        symbol: str = "",
        position_side: str = "",
        reason: str = "",
        atr_timeframe: str = "",
        atr_period: int = 0,
        atr_multiplier: Decimal = Decimal("0"),
        atr_value: Decimal = Decimal("0"),
        entry_price: Decimal = Decimal("0"),
        stop_loss_price: Decimal = Decimal("0"),
        take_profit_price: Decimal | None = None,
        take_profit_mode: TakeProfitMode = TakeProfitMode.NONE,
        source: ProtectionSource = ProtectionSource.LOCAL,
        payload: Mapping[str, Any] | None = None,
        record_id: str | None = None,
        now_ms: int | None = None,
    ) -> str:
        """追加一条风控记录并返回记录 ID。"""
        timestamp = now_ms if now_ms is not None else utc_now_ms()
        resolved_id = record_id or new_id("risk")
        async with self._session_factory() as session:
            session.add(
                RiskRecord(
                    record_id=resolved_id,
                    exchange_id=self.exchange_id,
                    account_id=self.account_id,
                    record_type=record_type.value,
                    strategy_id=strategy_id,
                    symbol=symbol,
                    position_side=position_side,
                    status=status,
                    reason=reason,
                    atr_timeframe=atr_timeframe,
                    atr_period=atr_period,
                    atr_multiplier=atr_multiplier,
                    atr_value=atr_value,
                    entry_price=entry_price,
                    stop_loss_price=stop_loss_price,
                    take_profit_price=take_profit_price,
                    take_profit_mode=take_profit_mode.value,
                    source=source.value,
                    payload_json=json.dumps(payload or {}, ensure_ascii=False, default=str),
                    created_at_ms=timestamp,
                    updated_at_ms=timestamp,
                )
            )
            await session.commit()
        return resolved_id

    async def add_protection(self, protection: StopProtection) -> StopProtection:
        """持久化止损保护（含 T1/T2 分批止盈元数据）。"""
        payload: dict[str, Any] = {
            "t1_triggered": protection.t1_triggered,
            "partial_ratio": str(protection.partial_ratio),
            "min_volume": str(protection.min_volume),
            "initial_stop_loss_price": str(
                protection.initial_stop_loss_price
                if protection.initial_stop_loss_price is not None
                else protection.stop_loss_price
            ),
        }
        if protection.target2_price is not None:
            payload["target2_price"] = str(protection.target2_price)
        if protection.trailing_stop_enabled is not None:
            payload["trailing_stop_enabled"] = bool(protection.trailing_stop_enabled)
        if protection.breakeven_trigger_atr is not None:
            payload["breakeven_trigger_atr"] = str(protection.breakeven_trigger_atr)
        if protection.breakeven_fee_buffer is not None:
            payload["breakeven_fee_buffer"] = str(protection.breakeven_fee_buffer)
        if protection.trailing_stop_atr is not None:
            payload["trailing_stop_atr"] = str(protection.trailing_stop_atr)
        await self.add_record(
            RiskRecordType.PROTECTION,
            record_id=protection.protection_id,
            status=protection.status.value,
            strategy_id=protection.strategy_id,
            symbol=protection.symbol,
            position_side=protection.position_side,
            reason=protection.note,
            atr_timeframe=protection.atr_timeframe,
            atr_period=protection.atr_period,
            atr_multiplier=protection.atr_multiplier,
            atr_value=protection.atr,
            entry_price=protection.entry_price,
            stop_loss_price=protection.stop_loss_price,
            take_profit_price=protection.take_profit_price,
            source=protection.source,
            payload=payload,
        )
        return protection

    async def update_record_status(
        self,
        record_id: str,
        status: ProtectionStatus | str,
        *,
        reason: str | None = None,
        stop_loss_price: Decimal | None = None,
        take_profit_price: Decimal | None = None,
        update_take_profit: bool = False,
        payload_updates: Mapping[str, Any] | None = None,
    ) -> None:
        """更新风控记录状态、止损/止盈价与扩展元数据。"""
        async with self._session_factory() as session:
            row = await session.scalar(select(RiskRecord).where(RiskRecord.record_id == record_id))
            if row is None:
                raise KeyError(f"风控记录不存在: {record_id}")
            row.status = status.value if isinstance(status, ProtectionStatus) else status
            if reason is not None:
                row.reason = reason
            if stop_loss_price is not None:
                row.stop_loss_price = stop_loss_price
            if update_take_profit:
                row.take_profit_price = take_profit_price
            if payload_updates:
                try:
                    existing = json.loads(row.payload_json or "{}")
                except json.JSONDecodeError:
                    existing = {}
                if not isinstance(existing, dict):
                    existing = {}
                existing.update(dict(payload_updates))
                row.payload_json = json.dumps(existing, ensure_ascii=False, default=str)
            row.updated_at_ms = utc_now_ms()
            await session.commit()

    async def get_record(self, record_id: str) -> dict[str, Any] | None:
        """读取单条风控记录。"""
        async with self._session_factory() as session:
            row = await session.scalar(select(RiskRecord).where(RiskRecord.record_id == record_id))
            return _record_dict(row) if row is not None else None

    async def list_records(
        self,
        *,
        strategy_id: str | None = None,
        record_type: RiskRecordType | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """按时间倒序列出风控记录。"""
        async with self._session_factory() as session:
            statement = select(RiskRecord).where(
                RiskRecord.exchange_id == self.exchange_id,
                RiskRecord.account_id == self.account_id,
            )
            if strategy_id is not None:
                statement = statement.where(RiskRecord.strategy_id == strategy_id)
            if record_type is not None:
                statement = statement.where(RiskRecord.record_type == record_type.value)
            rows = await session.scalars(
                statement.order_by(RiskRecord.created_at_ms.desc()).limit(limit)
            )
            return [_record_dict(row) for row in rows]

    async def active_protections(self) -> list[StopProtection]:
        """读取所有待生效/生效中的止损保护。

        同一策略、交易对、方向只保留最新一条记录，便于重启恢复。
        """
        async with self._session_factory() as session:
            rows = await session.scalars(
                select(RiskRecord)
                .where(
                    RiskRecord.exchange_id == self.exchange_id,
                    RiskRecord.account_id == self.account_id,
                    RiskRecord.record_type == RiskRecordType.PROTECTION.value,
                    RiskRecord.status.in_(
                        [ProtectionStatus.PENDING.value, ProtectionStatus.ACTIVE.value]
                    ),
                )
                .order_by(RiskRecord.created_at_ms.desc())
            )
            seen: set[tuple[str, str, str]] = set()
            result: list[StopProtection] = []
            for row in rows:
                key = (row.strategy_id or "", row.symbol, row.position_side)
                if key in seen:
                    continue
                seen.add(key)
                item = _to_protection(row)
                if item is not None:
                    result.append(item)
            return result

    async def latest_protection(self, strategy_id: str) -> StopProtection | None:
        """读取策略最近一条止损保护。"""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(RiskRecord)
                .where(
                    RiskRecord.exchange_id == self.exchange_id,
                    RiskRecord.account_id == self.account_id,
                    RiskRecord.strategy_id == strategy_id,
                    RiskRecord.record_type == RiskRecordType.PROTECTION.value,
                )
                .order_by(RiskRecord.created_at_ms.desc())
                .limit(1)
            )
            return _to_protection(row) if row is not None else None


def _dec_text(value: Decimal | None) -> str | None:
    """把 Decimal 序列化为普通十进制文本；消除 ``0E-18`` 这类量化噪声。

    DECIMAL 列读回时被 quantize 到固定小数位，零值会序列化成 ``0E-18``，
    直接进审计视图与 AI 上下文会误导阅读；归一化后 0 → "0"，
    尾零也一并去掉（如 "45680.000000000000000000" → "45680"）。
    """
    if value is None:
        return None
    return format(value.normalize(), "f")


def _record_dict(row: RiskRecord) -> dict[str, Any]:
    """把风控记录转换为字典。"""
    return {
        "record_id": row.record_id,
        "exchange_id": row.exchange_id,
        "account_id": row.account_id,
        "record_type": row.record_type,
        "strategy_id": row.strategy_id,
        "symbol": row.symbol,
        "position_side": row.position_side,
        "status": row.status,
        "reason": row.reason,
        "atr_timeframe": row.atr_timeframe,
        "atr_period": row.atr_period,
        "atr_multiplier": _dec_text(row.atr_multiplier),
        "atr_value": _dec_text(row.atr_value),
        "entry_price": _dec_text(row.entry_price),
        "stop_loss_price": _dec_text(row.stop_loss_price),
        "take_profit_price": _dec_text(row.take_profit_price),
        "take_profit_mode": row.take_profit_mode,
        "source": row.source,
        "payload": json.loads(row.payload_json),
        "created_at_ms": row.created_at_ms,
        "updated_at_ms": row.updated_at_ms,
    }


def _normalize_override(payload: Mapping[str, Any]) -> dict[str, Any]:
    """把外部覆盖参数收敛为可存储字段；空值表示继承。"""
    fields: dict[str, Any] = {key: None for key in OVERRIDE_FIELDS}
    for key in OVERRIDE_FIELDS:
        if key not in payload:
            continue
        value = payload[key]
        if value is None or (isinstance(value, str) and not value.strip()):
            fields[key] = None
        elif key in _DECIMAL_OVERRIDE_FIELDS:
            fields[key] = to_decimal(value)
        elif key == "atr_period":
            fields[key] = int(value)
        elif key == "atr_timeframe":
            # K 线周期是小写标识（15m/1h/4h），大写化会被校验拒绝。
            fields[key] = str(value).strip().lower()
        else:
            fields[key] = str(value).strip().upper()
    return fields


def _merge_fields(config: RiskConfig, fields: Mapping[str, Any]) -> RiskConfig:
    """把非空覆盖字段合入配置，并校验合并结果。"""
    changes = {key: value for key, value in fields.items() if value is not None}
    return config.with_changes(**changes) if changes else config


def _merge_override(config: RiskConfig, row: RiskSymbolOverride) -> RiskConfig:
    """把覆盖行合入账户默认配置。"""
    return _merge_fields(config, {key: getattr(row, key) for key in OVERRIDE_FIELDS})


def _override_payload(row: RiskSymbolOverride) -> dict[str, Any]:
    """序列化覆盖行；数值转字符串便于 JSON。"""
    payload: dict[str, Any] = {"symbol": row.symbol, "updated_at_ms": row.updated_at_ms}
    for key in OVERRIDE_FIELDS:
        value = getattr(row, key)
        if isinstance(value, Decimal):
            value = str(value)
        payload[key] = value
    return payload


__all__ = ["OVERRIDE_FIELDS", "RiskRepository"]
