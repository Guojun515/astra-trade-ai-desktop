"""交易所对接与账户仓储。

两层结构：``exchange_info`` 保存一个 UID 的凭证与限频参数，
``exchange_account`` 保存该 UID 下的资金账户（现货 / 合约 / 杠杆）。
两级各自维护“默认”标记：交易所全局唯一，账户在交易所内唯一。
"""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import bindparam, delete, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from astra_trade.backend.infra.db import BaseRepository
from astra_trade.backend.infra.security import SecretBox, mask_secret
from astra_trade.backend.modules.exchange.models.entity import (
    AccountLeverage,
    ExchangeAccount,
    ExchangeCashFlow,
    ExchangeInfo,
)
from astra_trade.common.domain.account import ExchangeAccountConfig, ExchangeConfig
from astra_trade.common.utils.symbols import (
    DEFAULT_EXCHANGE_SYMBOLS,
    normalize_symbols,
    symbols_from_extra,
)
from astra_trade.common.utils.time import utc_now_ms

# 交易所编号计数器在 sys_config 中的键前缀；序号只增不复用。
_COUNTER_PREFIX = "exchange.no."

# 账户删除时需要按 ``account_id`` 清空的表（裸 SQL，避免跨模块引用 ORM 实体）。
_ACCOUNT_SCOPED_TABLES: tuple[str, ...] = (
    "agent_model_call",
    "agent_decision",
    "agent_tool_call",
    "exchange_cash_flow",
    "risk_config",
    "risk_symbol_override",
    "risk_record",
    "strategy_info",
    "trade_order",
    "trade_fill",
    "trade_position",
    "trade_account_snapshot",
    "trade_event",
)

# 以 ``strategy_id`` 关联 ``strategy_info`` 的子表（有外键但无 ondelete）。
_STRATEGY_OWNED_TABLES: tuple[str, ...] = (
    "strategy_direct_config",
    "strategy_grid_config",
    "strategy_execution",
)


