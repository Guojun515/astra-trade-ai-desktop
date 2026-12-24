"""斜杠快捷指令（`/`）解析与内置命令模板映射。"""

from __future__ import annotations

from dataclasses import dataclass

BUILTIN_COMMANDS: dict[str, str] = {
    "/复盘": "command.review_today",
    "/review": "command.review_today",
    "/风控体检": "command.risk_check",
    "/risk": "command.risk_check",
    "/信号归因": "command.signal_explain",
    "/signal": "command.signal_explain",
}


@dataclass(frozen=True, slots=True)
class ParsedSlashCommand:
    """解析后的斜杠指令。"""

    command: str
    prompt_key: str
    argument: str


def parse_slash_command(text: str) -> ParsedSlashCommand | None:
    """若输入以已登记斜杠指令开头，返回指令键与剩余参数。"""
    stripped = (text or "").strip()
    if not stripped.startswith("/"):
        return None
    parts = stripped.split(maxsplit=1)
    cmd = parts[0].lower()
    prompt_key = BUILTIN_COMMANDS.get(cmd) or BUILTIN_COMMANDS.get(parts[0])
    if prompt_key is None:
        return None
    arg = parts[1].strip() if len(parts) > 1 else ""
    return ParsedSlashCommand(command=parts[0], prompt_key=prompt_key, argument=arg)


def list_slash_commands() -> list[dict[str, str]]:
    """返回供 UI 补全菜单展示的内置快捷指令。"""
    return [
        {"command": "/复盘", "prompt_key": "command.review_today", "title": "今日交易复盘"},
        {"command": "/风控体检", "prompt_key": "command.risk_check", "title": "风控配置体检"},
        {"command": "/信号归因", "prompt_key": "command.signal_explain", "title": "机会信号归因"},
    ]


__all__ = [
    "BUILTIN_COMMANDS",
    "ParsedSlashCommand",
    "list_slash_commands",
    "parse_slash_command",
]
