"""Agent 决策与行情分析契约。

LLM 输出必须先经过 Pydantic 校验，交易工具只接受结构化决策，
禁止把任意文本直接传给交易执行层。
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator


class AgentAction(StrEnum):
    """Agent 可执行的动作。"""

    HOLD = "hold"
    OPEN_DIRECT = "open_direct"
    CREATE_GRID = "create_grid"
    UPDATE_STRATEGY = "update_strategy"
    CLOSE_POSITION = "close_position"
    STOP_STRATEGY = "stop_strategy"
    EARLY_EXIT = "early_exit"


# 只能取正数的数值参数：模型有时用 0 占位，统一按「未提供」处理。
_ZERO_PLACEHOLDER_FIELDS = (
    "amount",
    "leverage",
    "lower_price",
    "upper_price",
    "grid_count",
    "quantity_per_grid",
    "stop_atr_multiplier",
)
# 模型偶发把只读行情查询参数带入已含 action 的决策对象；无害剥离以避免误杀。
_HARMLESS_QUERY_FIELDS = ("timeframe", "period", "interval")

# Pydantic 错误类型 → 中文提示模板；未收录的保留原始消息。
_ERROR_TEMPLATES = {
    "missing": "缺少该字段",
    "greater_than": "必须大于 {gt}",
    "greater_than_equal": "必须大于等于 {ge}",
    "less_than": "必须小于 {lt}",
    "less_than_equal": "必须小于等于 {le}",
    "string_too_long": "长度不能超过 {max_length}",
    "string_too_short": "长度不能少于 {min_length}",
    "literal_error": "取值必须是 {expected}",
    "extra_forbidden": "不是决策允许的字段",
    "float_parsing": "必须是数字",
    "int_parsing": "必须是整数",
}


class MarketAnalysis(BaseModel):
    """市场分析结果。"""

    model_config = ConfigDict(extra="forbid")

    symbol: str = Field(min_length=1, max_length=64)
    trend: Literal["bullish", "bearish", "sideways", "volatile"] = "sideways"
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    summary: str = Field(default="", max_length=4000)
    key_points: list[str] = Field(default_factory=list, max_length=20)


class AgentDecision(BaseModel):
    """AI 交易决策。

    所有字段均有默认值，模型只需要输出必要字段；未知字段直接拒绝，
    避免模型输出被静默忽略后仍执行交易。
    """

    model_config = ConfigDict(extra="forbid")

    action: AgentAction = AgentAction.HOLD
    symbol: str = Field(default="", max_length=64)
    strategy_id: str | None = None
    analysis: str = Field(default="", max_length=8000)
    reason: str = Field(default="", max_length=4000)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)

    # DIRECT 参数
    direction: Literal["long", "short"] | None = None
    amount: float | None = Field(default=None, gt=0, le=1_000_000)
    leverage: int | None = Field(default=None, ge=1, le=125)
    # 候选信号复核参数（setup_candidate 轮次由执行层按风险预算反算张数，模型只需给 size_factor）
    signal_id: str | None = Field(default=None, max_length=64)
    size_factor: float | None = Field(default=None, ge=0.25, le=1.0)

    # GRID 参数
    grid_mode: Literal["NEUTRAL", "LONG", "SHORT"] | None = None
    lower_price: float | None = Field(default=None, gt=0)
    upper_price: float | None = Field(default=None, gt=0)
    grid_count: int | None = Field(default=None, ge=2, le=200)
    quantity_per_grid: float | None = Field(default=None, gt=0)
    stop_atr_multiplier: float | None = Field(default=None, gt=0, le=20)

    @field_validator("symbol")
    @classmethod
    def _normalize_symbol(cls, value: str) -> str:
        """统一交易对大小写。"""
        return value.strip().upper()

    @model_validator(mode="before")
    @classmethod
    def _drop_zero_placeholders(cls, data: Any) -> Any:
        """把 0 占位参数视为未提供。

        模型经常照抄决策模板，用 0 填充与当前动作无关的
        ``amount``、网格价格等字段。这些参数取 0 本身没有业务含义，
        因此在校验前统一按缺失处理：既保留字段级「必须大于 0」的约束，
        也不会让占位值导致整条决策被拒。
        """
        if not isinstance(data, dict):
            return data
        cleaned = dict(data)
        if "action" in cleaned:
            # 仅在明确给出 action 时剥离查询残留字段，避免漏写 tool 包装的查询对象被当成默认 hold。
            for key in _HARMLESS_QUERY_FIELDS:
                cleaned.pop(key, None)
        for key in _ZERO_PLACEHOLDER_FIELDS:
            if key in cleaned and _is_zero(cleaned[key]):
                cleaned[key] = None
        return cleaned

    @model_validator(mode="after")
    def _validate_action_payload(self) -> AgentDecision:
        """按动作校验必填参数，避免不完整决策进入执行层。"""
        if self.action is AgentAction.HOLD:
            return self
        strategy_actions = {
            AgentAction.UPDATE_STRATEGY,
            AgentAction.CLOSE_POSITION,
            AgentAction.STOP_STRATEGY,
            AgentAction.EARLY_EXIT,
        }
        if self.action in strategy_actions:
            if not self.strategy_id:
                raise ValueError(f"{self.action.value} 需要 strategy_id")
            return self
        if not self.symbol:
            raise ValueError("交易类动作必须提供 symbol")
        if self.action is AgentAction.OPEN_DIRECT:
            if self.signal_id:
                missing = _missing_names(("direction", self.direction))
                if missing:
                    raise ValueError(f"候选复核 open_direct 需要有效的 {missing}")
            else:
                missing = _missing_names(
                    ("direction", self.direction),
                    ("amount", self.amount),
                    ("leverage", self.leverage),
                )
                if missing:
                    raise ValueError(f"open_direct 需要有效的 {missing}（数值必须大于 0）")
        if self.action is AgentAction.CREATE_GRID:
            missing = _missing_names(
                ("grid_mode", self.grid_mode),
                ("lower_price", self.lower_price),
                ("upper_price", self.upper_price),
                ("grid_count", self.grid_count),
                ("quantity_per_grid", self.quantity_per_grid),
            )
            if missing:
                raise ValueError(f"create_grid 需要有效的 {missing}（价格与数量必须大于 0）")
            if (
                self.lower_price is not None
                and self.upper_price is not None
                and self.lower_price >= self.upper_price
            ):
                raise ValueError("网格下限必须小于上限")
        return self


def _is_zero(value: object) -> bool:
    """判断数值占位符是否为 0（兼容 ``0``、``0.0`` 与字符串 ``"0"``）。"""
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return value == 0
    if isinstance(value, str):
        try:
            return Decimal(value.strip()) == 0
        except (InvalidOperation, ValueError):
            return False
    return False


def _missing_names(*fields: tuple[str, object]) -> str:
    """把缺失字段名拼成中文顿号列表。"""
    return "、".join(name for name, value in fields if value is None)


def format_decision_error(exc: ValidationError) -> str:
    """把 Pydantic 校验错误压缩成一句中文，便于在动态流里展示。

    Args:
        exc: ``AgentDecision.model_validate`` 抛出的校验异常。

    Returns:
        形如 ``amount 必须大于 0；grid_count 必须大于等于 2`` 的一句话；
        未知错误保留 Pydantic 原始消息。
    """
    parts: list[str] = []
    for error in exc.errors():
        field = ".".join(str(item) for item in error.get("loc", ()) if item != "body")
        message = _error_message(error)
        parts.append(f"{field} {message}" if field else message)
    return "；".join(parts) or "未知校验错误"


def _error_message(error: Mapping[str, Any]) -> str:
    """把单条 Pydantic 错误翻译为中文。"""
    template = _ERROR_TEMPLATES.get(str(error.get("type") or ""))
    if template is not None:
        context = error.get("ctx") or {}
        try:
            return template.format(**context)
        except (KeyError, IndexError):
            pass
    return str(error.get("msg") or "").removeprefix("Value error, ")


__all__ = [
    "AgentAction",
    "AgentDecision",
    "MarketAnalysis",
    "format_decision_error",
]
