"""对话写操作提案状态机：payload_hash 防篡改、账户切换失效与幂等执行。"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from astra_trade.backend.modules.agent.chat.common import is_chat_action_allowed
from astra_trade.backend.modules.agent.chat.service.permission_service import (
    ChatRateAndBudgetGuard,
    RiskLevelCode,
)
from astra_trade.common.utils.ids import new_id
from astra_trade.common.utils.time import utc_now_ms

DEFAULT_ACTION_TTL_MS = 10 * 60 * 1000
ActionExecutor = Callable[[str, Mapping[str, Any]], Awaitable[dict[str, Any]]]


class ActionStateError(ValueError):
    """提案状态非法、哈希不匹配、账户已变更或已过期。"""


def compute_payload_hash(payload: Mapping[str, Any]) -> str:
    """计算规范化提案载荷 SHA-256 指纹（用于防止卡片与执行内容不一致）。"""
    canonical = json.dumps(dict(payload), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(slots=True)
class ActionRecord:
    """单个写操作提案记录。"""

    action_id: str
    session_id: str
    action_type: str
    risk_level: RiskLevelCode
    payload: dict[str, Any]
    payload_hash: str
    status: str = "pending"
    preview: dict[str, Any] = field(default_factory=dict)
    exchange_id: int = 0
    account_id: int = 0
    trade_env: str = "demo"
    reason: str = ""
    external_context: bool = False
    result: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    expires_at_ms: int = 0
    confirmed_at_ms: int | None = None
    executed_at_ms: int | None = None
    created_at_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        """转为前端卡片可直接消费的字典。"""
        return {
            "action_id": self.action_id,
            "session_id": self.session_id,
            "action_type": self.action_type,
            "risk_level": self.risk_level,
            "status": self.status,
            "payload": self.payload,
            "payload_hash": self.payload_hash,
            "preview": self.preview,
            "exchange_id": self.exchange_id,
            "account_id": self.account_id,
            "trade_env": self.trade_env,
            "reason": self.reason,
            "external_context": self.external_context,
            "result": self.result,
            "error": self.error,
            "expires_at_ms": self.expires_at_ms,
            "confirmed_at_ms": self.confirmed_at_ms,
            "executed_at_ms": self.executed_at_ms,
            "created_at_ms": self.created_at_ms,
        }


class ChatActionManager:
    """管理对话提案完整生命周期（支持幂等执行与 ``unknown`` 不自动重试）。"""

    def __init__(
        self,
        *,
        guard: ChatRateAndBudgetGuard | None = None,
        ttl_ms: int = DEFAULT_ACTION_TTL_MS,
    ) -> None:
        """创建提案管理器。"""
        self._guard = guard or ChatRateAndBudgetGuard()
        self._ttl_ms = ttl_ms
        self._actions: dict[str, ActionRecord] = {}
        self._session_grants: dict[str, set[str]] = {}

    def get(self, action_id: str) -> ActionRecord | None:
        """按 ID 查询提案。"""
        return self._actions.get(action_id)

    def session_grants(self, session_id: str) -> set[str]:
        """返回指定会话的临时授权动作集合。"""
        return set(self._session_grants.get(session_id, set()))

    def grant_for_session(
        self, session_id: str, action_type: str, *, risk_level: RiskLevelCode
    ) -> None:
        """授予会话级临时允许（仅限 L1 / L2）。"""
        if risk_level not in {"L1", "L2"}:
            raise ActionStateError("会话级临时授权仅支持 L1/L2 操作")
        self._session_grants.setdefault(session_id, set()).add(action_type)

    def clear_session_grants(self, session_id: str) -> None:
        """清空会话级临时授权（切账户/结束会话时调用）。"""
        self._session_grants.pop(session_id, None)

    def propose(
        self,
        *,
        session_id: str,
        action_type: str,
        risk_level: RiskLevelCode,
        payload: Mapping[str, Any],
        preview: Mapping[str, Any] | None = None,
        exchange_id: int = 0,
        account_id: int = 0,
        trade_env: str = "demo",
        reason: str = "",
        external_context: bool = False,
        trust: str = "builtin",
        now_ms: int | None = None,
    ) -> ActionRecord:
        """创建待确认提案（强制白名单、L4 禁止与 L3 频率上限）。"""
        if not is_chat_action_allowed(action_type, trust=trust):
            raise ActionStateError(f"动作不允许进入对话提案白名单: {action_type}")
        if risk_level == "L4":
            raise ActionStateError("L4 操作禁止生成提案")
        now = now_ms if now_ms is not None else utc_now_ms()
        if risk_level == "L3":
            self._guard.check_l3_rate(session_id, now_ms=now)
            self._guard.record_l3(session_id, now_ms=now)

        data = dict(payload)
        record = ActionRecord(
            action_id=new_id("act"),
            session_id=session_id,
            action_type=action_type,
            risk_level=risk_level,
            payload=data,
            payload_hash=compute_payload_hash(data),
            status="pending",
            preview=dict(preview or {}),
            exchange_id=exchange_id,
            account_id=account_id,
            trade_env=trade_env,
            reason=reason,
            external_context=external_context,
            expires_at_ms=now + self._ttl_ms,
            created_at_ms=now,
        )
        self._actions[record.action_id] = record
        return record

    def reject(self, action_id: str, *, reason: str = "") -> ActionRecord:
        """拒绝待确认提案。"""
        record = self._require(action_id)
        if record.status != "pending":
            raise ActionStateError(f"提案当前状态不可拒绝: {record.status}")
        record.status = "rejected"
        record.reason = reason or record.reason
        return record

    def supersede(
        self,
        action_id: str,
        *,
        new_payload: Mapping[str, Any],
        preview: Mapping[str, Any] | None = None,
        now_ms: int | None = None,
    ) -> ActionRecord:
        """就地编辑参数后作废旧提案并生成新提案。"""
        old = self._require(action_id)
        if old.status != "pending":
            raise ActionStateError(f"提案当前状态不可编辑: {old.status}")
        old.status = "superseded"
        return self.propose(
            session_id=old.session_id,
            action_type=old.action_type,
            risk_level=old.risk_level,
            payload=new_payload,
            preview=preview or old.preview,
            exchange_id=old.exchange_id,
            account_id=old.account_id,
            trade_env=old.trade_env,
            reason=old.reason,
            external_context=old.external_context,
            now_ms=now_ms,
        )

    def expire_stale(self, *, now_ms: int | None = None) -> int:
        """批量标记超时提案为 ``expired``。"""
        now = now_ms if now_ms is not None else utc_now_ms()
        count = 0
        for record in self._actions.values():
            if record.status == "pending" and record.expires_at_ms and now > record.expires_at_ms:
                record.status = "expired"
                count += 1
        return count

    async def confirm_and_execute(
        self,
        action_id: str,
        *,
        payload_hash: str,
        current_account_id: int,
        current_trade_env: str,
        expected_live_phrase: str = "",
        confirm_phrase: str = "",
        allow_for_session: bool = False,
        executor: ActionExecutor,
        now_ms: int | None = None,
    ) -> ActionRecord:
        """校验内容哈希、超时、账户归属与实盘确认短语后幂等执行。"""
        record = self._require(action_id)
        if record.status == "succeeded":
            return record
        if record.status == "unknown":
            raise ActionStateError("提案执行状态未知（unknown），禁止自动重试")
        if record.status != "pending":
            raise ActionStateError(f"提案当前状态不可确认: {record.status}")

        now = now_ms if now_ms is not None else utc_now_ms()
        if record.expires_at_ms and now > record.expires_at_ms:
            record.status = "expired"
            raise ActionStateError("提案已超时失效，请重新发起")

        if current_account_id != record.account_id or current_trade_env != record.trade_env:
            record.status = "expired"
            raise ActionStateError("当前账户已切换，提案已失效")

        if payload_hash != record.payload_hash:
            raise ActionStateError("提案内容已变更（payload_hash 不匹配），拒绝执行")

        if (
            record.trade_env == "live"
            and record.risk_level == "L3"
            and expected_live_phrase
            and confirm_phrase.strip() != expected_live_phrase.strip()
        ):
            raise ActionStateError("实盘 L3 确认短语不匹配，拒绝执行")

        record.status = "confirmed"
        record.confirmed_at_ms = now
        if allow_for_session and record.risk_level in {"L1", "L2"}:
            self.grant_for_session(
                record.session_id,
                record.action_type,
                risk_level=record.risk_level,
            )

        record.status = "executing"
        try:
            res = await executor(record.action_id, record.payload)
        except TimeoutError as exc:
            record.status = "unknown"
            record.error = f"执行超时，状态未知：{exc}"
            return record
        except Exception as exc:
            record.status = "failed"
            record.error = str(exc)
            return record

        record.status = "succeeded"
        record.result = dict(res)
        record.executed_at_ms = utc_now_ms()
        return record

    def _require(self, action_id: str) -> ActionRecord:
        record = self._actions.get(action_id)
        if record is None:
            raise ActionStateError(f"提案不存在: {action_id}")
        return record


__all__ = [
    "DEFAULT_ACTION_TTL_MS",
    "ActionExecutor",
    "ActionRecord",
    "ActionStateError",
    "ChatActionManager",
    "compute_payload_hash",
]
