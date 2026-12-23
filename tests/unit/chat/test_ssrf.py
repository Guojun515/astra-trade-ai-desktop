"""SSRF 防护与重定向逐跳校验单元测试。"""

from __future__ import annotations

import httpx
import pytest

from astra_trade.backend.modules.agent.tools.adapters.web import fetch_web_page
from astra_trade.backend.modules.agent.tools.common import SsrfBlockedError, validate_url


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "file:///etc/passwd",
        "ftp://example.com/a",
        "http://user:pass@example.com/",
        "http://localhost:8765/api/health",
        "http://127.0.0.1:8765/",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/",
        "http://192.168.1.1/",
        "http://[::1]/",
        "http://metadata.google.internal/",
        "http://service.local/",
    ],
)
def test_validate_url_blocks_forbidden_targets(bad_url: str) -> None:
    """验证拦截非 HTTP(S)、认证信息与内网/回环/元数据地址。"""
    with pytest.raises(SsrfBlockedError):
        validate_url(bad_url)


def test_validate_url_blocks_dns_resolving_to_private_ip() -> None:
    """验证域名解析到内网 IP 时触发 SSRF 拦截。"""
    with pytest.raises(SsrfBlockedError):
        validate_url("https://rebind.example.com", resolver=lambda _h, _p: ["10.1.2.3"])


def test_validate_url_accepts_public_ip_and_pins_it() -> None:
    """验证公网域名通过校验并固定解析 IP。"""
    res = validate_url("https://news.example.com/btc", resolver=lambda _h, _p: ["93.184.216.34"])
    assert res.pinned_ip == "93.184.216.34"
    assert res.hostname == "news.example.com"


@pytest.mark.asyncio
async def test_fetch_web_page_blocks_redirect_to_private_ip() -> None:
    """验证逐跳重定向到内网地址时会被拦截。"""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "public.example.com":
            return httpx.Response(302, headers={"location": "http://127.0.0.1:8765/secret"})
        return httpx.Response(200, text="should never reach")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(SsrfBlockedError):
            await fetch_web_page(
                "https://public.example.com/start",
                resolver=lambda _h, _p: ["93.184.216.34"],
                check_ip=True,
                client=client,
            )


@pytest.mark.asyncio
async def test_fetch_web_page_allows_fake_ip_by_default() -> None:
    """默认关闭 IP 级 SSRF 拦截后，可正常抓取 TUN Fake-IP 域名网页。"""

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, headers={"content-type": "text/html"}, text="<title>Repo</title><p>OK</p>"
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        res = await fetch_web_page(
            "https://github.com/agentic-forge/mcp-weather",
            resolver=lambda _h, _p: ["198.18.0.38"],
            client=client,
        )
    assert res["untrusted"] is True
    assert res["title"] == "Repo"


@pytest.mark.asyncio
async def test_fetch_web_page_marks_untrusted_html() -> None:
    """验证正常网页抓取返回正文且标记 untrusted=True。"""
    html_body = "<html><head><title>BTC Report</title></head><body><p>Hello world market analysis.</p></body></html>"

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/html"}, text=html_body)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        res = await fetch_web_page(
            "https://public.example.com/report",
            resolver=lambda _h, _p: ["93.184.216.34"],
            client=client,
        )
    assert res["untrusted"] is True
    assert res["title"] == "BTC Report"
    assert "Hello world" in res["content"]
