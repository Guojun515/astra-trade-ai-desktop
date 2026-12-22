"""账户杠杆配置仓储。

交易所的杠杆是「账户 × 合约」级别的持久状态：本仓储保存期望值、下发结果与时间，
策略启动、风控校验与界面都从这一份数据读取，避免出现多个可写入口。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.infra.db import BaseRepository
from astra_trade.backend.modules.exchange.models.entity import AccountLeverage
from astra_trade.common.utils.time import utc_now_ms

# 杠杆合法区间与缺省值：缺省沿用网格一直以来的保守值。
MIN_LEVERAGE = 1
MAX_LEVERAGE = 125
DEFAULT_LEVERAGE = 3


class LeverageRepository(BaseRepository[AccountLeverage]):
    """按账户维护合约杠杆。"""

    model = AccountLeverage

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        account_id: int = 0,
        exchange_id: int = 0,
    ) -> None:
        """绑定会话工厂与账户归属。"""
        super().__init__(session_factory)
        self._session_factory = session_factory
        self._account_id = int(account_id or 0)
        self._exchange_id = int(exchange_id or 0)

    @property
    def account_id(self) -> int:
        """当前账户主键；0 表示未绑定账户（占位运行时）。"""
        return self._account_id

    async def list(self) -> list[dict[str, Any]]:  # type: ignore[override]
        """列出当前账户的杠杆配置，按交易对排序。"""
        if self._account_id <= 0:
            return []
        async with self._session_factory() as session:
            rows = await session.scalars(self._statement())
            return [_to_dict(row) for row in rows]

    async def ensure(
        self,
        symbols: Sequence[str],
        *,
        margin_mode: str = "cross",
        position_side: str = "both",
    ) -> Sequence[dict[str, Any]]:
        """补齐账户下缺失的合约杠杆行，返回完整列表。

        初始值取该账户现有 DIRECT 策略杠杆的最大值（保证历史策略不被意外降杠杆），
        没有策略时使用 :data:`DEFAULT_LEVERAGE`。

        Args:
            symbols: 交易所已配置的合约代码。
            margin_mode: 保证金模式，写入新行。
            position_side: 持仓方向，写入新行。
        """
        if self._account_id <= 0:
            return []
        normalized = _normalize_symbols(symbols)
        async with self._session_factory() as session:
            rows = list(await session.scalars(self._statement()))
            existing = {row.symbol for row in rows}
            missing = [symbol for symbol in normalized if symbol not in existing]
            if missing:
                seed = await self._seed_lever(session)
                now_ms = utc_now_ms()
                for symbol in missing:
                    session.add(
                        AccountLeverage(
                            exchange_id=self._exchange_id,
                            account_id=self._account_id,
                            symbol=symbol,
                            margin_mode=margin_mode,
                            position_side=position_side,
                            lever_rate=seed,
                            sync_status="pending",
                            created_at_ms=now_ms,
                            updated_at_ms=now_ms,
                        )
                    )
                await session.commit()
                rows = list(await session.scalars(self._statement()))
            return [_to_dict(row) for row in rows]

    async def save(self, items: Sequence[Mapping[str, Any]]) -> Sequence[dict[str, Any]]:
        """保存期望杠杆；杠杆值变化时把同步状态重置为 ``pending``。

        Raises:
            ValueError: 未绑定账户或没有可保存的条目。
        """
        if self._account_id <= 0:
            raise ValueError("未绑定账户，无法保存杠杆配置")
        normalized = [
            (str(item.get("symbol") or "").strip().upper(), _lever(item.get("lever_rate")))
            for item in items
        ]
        normalized = [(symbol, lever) for symbol, lever in normalized if symbol]
        if not normalized:
            raise ValueError("没有需要保存的杠杆配置")
        now_ms = utc_now_ms()
        async with self._session_factory() as session:
            rows = {row.symbol: row for row in await session.scalars(self._statement())}
            for symbol, lever in normalized:
                row = rows.get(symbol)
                if row is None:
                    row = AccountLeverage(
                        exchange_id=self._exchange_id,
                        account_id=self._account_id,
                        symbol=symbol,
                        created_at_ms=now_ms,
                    )
                    session.add(row)
                    rows[symbol] = row
                if row.lever_rate != lever:
                    row.sync_status = "pending"
                    row.sync_message = ""
                row.lever_rate = lever
                row.updated_at_ms = now_ms
            await session.commit()
            return [_to_dict(row) for row in await session.scalars(self._statement())]

    async def rate(self, symbol: str, *, fallback: int = DEFAULT_LEVERAGE) -> int:
        """读取某合约的期望杠杆；没有配置时返回 ``fallback``（合法化后）。"""
        if self._account_id <= 0:
            return _lever(fallback)
        async with self._session_factory() as session:
            value = await session.scalar(
                select(AccountLeverage.lever_rate).where(
                    AccountLeverage.account_id == self._account_id,
                    AccountLeverage.symbol == str(symbol or "").strip().upper(),
                )
            )
        return int(value) if value else _lever(fallback)

    async def max_rate(self) -> int:
        """当前账户杠杆配置的最大值；无配置时返回 0。"""
        if self._account_id <= 0:
            return 0
        async with self._session_factory() as session:
            value = await session.scalar(
                select(func.max(AccountLeverage.lever_rate)).where(
                    AccountLeverage.account_id == self._account_id
                )
            )
        return int(value or 0)

    async def mark_sync(
        self,
        symbol: str,
        *,
        status: str,
        actual: int | None = None,
        message: str = "",
    ) -> None:
        """记录一次下发结果，供界面展示「期望 vs 实际」。"""
        if self._account_id <= 0:
            return
        now_ms = utc_now_ms()
        async with self._session_factory() as session:
            row = await session.scalar(
                select(AccountLeverage).where(
                    AccountLeverage.account_id == self._account_id,
                    AccountLeverage.symbol == str(symbol or "").strip().upper(),
                )
            )
            if row is None:
                return
            row.sync_status = status
            row.sync_message = message[:500]
            if status == "synced":
                row.synced_lever_rate = int(actual) if actual else row.lever_rate
                row.synced_at_ms = now_ms
            row.updated_at_ms = now_ms
            await session.commit()

    # ------------------------------------------------------------------
    # 内部实现
    # ------------------------------------------------------------------
    def _statement(self) -> Any:
        """当前账户的杠杆查询语句。"""
        return (
            select(AccountLeverage)
            .where(AccountLeverage.account_id == self._account_id)
            .order_by(AccountLeverage.symbol)
        )

    async def _seed_lever(self, session: AsyncSession) -> int:
        """初始杠杆：账户内 DIRECT 策略杠杆的最大值，无策略时用默认值。"""
        row = await session.execute(
            text(
                "SELECT MAX(d.leverage) FROM strategy_direct_config d "
                "JOIN strategy_info i ON i.strategy_id = d.strategy_id "
                "WHERE i.account_id = :account_id"
            ),
            {"account_id": self._account_id},
        )
        return _lever(row.scalar_one_or_none(), DEFAULT_LEVERAGE)


def _normalize_symbols(symbols: Sequence[str]) -> list[str]:
    """去空白、转大写并去重，保持原始顺序。"""
    result: list[str] = []
    for item in symbols:
        symbol = str(item or "").strip().upper()
        if symbol and symbol not in result:
            result.append(symbol)
    return result


def _lever(value: Any, default: int = DEFAULT_LEVERAGE) -> int:
    """把外部杠杆值收敛到 1..125。"""
    try:
        lever = int(value)
    except (TypeError, ValueError):
        return default
    return max(MIN_LEVERAGE, min(lever, MAX_LEVERAGE))


def _to_dict(row: AccountLeverage) -> dict[str, Any]:
    """序列化一行杠杆配置。"""
    return {
        "symbol": row.symbol,
        "margin_mode": row.margin_mode,
        "position_side": row.position_side,
        "lever_rate": row.lever_rate,
        "synced_lever_rate": row.synced_lever_rate,
        "sync_status": row.sync_status,
        "sync_message": row.sync_message,
        "synced_at_ms": row.synced_at_ms,
        "updated_at_ms": row.updated_at_ms,
    }


__all__ = [
    "DEFAULT_LEVERAGE",
    "MAX_LEVERAGE",
    "MIN_LEVERAGE",
    "LeverageRepository",
]
