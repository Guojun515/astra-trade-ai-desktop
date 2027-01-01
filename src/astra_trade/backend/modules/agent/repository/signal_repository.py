"""波段候选信号、事后走势追踪、扫盘配置与因子报告仓储。"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from sqlalchemy import bindparam, desc, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.infra.db import BaseRepository, upsert_rows
from astra_trade.backend.modules.agent.models.entity import (
    FactorReport,
    MarketSignal,
    SetupConfigRow,
    SignalOutcome,
)
from astra_trade.common.utils.money import clean_decimal
from astra_trade.common.utils.time import utc_now_ms


def _dec_str(value: Decimal | None) -> str | None:
    """将 Decimal 转为无尾随零的字符串，None 保持 None。"""
    if value is None:
        return None
    return str(clean_decimal(value))


_REJECT_CODE_LABELS: dict[str, str] = {
    "RISK_REJECTED": "交易风控预检拒绝（如止损宽度超限、名义上限或保证金不足）",
    "G5_STOP_WIDTH": "止损宽度超出允许范围（扫描/风控上限 2.0×ATR）",
    "SYMBOL_MISMATCH": "执行目标币种与信号不一致",
    "SIGNAL_EXPIRED": "超过信号有效期仍未成交，已自动过期",
    "START_FAILED": "策略创建或启动失败",
}


def _reject_meta(reject_code: str, gate: list[Any]) -> tuple[str, str]:
    """根据拒绝码与扫描闸门明细计算拒绝阶段与可读原因。"""
    code = str(reject_code or "").strip()
    if not code:
        return "", ""
    for chk in gate:
        if isinstance(chk, dict) and not chk.get("passed") and str(chk.get("code") or "") == code:
            return "scanner_gate", str(chk.get("message") or _REJECT_CODE_LABELS.get(code) or code)
    return "post_gate", _REJECT_CODE_LABELS.get(code, "后续风控/复核环节拦截")


def _signal_to_dict(row: MarketSignal) -> dict[str, Any]:
    """将 MarketSignal ORM 行转换为 JSON 友好字典。"""
    gate = json.loads(row.gate_json or "[]")
    reject_stage, reject_reason = _reject_meta(row.reject_code, gate)
    return {
        "signal_id": row.signal_id,
        "dedup_key": row.dedup_key,
        "exchange_id": row.exchange_id,
        "account_id": row.account_id,
        "symbol": row.symbol,
        "setup_type": row.setup_type,
        "direction": row.direction,
        "regime": row.regime,
        "score": row.score,
        "entry_low": _dec_str(row.entry_low),
        "entry_high": _dec_str(row.entry_high),
        "suggested_entry": _dec_str(row.suggested_entry),
        "stop_price": _dec_str(row.stop_price),
        "target1": _dec_str(row.target1),
        "target2": _dec_str(row.target2),
        "rr_t1": _dec_str(row.rr_t1),
        "status": row.status,
        "reject_code": row.reject_code,
        "reject_stage": reject_stage,
        "reject_reason": reject_reason,
        "reasons": json.loads(row.reasons_json or "[]"),
        "score_breakdown": json.loads(row.score_json or "{}"),
        "gate": gate,
        "features": json.loads(row.features_json or "{}"),
        "feature_set": json.loads(row.feature_set_json or "{}"),
        "execution_id": row.execution_id,
        "decision_id": row.decision_id,
        "strategy_id": row.strategy_id,
        "llm_confidence": _dec_str(row.llm_confidence),
        "size_factor": _dec_str(row.size_factor),
        "anchor_open_time_ms": row.anchor_open_time_ms,
        "created_at_ms": row.created_at_ms,
        "valid_until_ms": row.valid_until_ms,
        "updated_at_ms": row.updated_at_ms,
    }


def _config_to_dict(row: SetupConfigRow) -> dict[str, Any]:
    """将 SetupConfigRow 转换为业务配置字典。"""
    return {
        "exchange_id": row.exchange_id,
        "account_id": row.account_id,
        "mode": row.mode,
        "scan_profile": row.scan_profile,
        "trend_timeframe": row.trend_timeframe,
        "structure_timeframe": row.structure_timeframe,
        "trigger_timeframe": row.trigger_timeframe,
        "bar_close_delay_seconds": row.bar_close_delay_seconds,
        "enabled_setups": json.loads(row.enabled_setups_json or "[]"),
        "symbols": json.loads(row.symbols_json or "[]"),
        "min_score": row.min_score,
        "min_rr": float(row.min_rr) if row.min_rr is not None else 0.0,
        "fee_rate": float(row.fee_rate) if row.fee_rate is not None else 0.0,
        "signal_valid_bars": row.signal_valid_bars,
        "max_same_direction": row.max_same_direction,
        "gate_overrides": json.loads(row.gate_overrides_json or "{}"),
        "symbol_overrides": json.loads(row.symbol_overrides_json or "{}"),
        "updated_at_ms": row.updated_at_ms,
    }


class SignalRepository(BaseRepository[MarketSignal]):
    """波段信号、结果追踪、扫盘配置与因子报告的异步仓储。"""

    model = MarketSignal

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """绑定异步会话工厂。"""
        super().__init__(session_factory)
        self._session_factory = session_factory

    async def create_signal(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """落库一条候选或被拦截信号。"""
        now = utc_now_ms()
        row = MarketSignal(
            signal_id=str(payload["signal_id"]),
            dedup_key=str(payload["dedup_key"]),
            exchange_id=int(payload.get("exchange_id") or 0),
            account_id=int(payload.get("account_id") or 0),
            symbol=str(payload["symbol"]).strip().upper(),
            setup_type=str(payload["setup_type"]),
            direction=str(payload["direction"]),
            regime=str(payload["regime"]),
            score=int(payload.get("score") or 0),
            entry_low=Decimal(str(payload["entry_low"])),
            entry_high=Decimal(str(payload["entry_high"])),
            suggested_entry=Decimal(str(payload["suggested_entry"])),
            stop_price=Decimal(str(payload["stop_price"])),
            target1=Decimal(str(payload["target1"])),
            target2=(
                Decimal(str(payload["target2"])) if payload.get("target2") is not None else None
            ),
            rr_t1=Decimal(str(payload["rr_t1"])),
            status=str(payload.get("status") or "candidate"),
            reject_code=str(payload.get("reject_code") or ""),
            reasons_json=json.dumps(list(payload.get("reasons") or []), ensure_ascii=False),
            score_json=json.dumps(dict(payload.get("score_breakdown") or {}), ensure_ascii=False),
            gate_json=json.dumps(list(payload.get("gate") or []), ensure_ascii=False),
            features_json=json.dumps(
                dict(payload.get("features") or {}), ensure_ascii=False, default=str
            ),
            feature_set_json=json.dumps(dict(payload.get("feature_set") or {}), ensure_ascii=False),
            anchor_open_time_ms=int(payload.get("anchor_open_time_ms") or 0),
            created_at_ms=int(payload.get("created_at_ms") or now),
            valid_until_ms=int(payload.get("valid_until_ms") or 0),
            updated_at_ms=now,
        )
        async with self._session_factory() as session:
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return _signal_to_dict(row)

    async def get_signal(self, signal_id: str) -> dict[str, Any] | None:
        """按 ``signal_id`` 读取单条信号。"""
        async with self._session_factory() as session:
            row = await session.get(MarketSignal, signal_id)
            return _signal_to_dict(row) if row is not None else None

    async def exists_dedup_key(
        self,
        dedup_key: str,
        *,
        exchange_id: int = 0,
        account_id: int = 0,
    ) -> bool:
        """判断同账户是否已记录过相同去重键的信号。"""
        async with self._session_factory() as session:
            stmt = (
                select(MarketSignal.signal_id)
                .where(
                    MarketSignal.dedup_key == dedup_key,
                    MarketSignal.exchange_id == exchange_id,
                    MarketSignal.account_id == account_id,
                )
                .limit(1)
            )
            return (await session.scalar(stmt)) is not None

    async def transition_status(
        self,
        signal_id: str,
        *,
        new_status: str,
        expected_statuses: Sequence[str] | None = None,
        reject_code: str | None = None,
        execution_id: str | None = None,
        decision_id: str | None = None,
        strategy_id: str | None = None,
        llm_confidence: Decimal | float | None = None,
        size_factor: Decimal | float | None = None,
    ) -> bool:
        """带可选前置状态约束的原子状态迁移，避免 Agent 与 Worker 并发覆盖。"""
        values: dict[str, Any] = {"status": new_status, "updated_at_ms": utc_now_ms()}
        if reject_code is not None:
            values["reject_code"] = reject_code
        if execution_id is not None:
            values["execution_id"] = execution_id
        if decision_id is not None:
            values["decision_id"] = decision_id
        if strategy_id is not None:
            values["strategy_id"] = strategy_id
        if llm_confidence is not None:
            values["llm_confidence"] = Decimal(str(llm_confidence))
        if size_factor is not None:
            values["size_factor"] = Decimal(str(size_factor))

        stmt = update(MarketSignal).where(MarketSignal.signal_id == signal_id)
        if expected_statuses:
            stmt = stmt.where(MarketSignal.status.in_(list(expected_statuses)))
        stmt = stmt.values(**values)
        async with self._session_factory() as session:
            result = await session.execute(stmt)
            await session.commit()
            return int(getattr(result, "rowcount", 0) or 0) > 0

    async def expire_stale_candidates(
        self,
        *,
        now_ms: int | None = None,
        reject_code: str = "SIGNAL_EXPIRED",
    ) -> int:
        """将已超过 ``valid_until_ms`` 仍停留在 ``candidate`` 的信号自动标记为 ``expired``。"""
        ts = now_ms if now_ms is not None else utc_now_ms()
        stmt = (
            update(MarketSignal)
            .where(
                MarketSignal.status == "candidate",
                MarketSignal.valid_until_ms > 0,
                MarketSignal.valid_until_ms <= ts,
            )
            .values(
                status="expired",
                reject_code=reject_code,
                updated_at_ms=ts,
            )
        )
        async with self._session_factory() as session:
            result = await session.execute(stmt)
            await session.commit()
            return int(getattr(result, "rowcount", 0) or 0)

    async def close_signals_for_strategy(
        self,
        strategy_id: str,
        *,
        new_status: str = "closed",
    ) -> int:
        """策略停止或平仓后，将关联的在途信号同步迁移为 ``closed``（或 ``expired``）。"""
        sid = str(strategy_id or "").strip()
        if not sid:
            return 0
        now = utc_now_ms()
        stmt = (
            update(MarketSignal)
            .where(
                MarketSignal.strategy_id == sid,
                MarketSignal.status.in_(["approved", "pending_entry", "filled"]),
            )
            .values(status=new_status, updated_at_ms=now)
        )
        async with self._session_factory() as session:
            result = await session.execute(stmt)
            await session.commit()
            return int(getattr(result, "rowcount", 0) or 0)

    async def reconcile_stopped_strategies(self) -> int:
        """对账：将关联策略已停止/失效但仍停留在在途态的信号收口为 ``closed``。"""
        active_strategy_statuses = ("running", "starting", "pending_entry", "stopping", "paused")
        now = utc_now_ms()
        stmt = text(
            "UPDATE market_signal SET status = 'closed', updated_at_ms = :now "
            "WHERE status IN ('approved', 'pending_entry', 'filled') "
            "AND strategy_id IS NOT NULL "
            "AND strategy_id IN ("
            "SELECT strategy_id FROM strategy_info WHERE status NOT IN :active"
            ")"
        ).bindparams(bindparam("active", expanding=True))
        async with self._session_factory() as session:
            result = await session.execute(
                stmt, {"now": now, "active": list(active_strategy_statuses)}
            )
            await session.commit()
            return int(getattr(result, "rowcount", 0) or 0)

    async def list_pending_candidates(
        self,
        *,
        now_ms: int | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """查询仍在有效期内的 ``candidate`` 信号，供进程重启后重新入队复核。"""
        ts = now_ms if now_ms is not None else utc_now_ms()
        stmt = (
            select(MarketSignal)
            .where(
                MarketSignal.status == "candidate",
                (MarketSignal.valid_until_ms == 0) | (MarketSignal.valid_until_ms > ts),
            )
            .order_by(MarketSignal.created_at_ms)
            .limit(limit)
        )
        async with self._session_factory() as session:
            rows = list(await session.scalars(stmt))
            return [_signal_to_dict(row) for row in rows]

    async def list_signals(
        self,
        *,
        symbol: str | None = None,
        status: str | None = None,
        setup_type: str | None = None,
        exchange_id: int | None = None,
        account_id: int | None = None,
        since_ms: int | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """按条件倒序查询信号流水。"""
        stmt = select(MarketSignal).order_by(desc(MarketSignal.created_at_ms)).limit(limit)
        if symbol:
            stmt = stmt.where(MarketSignal.symbol == symbol.strip().upper())
        if status:
            stmt = stmt.where(MarketSignal.status == status)
        if setup_type:
            stmt = stmt.where(MarketSignal.setup_type == setup_type)
        if exchange_id is not None:
            stmt = stmt.where(MarketSignal.exchange_id == exchange_id)
        if account_id is not None:
            stmt = stmt.where(MarketSignal.account_id == account_id)
        if since_ms is not None and since_ms > 0:
            stmt = stmt.where(MarketSignal.created_at_ms >= int(since_ms))
        async with self._session_factory() as session:
            rows = list(await session.scalars(stmt))
            return [_signal_to_dict(row) for row in rows]

    async def list_signals_needing_outcome(
        self,
        *,
        horizon: str,
        created_before_ms: int,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """查询已过指定评估窗口但尚未回填该 ``horizon`` 结果的信号。"""
        existing_subq = select(SignalOutcome.signal_id).where(SignalOutcome.horizon == horizon)
        stmt = (
            select(MarketSignal)
            .where(
                MarketSignal.created_at_ms <= created_before_ms,
                MarketSignal.signal_id.not_in(existing_subq),
            )
            .order_by(MarketSignal.created_at_ms)
            .limit(limit)
        )
        async with self._session_factory() as session:
            rows = list(await session.scalars(stmt))
            return [_signal_to_dict(row) for row in rows]

    async def upsert_outcome(self, payload: Mapping[str, Any]) -> None:
        """写入或更新单条信号在指定窗口的事后结果统计。"""
        now = utc_now_ms()
        realized = (
            Decimal(str(payload["realized_r"])) if payload.get("realized_r") is not None else None
        )
        row_data = {
            "signal_id": str(payload["signal_id"]),
            "horizon": str(payload["horizon"]),
            "entry_touched": bool(payload.get("entry_touched", False)),
            "mfe_r": Decimal(str(payload.get("mfe_r", "0"))),
            "mae_r": Decimal(str(payload.get("mae_r", "0"))),
            "hit_t1_first": bool(payload.get("hit_t1_first", False)),
            "hit_stop_first": bool(payload.get("hit_stop_first", False)),
            "simulated_r": Decimal(str(payload.get("simulated_r", "0"))),
            "realized_r": realized,
            "computed_at_ms": int(payload.get("computed_at_ms") or now),
        }
        update_fields = [
            "entry_touched",
            "mfe_r",
            "mae_r",
            "hit_t1_first",
            "hit_stop_first",
            "simulated_r",
            "computed_at_ms",
        ]
        # 避免后续窗口重算时把已回填的真实 realized_r 覆盖回 NULL。
        if realized is not None:
            update_fields.append("realized_r")
        async with self._session_factory() as session:
            await upsert_rows(
                session,
                SignalOutcome,
                [row_data],
                index_elements=["signal_id", "horizon"],
                update_fields=update_fields,
            )
            await session.commit()

    async def list_signals_needing_realized_r(self, *, limit: int = 200) -> list[dict[str, Any]]:
        """查询已绑定策略、且存在 ``realized_r IS NULL`` 评估记录的信号。"""
        missing_subq = select(SignalOutcome.signal_id).where(SignalOutcome.realized_r.is_(None))
        stmt = (
            select(MarketSignal)
            .where(
                MarketSignal.strategy_id.is_not(None),
                MarketSignal.strategy_id != "",
                MarketSignal.status.in_(("closed", "filled")),
                MarketSignal.signal_id.in_(missing_subq),
            )
            .order_by(desc(MarketSignal.created_at_ms))
            .limit(limit)
        )
        async with self._session_factory() as session:
            rows = list(await session.scalars(stmt))
            return [_signal_to_dict(r) for r in rows]

    async def set_realized_r(self, signal_id: str, realized_r: Decimal) -> int:
        """为指定信号的全部 ``signal_outcome`` 窗口回填真实成交净 R 倍数。"""
        async with self._session_factory() as session:
            res = await session.execute(
                update(SignalOutcome)
                .where(SignalOutcome.signal_id == signal_id)
                .values(realized_r=realized_r)
            )
            await session.commit()
            return int(getattr(res, "rowcount", 0) or 0)

    async def list_outcomes(self, signal_id: str) -> list[dict[str, Any]]:
        """读取单条信号在所有评估窗口下的结果记录。"""
        async with self._session_factory() as session:
            rows = list(
                await session.scalars(
                    select(SignalOutcome)
                    .where(SignalOutcome.signal_id == signal_id)
                    .order_by(SignalOutcome.horizon)
                )
            )
            return [
                {
                    "signal_id": r.signal_id,
                    "horizon": r.horizon,
                    "entry_touched": r.entry_touched,
                    "mfe_r": _dec_str(r.mfe_r),
                    "mae_r": _dec_str(r.mae_r),
                    "hit_t1_first": r.hit_t1_first,
                    "hit_stop_first": r.hit_stop_first,
                    "simulated_r": _dec_str(r.simulated_r),
                    "realized_r": _dec_str(r.realized_r),
                    "computed_at_ms": r.computed_at_ms,
                }
                for r in rows
            ]

    async def get_setup_config(
        self, *, exchange_id: int = 0, account_id: int = 0
    ) -> dict[str, Any]:
        """读取指定账户的扫盘与形态配置；不存在时自动创建默认波段影子配置。"""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(SetupConfigRow).where(
                    SetupConfigRow.exchange_id == exchange_id,
                    SetupConfigRow.account_id == account_id,
                )
            )
            if row is None:
                row = SetupConfigRow(
                    exchange_id=exchange_id,
                    account_id=account_id,
                    updated_at_ms=utc_now_ms(),
                )
                session.add(row)
                await session.commit()
                await session.refresh(row)
            return _config_to_dict(row)

    async def update_setup_config(
        self,
        changes: Mapping[str, Any],
        *,
        exchange_id: int = 0,
        account_id: int = 0,
    ) -> dict[str, Any]:
        """更新指定账户的扫盘配置并返回最新值。"""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(SetupConfigRow).where(
                    SetupConfigRow.exchange_id == exchange_id,
                    SetupConfigRow.account_id == account_id,
                )
            )
            if row is None:
                row = SetupConfigRow(exchange_id=exchange_id, account_id=account_id)
                session.add(row)
            for field in (
                "mode",
                "scan_profile",
                "trend_timeframe",
                "structure_timeframe",
                "trigger_timeframe",
            ):
                if field in changes and changes[field] is not None:
                    setattr(row, field, str(changes[field]).strip())
            for field in (
                "bar_close_delay_seconds",
                "min_score",
                "signal_valid_bars",
                "max_same_direction",
            ):
                if field in changes and changes[field] is not None:
                    setattr(row, field, int(changes[field]))
            for field in ("min_rr", "fee_rate"):
                if field in changes and changes[field] is not None:
                    setattr(row, field, Decimal(str(changes[field])))
            if "enabled_setups" in changes and changes["enabled_setups"] is not None:
                row.enabled_setups_json = json.dumps(
                    list(changes["enabled_setups"]), ensure_ascii=False
                )
            if "symbols" in changes and changes["symbols"] is not None:
                deduped: list[str] = []
                seen: set[str] = set()
                for item in changes["symbols"]:
                    sym = str(item).strip().upper()
                    if sym and sym not in seen:
                        seen.add(sym)
                        deduped.append(sym)
                row.symbols_json = json.dumps(deduped, ensure_ascii=False)
            if "gate_overrides" in changes and changes["gate_overrides"] is not None:
                row.gate_overrides_json = json.dumps(
                    dict(changes["gate_overrides"]), ensure_ascii=False
                )
            if "symbol_overrides" in changes and changes["symbol_overrides"] is not None:
                row.symbol_overrides_json = json.dumps(
                    dict(changes["symbol_overrides"]), ensure_ascii=False
                )
            row.updated_at_ms = utc_now_ms()
            await session.commit()
            await session.refresh(row)
            return _config_to_dict(row)

    async def list_watched_symbols(self) -> list[str]:
        """汇总所有账户 ``setup_config.symbols`` 的去重并集（供舆情管道等全局服务使用）。"""
        async with self._session_factory() as session:
            rows = list(await session.scalars(select(SetupConfigRow.symbols_json)))
        result: list[str] = []
        seen: set[str] = set()
        for raw in rows:
            try:
                items = json.loads(raw or "[]")
            except (TypeError, ValueError):
                continue
            if not isinstance(items, list):
                continue
            for item in items:
                sym = str(item).strip().upper()
                if sym and sym not in seen:
                    seen.add(sym)
                    result.append(sym)
        return result

    async def add_factor_report(self, payload: Mapping[str, Any]) -> None:
        """写入一条因子离线评估报告记录。"""
        row = FactorReport(
            provider_namespace=str(payload["provider_namespace"]),
            provider_version=str(payload.get("provider_version") or "1.0.0"),
            feature_key=str(payload["feature_key"]),
            symbol=str(payload["symbol"]).strip().upper(),
            horizon=str(payload["horizon"]),
            conditional_setup=str(payload.get("conditional_setup") or "ALL"),
            sample_size=int(payload.get("sample_size") or 0),
            ic_mean=Decimal(str(payload.get("ic_mean", "0"))),
            rank_ic_mean=Decimal(str(payload.get("rank_ic_mean", "0"))),
            ic_ir=Decimal(str(payload.get("ic_ir", "0"))),
            top_bottom_spread_r=Decimal(str(payload.get("top_bottom_spread_r", "0"))),
            evaluated_at_ms=int(payload.get("evaluated_at_ms") or utc_now_ms()),
        )
        async with self._session_factory() as session:
            session.add(row)
            await session.commit()

    async def list_factor_reports(
        self,
        *,
        symbol: str | None = None,
        horizon: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """读取最新因子评估报告（供 ``factor_health`` 定时报告与研究面板读取）。"""
        stmt = select(FactorReport)
        if symbol:
            stmt = stmt.where(FactorReport.symbol == str(symbol).strip().upper())
        if horizon:
            stmt = stmt.where(FactorReport.horizon == str(horizon).strip())
        stmt = stmt.order_by(desc(FactorReport.evaluated_at_ms)).limit(max(1, min(500, limit)))
        async with self._session_factory() as session:
            rows = (await session.scalars(stmt)).all()
            return [
                {
                    "provider_namespace": row.provider_namespace,
                    "provider_version": row.provider_version,
                    "feature_key": row.feature_key,
                    "symbol": row.symbol,
                    "horizon": row.horizon,
                    "conditional_setup": row.conditional_setup,
                    "sample_size": int(row.sample_size),
                    "ic_mean": _dec_str(row.ic_mean),
                    "rank_ic_mean": _dec_str(row.rank_ic_mean),
                    "ic_ir": _dec_str(row.ic_ir),
                    "top_bottom_spread_r": _dec_str(row.top_bottom_spread_r),
                    "evaluated_at_ms": int(row.evaluated_at_ms),
                }
                for row in rows
            ]

    async def summarize_performance(
        self,
        *,
        horizon: str = "24h",
        exchange_id: int | None = None,
        account_id: int | None = None,
    ) -> dict[str, Any]:
        """按形态与状态聚合事后期望 R、胜率与 LLM 否决准确率。"""
        stmt = select(MarketSignal, SignalOutcome).join(
            SignalOutcome,
            (MarketSignal.signal_id == SignalOutcome.signal_id)
            & (SignalOutcome.horizon == horizon),
        )
        if exchange_id is not None:
            stmt = stmt.where(MarketSignal.exchange_id == exchange_id)
        if account_id is not None:
            stmt = stmt.where(MarketSignal.account_id == account_id)

        async with self._session_factory() as session:
            pairs = list((await session.execute(stmt)).all())

        by_setup: dict[str, list[tuple[MarketSignal, SignalOutcome]]] = {}
        vetoed_r: list[float] = []
        gate_rejected_r: list[float] = []
        for sig, out in pairs:
            by_setup.setdefault(sig.setup_type, []).append((sig, out))
            if sig.status == "vetoed" and out.entry_touched:
                vetoed_r.append(float(out.simulated_r))
            elif sig.status == "gate_rejected" and out.entry_touched:
                gate_rejected_r.append(float(out.simulated_r))

        setup_stats: dict[str, dict[str, Any]] = {}
        for setup_type, items in by_setup.items():
            touched = [out for _, out in items if out.entry_touched]
            wins = [out for out in touched if out.hit_t1_first and not out.hit_stop_first]
            avg_r = (
                sum(float(out.simulated_r) for out in touched) / len(touched) if touched else 0.0
            )
            setup_stats[setup_type] = {
                "signals": len(items),
                "touched": len(touched),
                "fill_rate": round(len(touched) / len(items), 4) if items else 0.0,
                "win_rate": round(len(wins) / len(touched), 4) if touched else 0.0,
                "avg_simulated_r": round(avg_r, 4),
            }

        return {
            "horizon": horizon,
            "total_evaluated": len(pairs),
            "by_setup": setup_stats,
            "llm_vetoed_count": len(vetoed_r),
            "llm_vetoed_avg_r": round(sum(vetoed_r) / len(vetoed_r), 4) if vetoed_r else None,
            "gate_rejected_count": len(gate_rejected_r),
            "gate_rejected_avg_r": (
                round(sum(gate_rejected_r) / len(gate_rejected_r), 4) if gate_rejected_r else None
            ),
        }


__all__ = ["SignalRepository"]
