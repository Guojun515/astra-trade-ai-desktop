"""提示词注册表：合并内置片段、能力模块片段与用户覆盖。"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace

from astra_trade.backend.modules.agent.prompts.loader import load_builtin_sections
from astra_trade.backend.modules.agent.prompts.section import PromptEditableMode, PromptSection

MAX_PROMPT_LENGTH = 16_000


class PromptValidationError(ValueError):
    """提示词覆盖校验失败。"""


class PromptRegistry:
    """管理全部提示词片段并应用用户覆盖。"""

    def __init__(self, *, load_builtins: bool = True) -> None:
        """初始化提示词注册表。"""
        self._sections: dict[str, PromptSection] = {}
        if load_builtins:
            for section in load_builtin_sections():
                self.register(section)

    def register(self, section: PromptSection) -> None:
        """注册一个内置或能力模块提示词片段。"""
        if section.key in self._sections:
            raise PromptValidationError(f"提示词 key 重复注册: {section.key}")
        self._sections[section.key] = section

    def register_many(self, sections: Iterable[PromptSection]) -> None:
        """批量注册提示词片段。"""
        for section in sections:
            self.register(section)

    def get(self, key: str) -> PromptSection:
        """按 key 读取片段。"""
        try:
            return self._sections[key]
        except KeyError as exc:
            raise PromptValidationError(f"未知提示词片段: {key}") from exc

    def all_sections(self, *, target: str | None = None) -> list[PromptSection]:
        """列出全部片段，可按 ``target`` 过滤。"""
        items = list(self._sections.values())
        if target is not None:
            items = [item for item in items if item.target == target]
        return items

    def apply_override(
        self,
        key: str,
        content: str,
        *,
        mode: PromptEditableMode | str = PromptEditableMode.REPLACE,
        version: int | None = None,
    ) -> PromptSection:
        """校验并应用用户自定义覆盖。

        Raises:
            PromptValidationError: 锁定片段不可修改、超长或缺少必需模板占位符。
        """
        base = self.get(key)
        if base.locked:
            raise PromptValidationError(f"提示词 {key} 已锁定（安全边界/输出格式），禁止修改")
        cleaned = content.strip()
        if not cleaned:
            raise PromptValidationError(f"提示词 {key} 内容不能为空")
        if len(cleaned) > MAX_PROMPT_LENGTH:
            raise PromptValidationError(f"提示词 {key} 长度超过上限 {MAX_PROMPT_LENGTH} 字符")
        norm_mode = PromptEditableMode(mode)
        if norm_mode is PromptEditableMode.APPEND:
            merged = f"{base.template.rstrip()}\n\n{cleaned}"
        else:
            merged = cleaned

        for var in base.required_vars:
            if f"${{{var}}}" not in merged and f"${var}" not in merged:
                raise PromptValidationError(f"提示词 {key} 缺少必需变量占位符 ${{{var}}}")

        updated = replace(
            base,
            template=merged,
            version=version if version is not None else base.version + 1,
            customized=True,
        )
        self._sections[key] = updated
        return updated

    def apply_overrides(self, overrides: Iterable[Mapping[str, object]]) -> list[tuple[str, str]]:
        """批量应用从数据库读取的覆盖记录（跳过未知/锁定条目，单条非法不影响其余条目）。

        Returns:
            未能应用的条目 ``(key, error)`` 列表，供调用方记录告警。
        """
        failed: list[tuple[str, str]] = []
        for item in overrides:
            key = str(item.get("key") or "")
            if key not in self._sections or self._sections[key].locked:
                continue
            try:
                raw_ver = item.get("version")
                ver = int(raw_ver) if isinstance(raw_ver, int) else None
                self.apply_override(
                    key,
                    str(item.get("content") or ""),
                    mode=str(item.get("mode") or PromptEditableMode.REPLACE.value),
                    version=ver,
                )
            except (ValueError, TypeError) as exc:
                failed.append((key, str(exc)))
        return failed


__all__ = ["MAX_PROMPT_LENGTH", "PromptRegistry", "PromptValidationError"]
