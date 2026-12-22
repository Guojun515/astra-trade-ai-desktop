"""可修改系统参数的声明式规格与风险方向判定。"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any, Literal

SettingScope = Literal["global", "account", "symbol"]
SettingType = Literal["bool", "int", "decimal", "enum", "list", "str"]
RiskDirection = Literal["higher_riskier", "lower_riskier", "neutral", "enable_riskier"]


class RiskLevel(StrEnum):
    """参数变更所需的确认级别。"""

    L1 = "L1"
    L2 = "L2"
    L3 = "L3"
    L4 = "L4"


_LEVEL_ORDER: dict[RiskLevel, int] = {
    RiskLevel.L1: 1,
    RiskLevel.L2: 2,
    RiskLevel.L3: 3,
    RiskLevel.L4: 4,
}

_TRUE_VALUES = {"1", "true", "yes", "on"}
_FALSE_VALUES = {"0", "false", "no", "off"}


@dataclass(frozen=True, slots=True)
class SettingSpec:
    """单个可修改系统参数的声明式规格。"""

    key: str
    scope: SettingScope
    type: SettingType
    title: str
    description: str
    constraints: Mapping[str, Any] = field(default_factory=dict)
    risk_direction: RiskDirection = "neutral"
    level_tighten: RiskLevel = RiskLevel.L2
    level_loosen: RiskLevel = RiskLevel.L3
    locked: bool = False
    reader: str = ""
    writer: str = ""
    requires_reload: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """转为可直接序列化的参数说明字典。"""
        return {
            "key": self.key,
            "scope": self.scope,
            "type": self.type,
            "title": self.title,
            "description": self.description,
            "constraints": dict(self.constraints),
            "risk_direction": self.risk_direction,
            "level_tighten": self.level_tighten.value,
            "level_loosen": self.level_loosen.value,
            "locked": self.locked,
            "reader": self.reader,
            "writer": self.writer,
            "requires_reload": list(self.requires_reload),
        }


def _parse_bool(value: Any) -> bool:
    """把布尔或常见字符串布尔值规范化为 ``bool``。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in _TRUE_VALUES:
            return True
        if lowered in _FALSE_VALUES:
            return False
    raise ValueError(f"布尔值格式非法: {value!r}")


def _parse_decimal(value: Any) -> Decimal:
    """把数值输入解析为非有限值会被拒绝的 ``Decimal``。"""
    if isinstance(value, bool):
        raise ValueError(f"数值格式非法: {value!r}")
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"数值格式非法: {value!r}") from exc
    if not parsed.is_finite():
        raise ValueError(f"数值不能为 NaN 或无穷: {value!r}")
    return parsed


def validate_setting_value(spec: SettingSpec, value: Any) -> Any:
    """校验并规范化参数值。

    Raises:
        ValueError: 参数已锁定、类型不符或超出声明约束。
    """
    if spec.locked:
        raise ValueError(f"参数 {spec.key} 已锁定，禁止修改")
    constraints = spec.constraints
    if spec.type == "bool":
        return _parse_bool(value)
    if spec.type == "int":
        if isinstance(value, bool):
            raise ValueError(f"参数 {spec.key} 需要整数: {value!r}")
        try:
            parsed_int = int(str(value).strip())
        except (TypeError, ValueError) as exc:
            raise ValueError(f"参数 {spec.key} 需要整数: {value!r}") from exc
        if "min" in constraints and parsed_int < int(constraints["min"]):
            raise ValueError(f"参数 {spec.key} 不能小于 {constraints['min']}: {parsed_int}")
        if "max" in constraints and parsed_int > int(constraints["max"]):
            raise ValueError(f"参数 {spec.key} 不能大于 {constraints['max']}: {parsed_int}")
        return parsed_int
    if spec.type == "decimal":
        parsed_dec = _parse_decimal(value)
        if "min" in constraints and parsed_dec < _parse_decimal(constraints["min"]):
            raise ValueError(f"参数 {spec.key} 不能小于 {constraints['min']}: {parsed_dec}")
        if "max" in constraints and parsed_dec > _parse_decimal(constraints["max"]):
            raise ValueError(f"参数 {spec.key} 不能大于 {constraints['max']}: {parsed_dec}")
        return parsed_dec
    if spec.type == "enum":
        allowed = [str(item) for item in constraints.get("enum", ())]
        raw = str(value).strip()
        if raw not in allowed:
            raise ValueError(f"参数 {spec.key} 必须是 {'/'.join(allowed)} 之一: {value!r}")
        return raw
    if spec.type == "list":
        if not isinstance(value, (list, tuple)):
            raise ValueError(f"参数 {spec.key} 需要列表: {value!r}")
        items = [str(item).strip() for item in value if str(item).strip()]
        if "min_items" in constraints and len(items) < int(constraints["min_items"]):
            raise ValueError(f"参数 {spec.key} 至少需要 {constraints['min_items']} 项")
        if "max_items" in constraints and len(items) > int(constraints["max_items"]):
            raise ValueError(f"参数 {spec.key} 最多允许 {constraints['max_items']} 项")
        return items
    if spec.type == "str":
        normalized = str(value).strip()
        if "min_length" in constraints and len(normalized) < int(constraints["min_length"]):
            raise ValueError(f"参数 {spec.key} 长度不能小于 {constraints['min_length']}")
        if "max_length" in constraints and len(normalized) > int(constraints["max_length"]):
            raise ValueError(f"参数 {spec.key} 长度不能大于 {constraints['max_length']}")
        return normalized
    raise ValueError(f"不支持的参数类型: {spec.type}")


