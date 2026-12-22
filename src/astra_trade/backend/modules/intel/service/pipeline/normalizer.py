"""原始新闻清洗、归一化与内容哈希去重。"""

from __future__ import annotations

import hashlib
import html
import re

from astra_trade.backend.modules.intel.adapters import RawNewsItem

_TAG_RE = re.compile(r"<[^>]+>")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SPACE_RE = re.compile(r"\s+")
MAX_RAW_CONTENT_CHARS = 20_000


def clean_html_text(raw: str, *, max_chars: int = MAX_RAW_CONTENT_CHARS) -> str:
    """剥离 HTML 标签、解码实体、去除控制字符并限制最大长度。"""
    unescaped = html.unescape(raw or "")
    no_tags = _TAG_RE.sub(" ", unescaped)
    no_ctrl = _CTRL_RE.sub("", no_tags)
    collapsed = _SPACE_RE.sub(" ", no_ctrl).strip()
    if len(collapsed) > max_chars:
        return collapsed[:max_chars]
    return collapsed


def compute_content_hash(title: str, raw_content: str) -> str:
    """基于归一化标题与正文前缀计算 SHA-256 去重哈希。"""
    norm_title = _SPACE_RE.sub(" ", title.strip().lower())
    norm_body = _SPACE_RE.sub(" ", raw_content[:1000].strip().lower())
    payload = f"{norm_title}\n{norm_body}".encode()
    return hashlib.sha256(payload).hexdigest()


def normalize_news_item(item: RawNewsItem) -> dict[str, object]:
    """将适配器原始条目归一化为可入库的字典结构。"""
    title = clean_html_text(item.title, max_chars=500)
    raw_content = clean_html_text(item.raw_content, max_chars=MAX_RAW_CONTENT_CHARS)
    return {
        "source_id": item.source_id,
        "external_id": item.external_id,
        "content_hash": compute_content_hash(title, raw_content),
        "lang": item.lang,
        "title": title,
        "raw_content": raw_content or title,
        "url": item.url,
        "published_at_ms": item.published_at_ms,
    }


__all__ = [
    "MAX_RAW_CONTENT_CHARS",
    "clean_html_text",
    "compute_content_hash",
    "normalize_news_item",
]
