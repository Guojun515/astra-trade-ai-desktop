"""T20 精选 Skill 索引（index.json + sha256）、GitHub 浏览与 MCP Registry v0.1 单测。"""

from __future__ import annotations

import hashlib
import io
import zipfile
from pathlib import Path

import httpx
import pytest

from astra_trade.backend.modules.agent.chat.common.skills import (
    DEFAULT_MCP_REGISTRY_URL,
    SkillIndexError,
    browse_github_skills,
    browse_mcp_registry,
    browse_mcp_registry_page,
    download_and_verify_skill_zip,
    fetch_curated_skill_index,
    resolve_and_download_github_skill_md,
    search_skills_sh,
)


def _make_zip_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "SKILL.md",
            "---\nname: curated_demo\nversion: 1.0.0\ndescription: 示例\nmax_risk_level: L1\n---\n内容",
        )
    return buf.getvalue()


@pytest.mark.asyncio
async def test_curated_index_and_sha256_verification(tmp_path: Path) -> None:
    """验证 index.json 解析、SHA-256 通过/篡改拒装与 HTTP/SSRF 拦截。"""
    raw_zip = _make_zip_bytes()
    good_hash = hashlib.sha256(raw_zip).hexdigest()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("index.json"):
            return httpx.Response(
                200,
                json={
                    "skills": [
                        {
                            "name": "curated_demo",
                            "version": "1.0.0",
                            "description": "精选复盘",
                            "download_url": "https://example.com/curated_demo.zip",
                            "sha256": good_hash,
                            "max_risk_level": "L1",
                            "allowed_tools": ["get_ticker"],
                        }
                    ]
                },
            )
        return httpx.Response(200, content=raw_zip)

    # 非 HTTPS 与内网地址必须拦截
    with pytest.raises(SkillIndexError, match="HTTPS"):
        await fetch_curated_skill_index("http://example.com/index.json")
    with pytest.raises(SkillIndexError, match="SSRF"):
        await fetch_curated_skill_index("https://127.0.0.1/index.json")

    pub_dns = lambda _h, _p: ["93.184.216.34"]  # noqa: E731
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        entries = await fetch_curated_skill_index(
            "https://example.com/index.json", resolver=pub_dns, client=http
        )
        assert len(entries) == 1
        assert entries[0]["default_enabled"] is False
        assert entries[0]["allowed_tools"] == ["get_ticker"]

        dest = tmp_path / "ok.zip"
        saved = await download_and_verify_skill_zip(
            entries[0]["download_url"],
            expected_sha256=good_hash,
            dest_path=dest,
            resolver=pub_dns,
            client=http,
        )
        assert saved.exists()

        bad_dest = tmp_path / "bad.zip"
        with pytest.raises(SkillIndexError, match="SHA-256"):
            await download_and_verify_skill_zip(
                entries[0]["download_url"],
                expected_sha256="0" * 64,
                dest_path=bad_dest,
                resolver=pub_dns,
                client=http,
            )
        assert not bad_dest.exists()


