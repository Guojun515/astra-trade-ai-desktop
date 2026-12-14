"""提示词片段定义与声明式生效条件求值。"""

from __future__ import annotations

import hashlib
from collections.abc import Collection
from dataclasses import dataclass
from enum import StrEnum


class PromptKind(StrEnum):
    """提示词片段分类（按组合顺序排列）。"""

    ROLE = "role"
    POLICY = "policy"
    CAPABILITY = "capability"
    SCENARIO = "scenario"
    OUTPUT = "output"


KIND_PRIORITY: dict[PromptKind, int] = {
    PromptKind.ROLE: 10,
    PromptKind.POLICY: 20,
    PromptKind.CAPABILITY: 30,
    PromptKind.SCENARIO: 40,
    PromptKind.OUTPUT: 50,
}


class PromptEditableMode(StrEnum):
    """用户覆盖内置提示词时的合并模式。"""

    REPLACE = "replace"
    APPEND = "append"


@dataclass(frozen=True, slots=True)
class PromptSection:
    """单个可组合的提示词片段。

    Attributes:
        key: 唯一标识键，如 ``decision.role``。
        target: 使用方标识，如 ``agent.decision``、``intel.tagging``。
        kind: 片段分类，决定拼接层级。
        order: 同类片段内的排序权重（升序）。
        template: 正文模板，使用 ``string.Template`` 占位符。
        title: 界面展示名称。
        description: 界面展示说明。
        when: 声明式生效条件，如 ``always``、``reason:reverse_probe``。
        locked: 是否锁定不可覆盖（安全边界与输出格式必须锁定）。
        editable_mode: 默认允许的覆盖模式。
        required_vars: 渲染时模板必须包含的白名单变量名集合。
        version: 内置版本号。
        customized: 是否已被用户覆盖。
    """

    key: str
    target: str
    kind: PromptKind
    order: int
    template: str
    title: str = ""
    description: str = ""
    when: str = "always"
    locked: bool = False
    editable_mode: PromptEditableMode = PromptEditableMode.REPLACE
    required_vars: tuple[str, ...] = ()
    version: int = 1
    customized: bool = False

    @property
    def content_hash(self) -> str:
        """返回模板内容的 SHA-256 短哈希（12 位）。"""
        return hashlib.sha256(self.template.encode("utf-8")).hexdigest()[:12]


def matches_when(
    when: str,
    *,
    reason: str = "scheduled",
    trade_mode: str = "AUTO",
    present_sections: Collection[str] = (),
) -> bool:
    """判断声明式 ``when`` 条件在当前上下文下是否成立。

    支持多条件以 ``&&`` 连接；单个子句支持：
    - ``always``
    - ``reason:<value>`` 或 ``reason_in:a,b``
    - ``trade_mode:<value>`` 或 ``trade_mode_in:a,b``
    - ``section_present:<name>``
    """
    expr = (when or "always").strip()
    if not expr or expr == "always":
        return True
    present = {item.strip().lower() for item in present_sections}
    norm_reason = reason.strip().lower()
    norm_mode = trade_mode.strip().lower()

    for raw_clause in expr.split("&&"):
        clause = raw_clause.strip()
        if not clause or clause == "always":
            continue
        if ":" not in clause:
            return False
        op, val = (part.strip() for part in clause.split(":", 1))
        val_lower = val.lower()
        if op == "reason":
            if norm_reason != val_lower:
                return False
        elif op == "reason_in":
            if norm_reason not in {x.strip().lower() for x in val.split(",") if x.strip()}:
                return False
        elif op == "trade_mode":
            if norm_mode != val_lower:
                return False
        elif op == "trade_mode_in":
            if norm_mode not in {x.strip().lower() for x in val.split(",") if x.strip()}:
                return False
        elif op == "section_present":
            if val_lower not in present:
                return False
        else:
            return False
    return True


__all__ = [
    "KIND_PRIORITY",
    "PromptEditableMode",
    "PromptKind",
    "PromptSection",
    "matches_when",
]
