"""对话三档权限求值器（read_only / ask / auto）与预算频率限制器。"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from astra_trade.backend.modules.agent.chat.common import L4_BLOCKED_ACTIONS
from astra_trade.common.utils.time import utc_now_ms

PermissionMode = Literal["read_only", "ask", "auto"]
RiskLevelCode = Literal["L0", "L1", "L2", "L3", "L4"]
PolicyOutcome = Literal["allow", "ask", "deny"]

VALID_PERMISSION_MODES: frozenset[str] = frozenset({"read_only", "ask", "auto"})


def normalize_permission_mode(value: str | None) -> PermissionMode:
    """规范化权限档位，未知值安全回落为 ``ask``。"""
    raw = (value or "ask").strip().lower()
    if raw == "read_only":
        return "read_only"
    if raw == "auto":
        return "auto"
    return "ask"


@dataclass(frozen=True, slots=True)
class PermissionDecision:
    """权限求值结论。"""

    outcome: PolicyOutcome
    reason: str
    risk_level: RiskLevelCode
    downgraded_by_external: bool = False
    requires_live_phrase: bool = False


def evaluate_permission(
    *,
    mode: PermissionMode,
    risk_level: RiskLevelCode,
    action_type: str,
    trust: str = "builtin",
    tool_overrides: Mapping[str, str] | None = None,
    session_grants: Collection[str] = (),
    has_external_content: bool = False,
    trade_env: str = "demo",
) -> PermissionDecision:
    """按严格优先级求值单次工具/提案权限。

    优先级（从高到低）：
    ``L4 硬禁止 > 外部工具写禁止 > read_only 全禁写 > 外部内容污染降级(ask)
      > 工具级 Allow/Ask/Deny > 会话级临时授权(仅 L1/L2) > 三档快捷模式默认值``。
    """
    action = (action_type or "").strip()

    # 1. L4 硬底线：任何档位、规则或授权均不可放开
    if risk_level == "L4" or action in L4_BLOCKED_ACTIONS:
        return PermissionDecision(
            outcome="deny",
            reason="L4 安全底线禁止执行",
            risk_level="L4",
        )

    # 2. 只读模式：仅放行 L0
    if risk_level == "L0":
        return PermissionDecision(outcome="allow", reason="只读操作自动允许", risk_level="L0")

    if mode == "read_only":
        return PermissionDecision(
            outcome="deny",
            reason="当前处于只读模式，禁止写操作与副作用",
            risk_level=risk_level,
        )

    # 3. 外部工具（MCP 等）写操作硬隔离
    if trust != "builtin":
        return PermissionDecision(
            outcome="deny",
            reason="外部工具禁止执行受控写操作",
            risk_level=risk_level,
        )

    requires_live_phrase = trade_env == "live" and risk_level == "L3"

    # 4. 外部内容污染自动降级：防止提示词注入绕过人工确认
    if has_external_content:
        return PermissionDecision(
            outcome="ask",
            reason="本轮上下文包含外部内容（网页/文件/MCP），已自动降级为人工确认",
            risk_level=risk_level,
            downgraded_by_external=True,
            requires_live_phrase=requires_live_phrase,
        )

    # 5. 工具级 Allow / Ask / Deny 覆写
    if tool_overrides:
        override = str(tool_overrides.get(action) or "").strip().lower()
        if override == "deny":
            return PermissionDecision(
                outcome="deny",
                reason=f"规则表已禁止 {action}",
                risk_level=risk_level,
            )
        if override == "ask":
            return PermissionDecision(
                outcome="ask",
                reason=f"规则表要求确认 {action}",
                risk_level=risk_level,
                requires_live_phrase=requires_live_phrase,
            )
        if override == "allow":
            return PermissionDecision(
                outcome="allow",
                reason=f"规则表已允许 {action}",
                risk_level=risk_level,
            )

    # 6. 会话级临时授权（仅限 L1 / L2）
    if risk_level in {"L1", "L2"} and action in session_grants:
        return PermissionDecision(
            outcome="allow",
            reason="已获本会话临时授权",
            risk_level=risk_level,
        )

    # 7. 三档快捷模式默认值（read_only 已在上方处理）
    if mode == "auto":
        return PermissionDecision(
            outcome="allow",
            reason="auto 模式自动执行（受风控预检与频率上限约束）",
            risk_level=risk_level,
        )

    # ask 模式（默认）：L1 自动允许，L2 / L3 卡片确认
    if risk_level == "L1":
        return PermissionDecision(
            outcome="allow",
            reason="ask 模式下本地低风险操作自动允许",
            risk_level="L1",
        )
    return PermissionDecision(
        outcome="ask",
        reason="ask 模式需人工确认后执行",
        risk_level=risk_level,
        requires_live_phrase=requires_live_phrase,
    )


def on_account_switch_permission(
    current_mode: PermissionMode,
    *,
    previous_account_id: int,
    new_account_id: int,
    new_trade_env: str = "demo",
) -> tuple[PermissionMode, bool]:
    """切换账户时清空临时授权；切入实盘且原为 ``auto`` 时自动回落到 ``ask``。

    Returns:
        ``(new_mode, downgraded)``。
    """
    if previous_account_id == new_account_id:
        return current_mode, False
    if new_trade_env == "live" and current_mode == "auto":
        return "ask", True
    return current_mode, False


class BudgetExceededError(RuntimeError):
    """超出对话频率或 Token 预算上限。"""


@dataclass(slots=True)
class ChatLimits:
    """对话预算与频率上限配置。"""

    daily_token_budget: int = 0
    session_token_budget: int = 0
    max_tool_calls_per_turn: int = 12
    max_l3_per_hour: int = 10
    retention_days_attachments: int = 30
    retention_days_datasets: int = 7
    retention_days_exports: int = 30
    default_permission_mode: PermissionMode = "ask"
    privacy_local_only: bool = False
    privacy_mask_amounts: bool = False

    def to_dict(self) -> dict[str, Any]:
        """转为可序列化字典。"""
        return {
            "daily_token_budget": self.daily_token_budget,
            "session_token_budget": self.session_token_budget,
            "max_tool_calls_per_turn": self.max_tool_calls_per_turn,
            "max_l3_per_hour": self.max_l3_per_hour,
            "retention_days": {
                "attachments": self.retention_days_attachments,
                "datasets": self.retention_days_datasets,
                "exports": self.retention_days_exports,
            },
            "default_permission_mode": self.default_permission_mode,
            "privacy_local_only": self.privacy_local_only,
            "privacy_mask_amounts": self.privacy_mask_amounts,
        }


class ChatRateAndBudgetGuard:
    """内存中轻量跟踪每小时 L3 提案频次、单会话与每日 Token 预算。"""

    def __init__(self, limits: ChatLimits | None = None) -> None:
        """创建限制器。"""
        self.limits = limits or ChatLimits()
        self._l3_timestamps: dict[str, list[int]] = defaultdict(list)
        self._daily_tokens: dict[str, int] = defaultdict(int)

    def check_l3_rate(self, session_id: str, *, now_ms: int | None = None) -> None:
        """校验单会话每小时 L3 提案/执行频次未超限。"""
        now = now_ms if now_ms is not None else utc_now_ms()
        cutoff = now - 3600 * 1000
        bucket = [ts for ts in self._l3_timestamps[session_id] if ts >= cutoff]
        self._l3_timestamps[session_id] = bucket
        if self.limits.max_l3_per_hour > 0 and len(bucket) >= self.limits.max_l3_per_hour:
            raise BudgetExceededError(
                f"当前会话每小时 L3 操作已达上限（{self.limits.max_l3_per_hour} 次）"
            )

    def record_l3(self, session_id: str, *, now_ms: int | None = None) -> None:
        """记录一次 L3 提案/执行时间戳。"""
        now = now_ms if now_ms is not None else utc_now_ms()
        self._l3_timestamps[session_id].append(now)

    def check_tool_calls(self, count: int) -> None:
        """校验单轮工具调用次数上限。"""
        if self.limits.max_tool_calls_per_turn > 0 and count >= self.limits.max_tool_calls_per_turn:
            raise BudgetExceededError(
                f"单轮工具调用已达上限（{self.limits.max_tool_calls_per_turn} 次）"
            )

    def check_token_budget(
        self,
        *,
        day_key: str,
        session_tokens_used: int,
    ) -> list[str]:
        """检查每日与单会话 Token 预算，返回超额提醒列表。"""
        warnings: list[str] = []
        if (
            self.limits.session_token_budget > 0
            and session_tokens_used >= self.limits.session_token_budget
        ):
            warnings.append(
                f"当前会话 Token 已达预算上限（{session_tokens_used}/{self.limits.session_token_budget}）"
            )
        daily_used = self._daily_tokens.get(day_key, 0)
        if self.limits.daily_token_budget > 0 and daily_used >= self.limits.daily_token_budget:
            warnings.append(
                f"今日对话 Token 已达预算上限（{daily_used}/{self.limits.daily_token_budget}）"
            )
        return warnings

    def add_daily_tokens(self, day_key: str, tokens: int) -> int:
        """累加当日 Token 消耗。"""
        self._daily_tokens[day_key] += max(0, int(tokens))
        return self._daily_tokens[day_key]


__all__ = [
    "VALID_PERMISSION_MODES",
    "BudgetExceededError",
    "ChatLimits",
    "ChatRateAndBudgetGuard",
    "PermissionDecision",
    "PermissionMode",
    "PolicyOutcome",
    "RiskLevelCode",
    "evaluate_permission",
    "normalize_permission_mode",
    "on_account_switch_permission",
]
