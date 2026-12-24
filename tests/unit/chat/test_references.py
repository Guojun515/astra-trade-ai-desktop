"""T12 斜杠指令与 @ 结构化引用解析测试。"""

from __future__ import annotations

from astra_trade.backend.modules.agent.chat.engine.commands import (
    list_slash_commands,
    parse_slash_command,
)
from astra_trade.backend.modules.agent.chat.engine.references import parse_references


def test_slash_commands_and_references() -> None:
    """校验快捷指令映射及 @交易对/@策略/@信号/@附件 引用解析。"""
    assert len(list_slash_commands()) >= 3
    parsed = parse_slash_command("/复盘 今天")
    assert parsed is not None
    assert parsed.prompt_key == "command.review_today"
    assert parsed.argument == "今天"
    assert parse_slash_command("普通提问") is None

    refs = parse_references(
        "分析 @BTC-USDT @eth-usdt 并参考 @策略:st_1 @信号:sig_2 @附件:report.pdf"
    )
    pairs = {(r.kind, r.value) for r in refs}
    assert ("symbol", "BTC-USDT") in pairs
    assert ("symbol", "ETH-USDT") in pairs
    assert ("strategy", "st_1") in pairs
    assert ("signal", "sig_2") in pairs
    assert ("attachment", "report.pdf") in pairs
