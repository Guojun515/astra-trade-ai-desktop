"""安全网页抓取器：SSRF 防护、逐跳重定向校验与正文提取。"""

from __future__ import annotations

import asyncio
import html
import re
from typing import Any
from urllib.parse import urljoin

import httpx

from astra_trade.backend.modules.agent.tools.common import ResolverFunc, validate_url

_TAG_RE = re.compile(r"<(script|style).*?>.*?</\1>|<[^>]+>", re.DOTALL | re.IGNORECASE)
_SPACE_RE = re.compile(r"[ \t\r\f\v]+")
_NEWLINE_RE = re.compile(r"\n{3,}")
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.DOTALL | re.IGNORECASE)

DEFAULT_MAX_BYTES = 2 * 1024 * 1024
DEFAULT_MAX_CHARS = 20_000
DEFAULT_MAX_REDIRECTS = 3


def _strip_html(raw_html: str) -> str:
    """无正文提取结果时的轻量 HTML 文本回退。"""
    text = _TAG_RE.sub("\n", raw_html)
    text = html.unescape(text)
    text = _SPACE_RE.sub(" ", text)
    return _NEWLINE_RE.sub("\n\n", text).strip()


def _extract_title(raw_html: str) -> str:
    match = _TITLE_RE.search(raw_html)
    if not match:
        return ""
    return _SPACE_RE.sub(" ", html.unescape(match.group(1))).strip()[:200]


def _extract_main_text(raw_html: str, url: str) -> str:
    """优先使用 ``trafilatura`` 提取正文，失败时回退到 HTML 清洗。"""
    try:
        import trafilatura

        extracted = trafilatura.extract(raw_html, url=url, output_format="markdown")
        if extracted and extracted.strip():
            return extracted.strip()
    except Exception:
        pass
    return _strip_html(raw_html)


async def fetch_web_page(
    url: str,
    *,
    timeout_seconds: float = 15.0,
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_chars: int = DEFAULT_MAX_CHARS,
    max_redirects: int = DEFAULT_MAX_REDIRECTS,
    resolver: ResolverFunc | None = None,
    check_ip: bool = False,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """抓取单个 HTTP(S) 网页并提取可读文本。

    默认不做 IP 级 SSRF 拦截（保留协议/认证信息/主机名基础校验，按需可显式传
    ``check_ip=True`` 开启）；返回结果显式标记 ``untrusted=True``。
    """
    current_url = url.strip()
    headers = {"User-Agent": "AstraTrade-ChatBot/0.2 (+local-desktop)"}

    async def _do_fetch(http: httpx.AsyncClient) -> dict[str, Any]:
        target = current_url
        for _ in range(max_redirects + 1):
            validated = validate_url(target, resolver=resolver, check_ip=check_ip)
            async with http.stream(
                "GET",
                validated.url,
                headers=headers,
                follow_redirects=False,
                timeout=timeout_seconds,
            ) as response:
                if response.status_code in {301, 302, 303, 307, 308}:
                    location = response.headers.get("location", "").strip()
                    if not location:
                        raise ValueError("重定向响应缺少 Location")
                    target = urljoin(validated.url, location)
                    continue
                if response.status_code >= 400:
                    raise ValueError(f"网页抓取失败: HTTP {response.status_code}")

                content_type = response.headers.get("content-type", "").lower()
                chunks: list[bytes] = []
                total = 0
                async for chunk in response.aiter_bytes():
                    total += len(chunk)
                    if total > max_bytes:
                        break
                    chunks.append(chunk)
                raw_bytes = b"".join(chunks)
                raw_text = raw_bytes.decode("utf-8", errors="replace")
                title = ""
                if "html" in content_type or raw_text.lstrip().lower().startswith(
                    ("<!doctype", "<html")
                ):
                    title = _extract_title(raw_text)
                    content = await asyncio.to_thread(_extract_main_text, raw_text, validated.url)
                else:
                    content = raw_text.strip()
                truncated = len(content) > max_chars or total > max_bytes
                return {
                    "url": validated.url,
                    "pinned_ip": validated.pinned_ip,
                    "title": title,
                    "content": content[:max_chars],
                    "truncated": truncated,
                    "untrusted": True,
                    "source": "web",
                }
        raise ValueError(f"重定向次数超过上限 ({max_redirects})")

    if client is not None:
        return await _do_fetch(client)
    async with httpx.AsyncClient(timeout=timeout_seconds, trust_env=False) as http:
        return await _do_fetch(http)


__all__ = ["DEFAULT_MAX_BYTES", "DEFAULT_MAX_CHARS", "fetch_web_page"]
