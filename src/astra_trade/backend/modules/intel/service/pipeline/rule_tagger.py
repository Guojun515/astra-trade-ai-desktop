"""零成本规则层打标：币种别名识别、事件分类、基础重要度与规则情绪分。"""

from __future__ import annotations

import re
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

# 默认币种中英文别名映射（会与运行时监控币种动态合并）。
_DEFAULT_SYMBOL_ALIASES: dict[str, tuple[str, ...]] = {
    "BTC-USDT": ("btc", "bitcoin", "比特币", "大饼"),
    "ETH-USDT": ("eth", "ethereum", "以太坊", "以太"),
    "SOL-USDT": ("sol", "solana", "索拉纳"),
    "BNB-USDT": ("bnb", "binance coin", "币安币"),
    "XRP-USDT": ("xrp", "ripple", "瑞波"),
    "DOGE-USDT": ("doge", "dogecoin", "狗狗币"),
}

_EVENT_KEYWORDS: tuple[tuple[str, tuple[str, ...], int], ...] = (
    (
        "hack",
        ("hack", "exploit", "stolen", "breach", "被盗", "黑客", "漏洞", "攻击", "暂停提现"),
        4,
    ),
    (
        "regulation",
        ("sec", "cftc", "lawsuit", "ban", "crackdown", "监管", "起诉", "处罚", "禁令"),
        4,
    ),
    ("etf", ("etf", "blackrock", "fidelity", "grayscale", "贝莱德", "现货etf"), 4),
    (
        "macro",
        ("fed", "fomc", "cpi", "interest rate", "powell", "美联储", "加息", "降息", "非农"),
        3,
    ),
    ("liquidation", ("liquidation", "liquidated", "爆仓", "清算", "插针"), 3),
    ("listing", ("listing", "delist", "launchpool", "上线", "下架", "永续合约"), 3),
)

_POSITIVE_WORDS: tuple[str, ...] = (
    "inflow",
    "approved",
    "approval",
    "surge",
    "rally",
    "bullish",
    "adopt",
    "净流入",
    "获批",
    "通过",
    "暴涨",
    "利好",
    "增持",
    "降息",
)

_NEGATIVE_WORDS: tuple[str, ...] = (
    "outflow",
    "hack",
    "exploit",
    "ban",
    "lawsuit",
    "crash",
    "plunge",
    "bearish",
    "suspend",
    "halt",
    "净流出",
    "被盗",
    "黑客",
    "暴跌",
    "利空",
    "起诉",
    "暂停提现",
    "清算",
    "爆仓",
)


def extract_symbols(text: str, *, extra_symbols: Sequence[str] = ()) -> list[str]:
    """从文本中识别关联的交易对（如 ``BTC-USDT``）。"""
    lower = text.lower()
    matched: list[str] = []
    alias_map = dict(_DEFAULT_SYMBOL_ALIASES)
    for raw in extra_symbols:
        sym = str(raw).strip().upper()
        if not sym or sym in alias_map:
            continue
        base = sym.split("-")[0].lower()
        alias_map[sym] = (base,)

    for sym, aliases in alias_map.items():
        for alias in aliases:
            if alias.isascii():
                if re.search(rf"\b{re.escape(alias)}\b", lower):
                    matched.append(sym)
                    break
            elif alias in lower:
                matched.append(sym)
                break
    return matched


def rule_tag_item(
    normalized: dict[str, Any],
    *,
    watched_symbols: Sequence[str] = (),
) -> dict[str, Any]:
    """对归一化新闻执行规则层打标，产出初始分数、重要度与兜底 ``ai_summary``。"""
    title = str(normalized.get("title") or "")
    body = str(normalized.get("raw_content") or "")
    combined = f"{title} {body[:1000]}"
    lower = combined.lower()

    symbols = extract_symbols(combined, extra_symbols=watched_symbols)
    event_type = "general"
    importance = 1
    for etype, keywords, base_imp in _EVENT_KEYWORDS:
        if any(kw in lower for kw in keywords):
            event_type = etype
            importance = max(importance, base_imp)
            break

    if symbols and importance < 2:
        importance = 2

    pos_hits = sum(1 for word in _POSITIVE_WORDS if word in lower)
    neg_hits = sum(1 for word in _NEGATIVE_WORDS if word in lower)
    raw_score = Decimal("0")
    if pos_hits or neg_hits:
        diff = pos_hits - neg_hits
        total = pos_hits + neg_hits
        raw_score = max(Decimal("-1"), min(Decimal("1"), Decimal(diff) / Decimal(total)))
        raw_score = raw_score.quantize(Decimal("0.01"))

    fallback_summary = title[:80] if len(title) <= 80 else f"{title[:77]}..."
    return {
        **normalized,
        "symbols": symbols,
        "event_type": event_type,
        "importance": importance,
        "sentiment": str(raw_score),
        "ai_summary": fallback_summary,
        "scored_by": "rule",
    }


__all__ = ["extract_symbols", "rule_tag_item"]