class ExchangeRepository(BaseRepository[ExchangeInfo]):
    """交易所对接与账户配置仓储。"""

    model = ExchangeInfo

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        secret_box: SecretBox | None = None,
    ) -> None:
        """绑定会话工厂与加密器。"""
        super().__init__(session_factory)
        self._session_factory = session_factory
        self._secrets = secret_box or SecretBox.from_settings()

    # ------------------------------------------------------------------
    # 交易所对接
    # ------------------------------------------------------------------
    async def list_exchanges(self, *, include_secret: bool = False) -> list[ExchangeConfig]:
        """列出全部交易所对接。"""
        async with self._session_factory() as session:
            rows = await session.scalars(
                select(ExchangeInfo).order_by(
                    ExchangeInfo.is_default.desc(),
                    ExchangeInfo.created_at_ms,
                    ExchangeInfo.id,
                )
            )
            return [self._to_exchange(row, include_secret=include_secret) for row in rows]

    async def get_exchange(
        self, exchange_id: int, *, include_secret: bool = True
    ) -> ExchangeConfig | None:
        """按主键读取交易所对接。"""
        async with self._session_factory() as session:
            row = await session.get(ExchangeInfo, exchange_id)
            if row is None:
                return None
            return self._to_exchange(row, include_secret=include_secret)

    async def get_exchange_by_no(
        self, exchange_no: str, *, include_secret: bool = True
    ) -> ExchangeConfig | None:
        """按系统编号读取交易所对接。"""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(ExchangeInfo).where(ExchangeInfo.exchange_no == exchange_no)
            )
            if row is None:
                return None
            return self._to_exchange(row, include_secret=include_secret)

    async def get_default_exchange(self, *, include_secret: bool = True) -> ExchangeConfig | None:
        """读取默认交易所对接；没有默认时回退到最早的启用项。"""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(ExchangeInfo)
                .where(ExchangeInfo.enabled.is_(True))
                .order_by(
                    ExchangeInfo.is_default.desc(),
                    ExchangeInfo.created_at_ms,
                    ExchangeInfo.id,
                )
                .limit(1)
            )
            if row is None:
                return None
            return self._to_exchange(row, include_secret=include_secret)

    async def next_exchange_no(self, exchange_code: str) -> str:
        """生成下一个交易所编号 ``{exchange_code}-{序号}``；序号不复用。"""
        code = exchange_code.lower()
        key = f"{_COUNTER_PREFIX}{code}"
        async with self._session_factory() as session:
            row = await session.execute(
                text("SELECT value FROM sys_config WHERE key = :key"),
                {"key": key},
            )
            raw = row.scalar_one_or_none()
            last = 0
            if raw is not None:
                try:
                    last = int(raw)
                except (TypeError, ValueError):
                    last = 0
            while True:
                last += 1
                candidate = f"{code}-{last}"
                exists = await session.scalar(
                    select(ExchangeInfo.id).where(ExchangeInfo.exchange_no == candidate)
                )
                if exists is None:
                    break
            now_ms = utc_now_ms()
            if raw is None:
                await session.execute(
                    text(
                        "INSERT INTO sys_config "
                        "(key, value, description, created_at_ms, updated_at_ms) "
                        "VALUES (:key, :value, :description, :created_at_ms, :updated_at_ms)"
                    ),
                    {
                        "key": key,
                        "value": str(last),
                        "description": "交易所编号计数器",
                        "created_at_ms": now_ms,
                        "updated_at_ms": now_ms,
                    },
                )
            else:
                await session.execute(
                    text(
                        "UPDATE sys_config SET value = :value, updated_at_ms = :updated_at_ms "
                        "WHERE key = :key"
                    ),
                    {"key": key, "value": str(last), "updated_at_ms": now_ms},
                )
            await session.commit()
            return candidate

    async def save_exchange(
        self,
        *,
        exchange_id: int | None = None,
        exchange_code: str = "htx",
        exchange_name: str = "",
        rest_host: str = "",
        ws_public_url: str = "",
        ws_private_url: str = "",
        request_timeout_seconds: float = 10.0,
        rate_limit_enabled: bool = True,
        read_rate_limit: int = 72,
        trade_rate_limit: int = 72,
        public_rate_limit: int = 240,
        rate_limit_period_seconds: float = 3.0,
        max_retries: int = 2,
        retry_backoff_seconds: float = 0.5,
        enabled: bool = True,
        is_default: bool = False,
        demo: bool = False,
        symbols: list[str] | tuple[str, ...] | None = None,
        extra: dict[str, Any] | None = None,
        api_key: str | None = None,
        api_secret: str | None = None,
    ) -> ExchangeConfig:
        """创建或更新交易所对接；凭证为空字符串时清除，None 时保留。"""
        now_ms = utc_now_ms()
        code = exchange_code.lower()
        async with self._session_factory() as session:
            row: ExchangeInfo | None = None
            if exchange_id is not None:
                row = await session.get(ExchangeInfo, exchange_id)
                if row is None:
                    raise KeyError(f"交易所不存在: {exchange_id}")
            if row is None:
                row = ExchangeInfo(
                    exchange_code=code,
                    exchange_no=await self.next_exchange_no(code),
                    created_at_ms=now_ms,
                )
                session.add(row)
            row.exchange_code = code
            row.exchange_name = exchange_name.strip() or row.exchange_name
            row.rest_host = rest_host
            row.ws_public_url = ws_public_url
            row.ws_private_url = ws_private_url
            row.request_timeout_seconds = request_timeout_seconds
            row.rate_limit_enabled = rate_limit_enabled
            row.read_rate_limit = read_rate_limit
            row.trade_rate_limit = trade_rate_limit
            row.public_rate_limit = public_rate_limit
            row.rate_limit_period_seconds = rate_limit_period_seconds
            row.max_retries = max_retries
            row.retry_backoff_seconds = retry_backoff_seconds
            row.enabled = enabled
            row.is_default = is_default
            row.demo = demo
            extra_data = dict(extra or {})
            if symbols is not None:
                extra_data["symbols"] = list(normalize_symbols(symbols))
            elif row.id is None:
                extra_data["symbols"] = list(DEFAULT_EXCHANGE_SYMBOLS)
            else:
                extra_data["symbols"] = list(symbols_from_extra(extra_data))
            row.extra_json = json.dumps(extra_data, ensure_ascii=False, default=str)
            row.updated_at_ms = now_ms
            if api_key is not None:
                row.api_key_ciphertext = self._secrets.encrypt(api_key)
                row.api_key_hint = mask_secret(api_key)
            if api_secret is not None:
                row.api_secret_ciphertext = self._secrets.encrypt(api_secret)
            if is_default:
                await session.execute(update(ExchangeInfo).values(is_default=False))
                row.is_default = True
            await session.commit()
            if not row.exchange_name:
                row.exchange_name = f"{code.upper()} {row.exchange_no}"
                await session.commit()
            return self._to_exchange(row, include_secret=False)

    async def set_default_exchange(self, exchange_id: int) -> ExchangeConfig:
        """设置默认交易所对接。"""
        async with self._session_factory() as session:
            row = await session.get(ExchangeInfo, exchange_id)
            if row is None:
                raise KeyError(f"交易所不存在: {exchange_id}")
            await session.execute(update(ExchangeInfo).values(is_default=False))
            row.is_default = True
            row.enabled = True
            row.updated_at_ms = utc_now_ms()
            await session.commit()
            return self._to_exchange(row, include_secret=False)

    async def delete_exchange(self, exchange_id: int) -> None:
        """删除交易所对接及其下属账户；不存在时抛出 ``KeyError``。"""
        async with self._session_factory() as session:
            row = await session.get(ExchangeInfo, exchange_id)
            if row is None:
                raise KeyError(f"交易所不存在: {exchange_id}")
            await session.execute(
                delete(ExchangeAccount).where(ExchangeAccount.exchange_id == exchange_id)
            )
            await session.delete(row)
            await session.commit()

    # ------------------------------------------------------------------
    # 账户
    # ------------------------------------------------------------------
    async def list_accounts(
        self,
        *,
        exchange_id: int | None = None,
        include_secret: bool = False,
    ) -> list[ExchangeAccountConfig]:
        """列出账户；``exchange_id`` 为空时返回全部。"""
        async with self._session_factory() as session:
            statement = (
                select(ExchangeAccount, ExchangeInfo)
                .join(ExchangeInfo, ExchangeInfo.id == ExchangeAccount.exchange_id)
                .order_by(
                    ExchangeInfo.is_default.desc(),
                    ExchangeInfo.id,
                    ExchangeAccount.is_default.desc(),
                    ExchangeAccount.id,
                )
            )
            if exchange_id is not None:
                statement = statement.where(ExchangeAccount.exchange_id == exchange_id)
            rows = await session.execute(statement)
            return [
                self._to_account(account, exchange, include_secret=include_secret)
                for account, exchange in rows
            ]

    async def get_account(
        self, account_id: int, *, include_secret: bool = True
    ) -> ExchangeAccountConfig | None:
        """按主键读取账户。"""
        async with self._session_factory() as session:
            row = await session.get(ExchangeAccount, account_id)
            if row is None:
                return None
            exchange = await session.get(ExchangeInfo, row.exchange_id)
            if exchange is None:
                return None
            return self._to_account(row, exchange, include_secret=include_secret)

    async def get_default_account(
        self, *, include_secret: bool = True
    ) -> ExchangeAccountConfig | None:
        """读取全局默认账户：默认交易所下的默认账户。"""
        async with self._session_factory() as session:
            statement = (
                select(ExchangeAccount, ExchangeInfo)
                .join(ExchangeInfo, ExchangeInfo.id == ExchangeAccount.exchange_id)
                .where(ExchangeInfo.enabled.is_(True), ExchangeAccount.enabled.is_(True))
                .order_by(
                    ExchangeInfo.is_default.desc(),
                    ExchangeAccount.is_default.desc(),
                    ExchangeInfo.id,
                    ExchangeAccount.id,
                )
                .limit(1)
            )
            row = (await session.execute(statement)).first()
            if row is None:
                return None
            account, exchange = row
            return self._to_account(account, exchange, include_secret=include_secret)

    async def list_selectable(self) -> list[ExchangeAccountConfig]:
        """列出顶部栏可切换的账户：已启用，且已配置凭证或属于模拟交易所。"""
        async with self._session_factory() as session:
            statement = (
                select(ExchangeAccount, ExchangeInfo)
                .join(ExchangeInfo, ExchangeInfo.id == ExchangeAccount.exchange_id)
                .where(
                    ExchangeInfo.enabled.is_(True),
                    ExchangeAccount.enabled.is_(True),
                    # 模拟交易所无需凭证即可参与交易与风控。
                    or_(ExchangeInfo.api_key_hint != "", ExchangeInfo.demo.is_(True)),
                )
                .order_by(
                    ExchangeInfo.is_default.desc(),
                    ExchangeInfo.id,
                    ExchangeAccount.is_default.desc(),
                    ExchangeAccount.id,
                )
            )
            rows = await session.execute(statement)
            return [
                self._to_account(account, exchange, include_secret=False)
                for account, exchange in rows
            ]

    async def save_account(
        self,
        *,
        exchange_id: int,
        account_id: int | None = None,
        account_type: str = "futures",
        account_name: str = "",
        margin_mode: str = "cross",
        position_mode: str = "single_side",
        demo_balance: Decimal | str | None = None,
        enabled: bool = True,
        trading_enabled: bool = False,
        is_default: bool = False,
        extra: dict[str, Any] | None = None,
    ) -> ExchangeAccountConfig:
        """创建或更新账户；同一交易所下账户类型唯一。

        ``demo_balance`` 仅在新建账户时生效，用来设置模拟盘的初始资金；
        后续调整必须走 :meth:`deposit_demo_funds`，避免编辑账户时覆盖余额。
        """
        now_ms = utc_now_ms()
        async with self._session_factory() as session:
            exchange = await session.get(ExchangeInfo, exchange_id)
            if exchange is None:
                raise KeyError(f"交易所不存在: {exchange_id}")
            row: ExchangeAccount | None = None
            if account_id is not None:
                row = await session.get(ExchangeAccount, account_id)
                if row is None:
                    raise KeyError(f"账户不存在: {account_id}")
            if row is None:
                duplicated = await session.scalar(
                    select(ExchangeAccount).where(
                        ExchangeAccount.exchange_id == exchange_id,
                        ExchangeAccount.account_type == account_type,
                    )
                )
                if duplicated is not None:
                    raise ValueError(f"交易所 {exchange.exchange_no} 已存在 {account_type} 账户")
                row = ExchangeAccount(
                    exchange_id=exchange_id,
                    account_type=account_type,
                    account_code=f"{exchange.exchange_no}-{account_type}",
                    demo_balance=_to_balance(demo_balance) if exchange.demo else Decimal("0"),
                    created_at_ms=now_ms,
                )
                session.add(row)
            row.account_name = account_name.strip() or row.account_name
            row.margin_mode = margin_mode
            row.position_mode = position_mode
            row.enabled = enabled
            row.trading_enabled = trading_enabled
            row.is_default = is_default
            row.extra_json = json.dumps(extra or {}, ensure_ascii=False, default=str)
            row.updated_at_ms = now_ms
            if is_default:
                await session.execute(
                    update(ExchangeAccount)
                    .where(ExchangeAccount.exchange_id == exchange_id)
                    .values(is_default=False)
                )
                row.is_default = True
            await session.commit()
            if not row.account_name:
                row.account_name = row.account_code
                await session.commit()
            return self._to_account(row, exchange, include_secret=False)

    async def deposit_demo_funds(
        self, account_id: int, amount: Decimal | str | float
    ) -> ExchangeAccountConfig:
        """给模拟交易所的账户充入虚拟资金，并记一笔资金流水。

        余额与流水在同一事务内写入：``balance_after`` 等于本次充入后的
        ``demo_balance``，因此流水可以逐笔对账出当前余额。

        Args:
            account_id: 账户主键。
            amount: 充入金额，必须大于 0。

        Raises:
            KeyError: 账户或交易所不存在。
            ValueError: 交易所不是模拟盘，或金额非法。
        """
        delta = _to_balance(amount)
        if delta <= 0:
            raise ValueError("充入金额必须大于 0")
        async with self._session_factory() as session:
            row = await session.get(ExchangeAccount, account_id)
            if row is None:
                raise KeyError(f"账户不存在: {account_id}")
            exchange = await session.get(ExchangeInfo, row.exchange_id)
            if exchange is None:
                raise KeyError(f"交易所不存在: {row.exchange_id}")
            if not exchange.demo:
                raise ValueError("只有模拟交易所的账户可以充入金额")
            now_ms = utc_now_ms()
            balance_after = (row.demo_balance or Decimal("0")) + delta
            row.demo_balance = balance_after
            row.updated_at_ms = now_ms
            session.add(
                ExchangeCashFlow(
                    exchange_id=row.exchange_id,
                    account_id=row.id,
                    flow_type="deposit",
                    amount=delta,
                    balance_after=balance_after,
                    currency="USDT",
                    remark="充入模拟资金",
                    created_at_ms=now_ms,
                )
            )
            await session.commit()
            return self._to_account(row, exchange, include_secret=False)

    async def list_cash_flows(self, account_id: int, *, limit: int = 200) -> list[dict[str, Any]]:
        """按时间倒序列出账户的资金流水。

        Args:
            account_id: 账户主键。
            limit: 最多返回条数，默认 200。

        Returns:
            流水列表，每项含方向、金额、划转后余额与时间。

        Raises:
            KeyError: 账户不存在。
        """
        async with self._session_factory() as session:
            if await session.get(ExchangeAccount, account_id) is None:
                raise KeyError(f"账户不存在: {account_id}")
            rows = await session.scalars(
                select(ExchangeCashFlow)
                .where(ExchangeCashFlow.account_id == account_id)
                .order_by(ExchangeCashFlow.created_at_ms.desc(), ExchangeCashFlow.id.desc())
                .limit(limit)
            )
            return [
                {
                    "flow_id": row.id,
                    "exchange_id": row.exchange_id,
                    "account_id": row.account_id,
                    "flow_type": row.flow_type,
                    "amount": str(row.amount or Decimal("0")),
                    "balance_after": str(row.balance_after or Decimal("0")),
                    "currency": row.currency,
                    "remark": row.remark,
                    "created_at_ms": row.created_at_ms,
                }
                for row in rows
            ]

    async def set_default_account(self, account_id: int) -> ExchangeAccountConfig:
        """设置账户为所属交易所下的默认账户。"""
        async with self._session_factory() as session:
            row = await session.get(ExchangeAccount, account_id)
            if row is None:
                raise KeyError(f"账户不存在: {account_id}")
            exchange = await session.get(ExchangeInfo, row.exchange_id)
            if exchange is None:
                raise KeyError(f"交易所不存在: {row.exchange_id}")
            await session.execute(
                update(ExchangeAccount)
                .where(ExchangeAccount.exchange_id == row.exchange_id)
                .values(is_default=False)
            )
            row.is_default = True
            row.enabled = True
            row.updated_at_ms = utc_now_ms()
            await session.commit()
            return self._to_account(row, exchange, include_secret=False)

    async def switch_account(self, account_id: int) -> ExchangeAccountConfig:
        """把指定账户设为全局默认：同时切换默认交易所与交易所内默认账户。"""
        async with self._session_factory() as session:
            row = await session.get(ExchangeAccount, account_id)
            if row is None:
                raise KeyError(f"账户不存在: {account_id}")
            if not row.enabled:
                raise ValueError("账户未启用，无法切换")
            exchange = await session.get(ExchangeInfo, row.exchange_id)
            if exchange is None:
                raise KeyError(f"交易所不存在: {row.exchange_id}")
            if not exchange.enabled:
                raise ValueError("交易所未启用，无法切换")
            if not exchange.demo and not exchange.api_key_hint:
                raise ValueError("交易所未配置 API 凭证，无法切换")
            now_ms = utc_now_ms()
            await session.execute(update(ExchangeInfo).values(is_default=False))
            await session.execute(
                update(ExchangeAccount)
                .where(ExchangeAccount.exchange_id == row.exchange_id)
                .values(is_default=False)
            )
            exchange.is_default = True
            exchange.updated_at_ms = now_ms
            row.is_default = True
            row.updated_at_ms = now_ms
            await session.commit()
            return self._to_account(row, exchange, include_secret=False)

    async def delete_account(self, account_id: int) -> None:
        """删除账户，并级联清理其名下的策略、交易、风控与 Agent 记录。

        Raises:
            KeyError: 账户不存在。
        """
        async with self._session_factory() as session:
            row = await session.get(ExchangeAccount, account_id)
            if row is None:
                raise KeyError(f"账户不存在: {account_id}")
            strategy_rows = await session.execute(
                text("SELECT strategy_id FROM strategy_info WHERE account_id = :account_id"),
                {"account_id": account_id},
            )
            strategy_ids = [str(item) for item in strategy_rows.scalars().all()]
            if strategy_ids:
                for table in _STRATEGY_OWNED_TABLES:
                    await session.execute(
                        text(f"DELETE FROM {table} WHERE strategy_id IN :ids").bindparams(
                            bindparam("ids", expanding=True)
                        ),
                        {"ids": strategy_ids},
                    )
            for table in _ACCOUNT_SCOPED_TABLES:
                await session.execute(
                    text(f"DELETE FROM {table} WHERE account_id = :account_id"),
                    {"account_id": account_id},
                )
            await session.execute(
                delete(AccountLeverage).where(AccountLeverage.account_id == account_id)
            )
            await session.delete(row)
            await session.commit()

    # ------------------------------------------------------------------
    # 转换
    # ------------------------------------------------------------------
    def _to_exchange(self, row: ExchangeInfo, *, include_secret: bool) -> ExchangeConfig:
        """把交易所 ORM 行转换为 DTO。"""
        api_key = ""
        api_secret = ""
        if include_secret:
            api_key = self._secrets.decrypt(row.api_key_ciphertext)
            api_secret = self._secrets.decrypt(row.api_secret_ciphertext)
        return ExchangeConfig(
            id=row.id,
            exchange_code=row.exchange_code,
            exchange_no=row.exchange_no,
            exchange_name=row.exchange_name,
            rest_host=row.rest_host,
            ws_public_url=row.ws_public_url,
            ws_private_url=row.ws_private_url,
            request_timeout_seconds=row.request_timeout_seconds,
            rate_limit_enabled=row.rate_limit_enabled,
            read_rate_limit=row.read_rate_limit,
            trade_rate_limit=row.trade_rate_limit,
            public_rate_limit=row.public_rate_limit,
            rate_limit_period_seconds=row.rate_limit_period_seconds,
            max_retries=row.max_retries,
            retry_backoff_seconds=row.retry_backoff_seconds,
            enabled=row.enabled,
            is_default=row.is_default,
            demo=row.demo,
            symbols=symbols_from_extra(_loads(row.extra_json)),
            extra=_loads(row.extra_json),
            api_key=api_key,
            api_secret=api_secret,
            api_key_hint=row.api_key_hint,
        )

    def _to_account(
        self,
        row: ExchangeAccount,
        exchange: ExchangeInfo,
        *,
        include_secret: bool,
    ) -> ExchangeAccountConfig:
        """把账户 ORM 行转换为 DTO。"""
        return ExchangeAccountConfig(
            exchange=self._to_exchange(exchange, include_secret=include_secret),
            id=row.id,
            account_code=row.account_code,
            account_name=row.account_name,
            account_type=row.account_type,
            margin_mode=row.margin_mode,
            position_mode=row.position_mode,
            demo_balance=row.demo_balance or Decimal("0"),
            enabled=row.enabled,
            trading_enabled=row.trading_enabled,
            is_default=row.is_default,
            extra=_loads(row.extra_json),
        )


def _to_balance(value: Decimal | str | float | None) -> Decimal:
    """把外部金额输入解析为 ``Decimal``；非法输入抛出 ``ValueError``。"""
    if value is None:
        return Decimal("0")
    try:
        return Decimal(str(value)).quantize(Decimal("1e-18"))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"金额格式不正确: {value!r}") from exc


def _loads(raw: str) -> dict[str, Any]:
    """安全解析扩展 JSON。"""
    try:
        value = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


__all__ = ["ExchangeRepository"]
