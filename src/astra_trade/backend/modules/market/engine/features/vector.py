"""统一特征规格（FeatureSpec）与命名空间特征向量（FeatureVector）。"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

FeatureDType = Literal["float", "bool", "str", "object"]


@dataclass(frozen=True, slots=True)
class FeatureSpec:
    """单个因子的元数据定义。"""

    key: str
    dtype: FeatureDType
    min_bars: int
    description: str
    digest_default: bool = False


@dataclass(frozen=True, slots=True)
class FeatureVector:
    """一次截面计算产出的扁平命名空间特征向量。

    键名遵循 ``{timeframe}.{namespace}.{feature}``（如 ``4h.talib.rsi14``）
    或 ``sym.{namespace}.{feature}``（如 ``sym.structure.regime``）。
    """

    symbol: str
    as_of_ms: int
    values: Mapping[str, Any] = field(default_factory=dict)
    provider_versions: Mapping[str, str] = field(default_factory=dict)

    def get(self, key: str, default: Any = None) -> Any:
        """读取原始特征值。"""
        return self.values.get(key, default)

    def has(self, key: str) -> bool:
        """判断特征键存在且非空。"""
        return self.values.get(key) is not None

    def get_float(self, key: str) -> float | None:
        """以 float 读取数值型特征，缺失或非有限值返回 None。"""
        val = self.values.get(key)
        if val is None or isinstance(val, bool):
            return None
        try:
            num = float(val)
        except (TypeError, ValueError):
            return None
        if num != num or num in (float("inf"), float("-inf")):
            return None
        return num

    def get_bool(self, key: str, default: bool = False) -> bool:
        """以 bool 读取布尔型特征。"""
        val = self.values.get(key)
        if val is None:
            return default
        return bool(val)

    def get_str(self, key: str, default: str = "") -> str:
        """以 str 读取字符串型特征。"""
        val = self.values.get(key)
        if val is None:
            return default
        return str(val)

    def digest(self, whitelist: Iterable[str] | None = None) -> dict[str, dict[str, Any]]:
        """提取精简特征摘要（按周期/域分组），供 LLM 上下文与日志留档使用。"""
        allowed = set(whitelist) if whitelist is not None else None
        grouped: dict[str, dict[str, Any]] = {}
        for key, value in self.values.items():
            if value is None:
                continue
            if allowed is not None and key not in allowed:
                continue
            # 复杂结构列表（如全部支撑阻力区）不直接塞进轻量摘要，避免 token 膨胀。
            if isinstance(value, (list, tuple, dict)):
                continue
            parts = key.split(".", 2)
            if len(parts) == 3:
                scope, namespace, name = parts
                bucket = scope if scope != "sym" else namespace
                field_name = name
            else:
                bucket = "other"
                field_name = key
            if isinstance(value, float):
                grouped.setdefault(bucket, {})[field_name] = round(value, 6)
            else:
                grouped.setdefault(bucket, {})[field_name] = value
        return grouped


__all__ = ["FeatureDType", "FeatureSpec", "FeatureVector"]