@pytest.mark.asyncio
async def test_browse_github_and_official_mcp_registry_v01() -> None:
    """验证 GitHub Skill 目录浏览与官方 MCP Registry v0.1 搜索归一化。"""
    seen_params: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.github.com":
            return httpx.Response(
                200,
                json=[
                    {
                        "type": "dir",
                        "name": "pdf",
                        "path": "skills/pdf",
                        "html_url": "https://github.com/anthropics/skills/tree/main/skills/pdf",
                    },
                    {"type": "file", "name": "README.md"},
                ],
            )
        seen_params.update(dict(request.url.params))
        return httpx.Response(
            200,
            json={
                "servers": [
                    {
                        "server": {
                            "name": "io.modelcontextprotocol/fetch",
                            "description": "Web fetch server",
                            "version": "1.2.0",
                            "repository": {
                                "url": "https://github.com/modelcontextprotocol/servers"
                            },
                            "packages": [{"identifier": "mcp-server-fetch"}],
                        }
                    }
                ],
                "metadata": {"nextCursor": "io.modelcontextprotocol/fetch:1.2.0"},
            },
        )

    pub_dns = lambda _h, _p: ["93.184.216.34"]  # noqa: E731
    assert "/v0.1/servers" in DEFAULT_MCP_REGISTRY_URL
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        gh = await browse_github_skills("anthropics/skills", resolver=pub_dns, client=http)
        assert len(gh) == 1
        assert gh[0]["name"] == "pdf"

        # search < 3 字符时不传递 search 参数（符合官方 API 约定）
        reg_short = await browse_mcp_registry(search="ab", resolver=pub_dns, client=http)
        assert "search" not in seen_params
        assert reg_short[0]["trust"] == "external"
        assert reg_short[0]["default_policy"] == "ask"
        assert reg_short[0]["default_enabled_for"] == ["chat"]

        _ = await browse_mcp_registry(search="fetch", resolver=pub_dns, client=http)
        assert seen_params["search"] == "fetch"

        page = await browse_mcp_registry_page(
            search="fetch", cursor="cur_1", limit=30, resolver=pub_dns, client=http
        )
        assert seen_params["cursor"] == "cur_1"
        assert seen_params["limit"] == "30"
        assert page["next_cursor"] == "io.modelcontextprotocol/fetch:1.2.0"
        assert len(page["items"]) == 1

        # 代理 TUN Fake-IP（198.18.0.0/15）仅对硬编码官方 HTTPS 域名放行，其余域名与内网仍拦截
        fake_dns = lambda _h, _p: ["198.18.0.183"]  # noqa: E731
        gh_tun = await browse_github_skills("anthropics/skills", resolver=fake_dns, client=http)
        assert len(gh_tun) == 1
        reg_tun = await browse_mcp_registry(resolver=fake_dns, client=http)
        assert len(reg_tun) == 1
        with pytest.raises(SkillIndexError, match="SSRF"):
            await fetch_curated_skill_index(
                "https://untrusted.example.com/index.json", resolver=fake_dns, client=http
            )
        with pytest.raises(SkillIndexError, match="SSRF"):
            await browse_github_skills(
                "anthropics/skills", resolver=lambda _h, _p: ["127.0.0.1"], client=http
            )


@pytest.mark.asyncio
async def test_skills_sh_search_and_nested_github_resolve() -> None:
    """验证 skills.sh 搜索归一化与嵌套目录 SKILL.md 自动定位下载。"""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "skills.sh":
            return httpx.Response(
                200,
                json={
                    "skills": [
                        {
                            "id": "binance/binance-skills-hub/trading-signal",
                            "source": "binance/binance-skills-hub",
                            "skillId": "trading-signal",
                            "name": "trading-signal",
                            "installs": 12982,
                        }
                    ]
                },
            )
        if request.url.host == "api.github.com":
            return httpx.Response(
                200,
                json={
                    "tree": [
                        {
                            "type": "blob",
                            "path": "skills/binance-web3/trading-signal/SKILL.md",
                        }
                    ]
                },
            )
        if request.url.path.endswith("binance-web3/trading-signal/SKILL.md"):
            return httpx.Response(
                200, text="---\nname: trading-signal\ndescription: signal\n---\nbody"
            )
        return httpx.Response(404)

    pub_dns = lambda _h, _p: ["93.184.216.34"]  # noqa: E731
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        items = await search_skills_sh("trading", resolver=pub_dns, client=http)
        assert len(items) == 1
        assert items[0]["repo"] == "binance/binance-skills-hub"
        assert items[0]["installs"] == 12982
        assert items[0]["source_type"] == "skills_sh"

        md, resolved_url = await resolve_and_download_github_skill_md(
            "binance/binance-skills-hub", "trading-signal", resolver=pub_dns, client=http
        )
        assert "name: trading-signal" in md
        assert "binance-web3/trading-signal/SKILL.md" in resolved_url
