"""内置 ``.md`` 提示词资源加载器。

使用标准库解析头部 ``---`` front-matter 元数据与正文模板，
开发模式直接读取源码目录，PyInstaller 打包后从 ``resource_root()`` 读取。
"""

from __future__ import annotations

from pathlib import Path

from astra_trade.backend.modules.agent.prompts.section import (
    PromptEditableMode,
    PromptKind,
    PromptSection,
)
from astra_trade.common.utils.paths import is_frozen, resource_root


def builtin_prompts_dir() -> Path:
    """定位内置提示词 ``builtin/*.md`` 目录。"""
    if is_frozen():
        candidate = (
            resource_root()
            / "src"
            / "astra_trade"
            / "backend"
            / "modules"
            / "agent"
            / "prompts"
            / "builtin"
        )
        if candidate.is_dir():
            return candidate
    return Path(__file__).resolve().parent / "builtin"


def parse_prompt_markdown(raw_text: str, *, source_name: str = "") -> PromptSection:
    """解析单个带 front-matter 的提示词 Markdown 文件。

    Args:
        raw_text: 文件全文。
        source_name: 文件名，仅用于错误提示。

    Returns:
        解析后的 :class:`PromptSection`。

    Raises:
        ValueError: 缺少必要元数据或格式非法。
    """
    text = raw_text.lstrip("\ufeff")
    if not text.startswith("---"):
        raise ValueError(f"提示词文件缺少 front-matter: {source_name}")
    parts = text.split("---", 2)
    if len(parts) < 3:
        raise ValueError(f"提示词文件 front-matter 未闭合: {source_name}")

    meta: dict[str, str] = {}
    for line in parts[1].splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if ":" not in stripped:
            raise ValueError(f"提示词元数据行非法 ({source_name}): {stripped}")
        k, v = stripped.split(":", 1)
        meta[k.strip()] = v.strip().strip('"').strip("'")

    body = parts[2].lstrip("\r\n").rstrip()
    key = meta.get("key", "")
    target = meta.get("target", "")
    if not key or not target:
        raise ValueError(f"提示词缺少 key 或 target ({source_name})")

    required_raw = meta.get("required_vars", "")
    required_vars = tuple(item.strip() for item in required_raw.split(",") if item.strip())
    return PromptSection(
        key=key,
        target=target,
        kind=PromptKind(meta.get("kind", "policy")),
        order=int(meta.get("order", "100")),
        template=body,
        title=meta.get("title", key),
        description=meta.get("description", ""),
        when=meta.get("when", "always"),
        locked=meta.get("locked", "false").lower() in {"1", "true", "yes"},
        editable_mode=PromptEditableMode(meta.get("editable_mode", "replace")),
        required_vars=required_vars,
        version=int(meta.get("version", "1")),
    )


def load_builtin_sections(directory: Path | None = None) -> list[PromptSection]:
    """加载指定目录（含子目录）下的全部内置 ``*.md`` 提示词片段。"""
    target_dir = directory or builtin_prompts_dir()
    if not target_dir.is_dir():
        return []
    sections: list[PromptSection] = []
    for path in sorted(target_dir.rglob("*.md")):
        sections.append(
            parse_prompt_markdown(path.read_text(encoding="utf-8"), source_name=path.name)
        )
    return sections


__all__ = ["builtin_prompts_dir", "load_builtin_sections", "parse_prompt_markdown"]