def _risk_rank(spec: SettingSpec, value: Any) -> Decimal:
    """把取值映射为可比较的风险等级序号。"""
    constraints = spec.constraints
    raw = str(value).strip()
    risk_levels = constraints.get("risk_levels")
    if isinstance(risk_levels, Mapping):
        if raw not in risk_levels:
            raise ValueError(f"参数 {spec.key} 的取值不在风险映射中: {value!r}")
        return _parse_decimal(risk_levels[raw])
    risk_order = constraints.get("risk_order")
    if isinstance(risk_order, Sequence) and not isinstance(risk_order, (str, bytes)):
        order = [str(item) for item in risk_order]
        if raw not in order:
            raise ValueError(f"参数 {spec.key} 的取值不在风险顺序中: {value!r}")
        return Decimal(order.index(raw))
    return _parse_decimal(value)


def classify_change(spec: SettingSpec, old_value: Any, new_value: Any) -> RiskLevel:
    """根据声明表与新旧值判定单项修改的风险级别。

    - 锁定参数或声明了 L4 边界的参数一律返回 ``L4``；
    - 中性参数按 ``level_tighten`` 处理；
    - 放宽风险（数值朝更高风险方向变化、开启风险开关、枚举切到更高风险档位）
      返回 ``level_loosen``，收紧风险返回 ``level_tighten``。
    """
    if spec.locked or RiskLevel.L4 in {spec.level_tighten, spec.level_loosen}:
        return RiskLevel.L4
    normalized_new = validate_setting_value(spec, new_value)
    normalized_old = validate_setting_value(spec, old_value)
    if normalized_old == normalized_new:
        return spec.level_tighten
    if spec.risk_direction == "neutral":
        return spec.level_tighten
    if spec.risk_direction == "enable_riskier":
        return spec.level_loosen if normalized_new else spec.level_tighten
    old_rank = _risk_rank(spec, normalized_old)
    new_rank = _risk_rank(spec, normalized_new)
    if spec.risk_direction == "higher_riskier":
        riskier = new_rank > old_rank
    else:
        riskier = new_rank < old_rank
    return spec.level_loosen if riskier else spec.level_tighten


def classify_changes(changes: Iterable[tuple[SettingSpec, Any, Any]]) -> RiskLevel:
    """对批量变更取最高风险级别；无变更时返回 ``L1``。"""
    highest = RiskLevel.L1
    has_change = False
    for spec, old_value, new_value in changes:
        has_change = True
        level = classify_change(spec, old_value, new_value)
        if _LEVEL_ORDER[level] > _LEVEL_ORDER[highest]:
            highest = level
    return highest if has_change else RiskLevel.L1


__all__ = [
    "RiskDirection",
    "RiskLevel",
    "SettingScope",
    "SettingSpec",
    "SettingType",
    "classify_change",
    "classify_changes",
    "validate_setting_value",
]
