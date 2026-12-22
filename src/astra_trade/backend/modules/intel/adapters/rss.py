"""通用 RSS / Atom 快讯与媒体订阅适配器。

使用 Python 标准库 ``xml.etree.ElementTree`` 解析 RSS 2.0 与 Atom Feed，
支持 ETag / Last-Modified 条件请求及单条畸形节点容错。
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Sequence
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx
import structlog

from astra_trade.backend.modules.intel.adapters.base import FetchResult, RawNewsItem
from astra_trade.common.utils.time import utc_now_ms

logger = structlog.get_logger(__name__)


def _strip_ns(tag: str) -> str:
    """剥离 XML 命名空间前缀。"""
    return tag.split("}", 1)[-1].lower() if "}" in tag else tag.lower()


def _parse_time_ms(raw: str) -> int:
    """兼容 RFC 2822 与 ISO-8601 时间字符串，解析失败回退当前时间。"""
    text = (raw or "").strip()
    if not text:
        return utc_now_ms()
    try:
        dt = parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return int(dt.timestamp() * 1000)
    except Exception:
        pass
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return int(dt.timestamp() * 1000)
    except Exception:
        return utc_now_ms()


def parse_feed_xml(
    xml_text: str,
    *,
    source_id: str,
    lang: str = "zh",
) -> list[RawNewsItem]:
    """解析 RSS 2.0 或 Atom XML 文本为标准化条目列表。"""
    if not xml_text.strip():
        return []
    root = ET.fromstring(xml_text)
    items: list[RawNewsItem] = []

    for elem in root.iter():
        tag = _strip_ns(elem.tag)
        if tag not in {"item", "entry"}:
            continue
        fields: dict[str, str] = {}
        link_href = ""
        for child in elem:
            ctag = _strip_ns(child.tag)
            if ctag == "link":
                href = (child.attrib.get("href") or "").strip()
                link_href = href or (child.text or "").strip()
            elif ctag in {
                "title",
                "description",
                "summary",
                "content",
                "encoded",
                "guid",
                "id",
                "pubdate",
                "published",
                "updated",
            }:
                text = "".join(child.itertext()).strip()
                if text and ctag not in fields:
                    fields[ctag] = text

        title = fields.get("title", "").strip()
        if not title:
            continue
        raw_content = (
            fields.get("encoded")
            or fields.get("content")
            or fields.get("description")
            or fields.get("summary")
            or title
        )
        external_id = fields.get("guid") or fields.get("id") or link_href or title
        pub_raw = fields.get("pubdate") or fields.get("published") or fields.get("updated") or ""
        items.append(
            RawNewsItem(
                source_id=source_id,
                external_id=external_id[:250],
                lang=lang,
                title=title,
                raw_content=raw_content,
                url=link_href,
                published_at_ms=_parse_time_ms(pub_raw),
            )
        )
    return items


class RssFeedProvider:
    """支持多 Feed URL 聚合的 RSS/Atom 适配器。"""

    provider_name = "rss"

    def __init__(
        self,
        source_id: str,
        feeds: Sequence[str],
        *,
        lang: str = "zh",
        client: httpx.AsyncClient | None = None,
        timeout_seconds: float = 12.0,
    ) -> None:
        """初始化 RSS 适配器。"""
        self._source_id = source_id
        self._feeds = [f.strip() for f in feeds if f.strip()]
        self._lang = lang
        self._client = client
        self._timeout = timeout_seconds
        self._etags: dict[str, str] = {}
        self._last_modified: dict[str, str] = {}

    async def fetch(self, *, cursor: str | None = None) -> FetchResult:
        """拉取全部配置 Feed，单条 Feed 失败不影响其余 Feed。"""
        all_items: list[RawNewsItem] = []
        for url in self._feeds:
            headers: dict[str, str] = {}
            if url in self._etags:
                headers["If-None-Match"] = self._etags[url]
            if url in self._last_modified:
                headers["If-Modified-Since"] = self._last_modified[url]
            try:
                if self._client is not None:
                    resp = await self._client.get(url, headers=headers, timeout=self._timeout)
                else:
                    async with httpx.AsyncClient(
                        timeout=self._timeout, follow_redirects=True, trust_env=False
                    ) as client:
                        resp = await client.get(url, headers=headers)
                if resp.status_code == 304:
                    continue
                resp.raise_for_status()
                if "etag" in resp.headers:
                    self._etags[url] = resp.headers["etag"]
                if "last-modified" in resp.headers:
                    self._last_modified[url] = resp.headers["last-modified"]
                all_items.extend(
                    parse_feed_xml(resp.text, source_id=self._source_id, lang=self._lang)
                )
            except Exception as exc:
                logger.warning(
                    "intel.rss_feed_failed",
                    source=self._source_id,
                    url=url,
                    error=str(exc) or type(exc).__name__,
                )
        return FetchResult(items=tuple(all_items))


__all__ = ["RssFeedProvider", "parse_feed_xml"]
