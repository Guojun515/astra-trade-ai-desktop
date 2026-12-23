"""精选 Skill 索引（index.json + sha256）、GitHub 仓库浏览与官方 MCP Registry v0.1 客户端。"""

from __future__ import annotations

import hashlib
import ipaddress
import socket
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from astra_trade.backend.modules.agent.tools.common import (
    ResolverFunc,
    SsrfBlockedError,
    validate_url,
)

DEFAULT_MCP_REGISTRY_URL = "https://registry.modelcontextprotocol.io/v0.1/servers"
DEFAULT_GITHUB_SKILLS_REPO = "anthropics/skills"
DEFAULT_SKILLS_SH_URL = "https://skills.sh/api/search"
DEFAULT_SKILLS_SH_QUERY = "trading"
DEFAULT_MAX_PACKAGE_BYTES = 10 * 1024 * 1024
_TRUSTED_REGISTRY_HOSTS = frozenset(
    {
        "api.github.com",
        "raw.githubusercontent.com",
        "registry.modelcontextprotocol.io",
        "skills.sh",
    }
)
_FAKE_IP_NET = ipaddress.ip_network("198.18.0.0/15")


class SkillIndexError(ValueError):
    """索引拉取、哈希校验或 Registry 浏览失败。"""


def _is_trusted_fake_ip_resolution(url: str, resolver: ResolverFunc | None) -> bool:
    """仅对硬编码官方 HTTPS 仓库域名放行代理 TUN Fake-IP 网段（198.18.0.0/15）。

    其他域名以及全部回环/内网/链路本地/元数据地址仍由 ``validate_url`` 严格拦截；
    同时实际请求必须启用 HTTPS TLS 证书校验。
    """
    parsed = urlparse(url)
    host = (parsed.hostname or "").strip().lower()
    if parsed.scheme.lower() != "https" or host not in _TRUSTED_REGISTRY_HOSTS:
        return False
    if parsed.username or parsed.password:
        return False
    port = parsed.port or 443
    try:
        if resolver is not None:
            ips = resolver(host, port)
        else:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            ips = [str(info[4][0]) for info in infos if info[4][0]]
    except OSError:
        return False
    if not ips:
        return False
    try:
        return all(ipaddress.ip_address(ip) in _FAKE_IP_NET for ip in ips)
    except ValueError:
        return False


def _ensure_safe_https(url: str, *, resolver: ResolverFunc | None = None) -> str:
    raw = (url or "").strip()
    if not raw.lower().startswith("https://"):
        raise SkillIndexError(f"远程索引仅允许 HTTPS 地址: {raw or '(空)'}")
    try:
        validated = validate_url(raw, resolver=resolver)
    except SsrfBlockedError as exc:
        if _is_trusted_fake_ip_resolution(raw, resolver):
            return raw
        raise SkillIndexError(f"SSRF 安全拦截: {exc}") from exc
    return validated.url


async def fetch_curated_skill_index(
    index_url: str,
    *,
    timeout_seconds: float = 15.0,
    resolver: ResolverFunc | None = None,
    client: httpx.AsyncClient | None = None,
) -> list[dict[str, Any]]:
    """拉取并归一化精选 Skill ``index.json`` 清单（附权限摘要）。"""
    safe_url = _ensure_safe_https(index_url, resolver=resolver)
    try:
        if client is not None:
            resp = await client.get(safe_url, timeout=timeout_seconds)
        else:
            async with httpx.AsyncClient(timeout=timeout_seconds, trust_env=False) as http:
                resp = await http.get(safe_url)
        resp.raise_for_status()
        data = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise SkillIndexError(f"拉取精选索引失败: {exc}") from exc

    raw_items = data.get("skills") if isinstance(data, Mapping) else data
    if not isinstance(raw_items, list):
        raise SkillIndexError("index.json 格式非法：缺少 skills 列表")

    items: list[dict[str, Any]] = []
    for entry in raw_items:
        if not isinstance(entry, Mapping):
            continue
        name = str(entry.get("name") or "").strip()
        download_url = str(entry.get("download_url") or entry.get("url") or "").strip()
        sha256 = str(entry.get("sha256") or "").strip().lower()
        if not name or not download_url or not sha256:
            continue
        allowed = entry.get("allowed_tools")
        items.append(
            {
                "name": name,
                "version": str(entry.get("version") or "1.0.0"),
                "description": str(entry.get("description") or ""),
                "download_url": download_url,
                "sha256": sha256,
                "max_risk_level": str(entry.get("max_risk_level") or "L1").upper(),
                "allowed_tools": [str(t) for t in allowed] if isinstance(allowed, list) else [],
                "default_enabled": False,
            }
        )
    return items


async def download_and_verify_skill_zip(
    download_url: str,
    *,
    expected_sha256: str,
    dest_path: Path,
    max_bytes: int = DEFAULT_MAX_PACKAGE_BYTES,
    timeout_seconds: float = 30.0,
    resolver: ResolverFunc | None = None,
    client: httpx.AsyncClient | None = None,
) -> Path:
    """下载 Skill ``.zip`` 并强校验 SHA-256（不匹配立即删档拒装）。"""
    expected = (expected_sha256 or "").strip().lower()
    if len(expected) != 64:
        raise SkillIndexError("缺少合法的 64 位 SHA-256 校验值")
    safe_url = _ensure_safe_https(download_url, resolver=resolver)

    async def _fetch_bytes(http: httpx.AsyncClient) -> bytes:
        chunks: list[bytes] = []
        total = 0
        async with http.stream("GET", safe_url, timeout=timeout_seconds) as resp:
            resp.raise_for_status()
            async for chunk in resp.aiter_bytes():
                total += len(chunk)
                if total > max_bytes:
                    raise SkillIndexError(f"Skill 包超过大小上限 ({max_bytes // (1024 * 1024)} MB)")
                chunks.append(chunk)
        return b"".join(chunks)

    try:
        if client is not None:
            content = await _fetch_bytes(client)
        else:
            async with httpx.AsyncClient(timeout=timeout_seconds, trust_env=False) as http:
                content = await _fetch_bytes(http)
    except httpx.HTTPError as exc:
        raise SkillIndexError(f"下载 Skill 包失败: {exc}") from exc

    actual = hashlib.sha256(content).hexdigest().lower()
    if actual != expected:
        dest_path.unlink(missing_ok=True)
        raise SkillIndexError(f"SHA-256 校验失败：期望 {expected[:12]}…，实际 {actual[:12]}…")

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    dest_path.write_bytes(content)
    return dest_path


async def download_github_skill_md(
    raw_url: str,
    *,
    max_bytes: int = 1024 * 1024,
    timeout_seconds: float = 15.0,
    resolver: ResolverFunc | None = None,
    client: httpx.AsyncClient | None = None,
) -> str:
    """下载单个 GitHub 仓库 Skill 的 ``SKILL.md``（仅允许 ``raw.githubusercontent.com``）。"""
    parsed = urlparse((raw_url or "").strip())
    if (
        parsed.scheme.lower() != "https"
        or (parsed.hostname or "").lower() != "raw.githubusercontent.com"
    ):
        raise SkillIndexError("仅允许从 raw.githubusercontent.com 下载 SKILL.md")
    safe_url = _ensure_safe_https(raw_url, resolver=resolver)
    try:
        if client is not None:
            resp = await client.get(safe_url, timeout=timeout_seconds)
        else:
            async with httpx.AsyncClient(timeout=timeout_seconds, trust_env=False) as http:
                resp = await http.get(safe_url)
        resp.raise_for_status()
        if len(resp.content) > max_bytes:
            raise SkillIndexError("SKILL.md 超过 1 MB 大小上限")
        return resp.text
    except httpx.HTTPError as exc:
        raise SkillIndexError(f"下载 SKILL.md 失败: {exc}") from exc


async def search_skills_sh(
    query: str = DEFAULT_SKILLS_SH_QUERY,
    *,
    limit: int = 30,
    timeout_seconds: float = 15.0,
    resolver: ResolverFunc | None = None,
    client: httpx.AsyncClient | None = None,
) -> list[dict[str, Any]]:
    """通过 ``skills.sh/api/search`` 搜索公开 Skill 市场（免鉴权）。"""
    clean_query = (query or "").strip() or DEFAULT_SKILLS_SH_QUERY
    safe_url = _ensure_safe_https(DEFAULT_SKILLS_SH_URL, resolver=resolver)
    params: dict[str, Any] = {"q": clean_query, "limit": max(1, min(int(limit), 100))}
    headers = {"Accept": "application/json", "User-Agent": "AstraTrade-Desktop/0.2"}
    try:
        if client is not None:
            resp = await client.get(
                safe_url, params=params, headers=headers, timeout=timeout_seconds
            )
        else:
            async with httpx.AsyncClient(timeout=timeout_seconds, trust_env=False) as http:
                resp = await http.get(safe_url, params=params, headers=headers)
        resp.raise_for_status()
        payload = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise SkillIndexError(f"搜索 skills.sh 失败: {exc}") from exc

    raw_skills = payload.get("skills") if isinstance(payload, Mapping) else None
    if not isinstance(raw_skills, list):
        return []
    result: list[dict[str, Any]] = []
    for entry in raw_skills:
        if not isinstance(entry, Mapping):
            continue
        source = str(entry.get("source") or "").strip().strip("/")
        skill_id = str(entry.get("skillId") or entry.get("name") or "").strip()
        name = str(entry.get("name") or skill_id).strip()
        full_id = str(entry.get("id") or f"{source}/{skill_id}").strip("/")
        if not source or not skill_id or source.count("/") != 1:
            continue
        result.append(
            {
                "name": name,
                "skill_id": skill_id,
                "repo": source,
                "path": source,
                "installs": int(entry.get("installs") or 0),
                "html_url": f"https://skills.sh/{full_id}",
                "source_type": "skills_sh",
            }
        )
    return result


async def resolve_and_download_github_skill_md(
    repo: str,
    skill_id: str,
    *,
    max_bytes: int = 1024 * 1024,
    timeout_seconds: float = 15.0,
    resolver: ResolverFunc | None = None,
    client: httpx.AsyncClient | None = None,
) -> tuple[str, str]:
    """按 ``(owner/repo, skill_id)`` 自动定位并下载 GitHub 仓库中的 ``SKILL.md``。

    先尝试常见扁平路径，未命中时回退 GitHub Trees API 检索任意嵌套子目录。
    """
    clean_repo = (repo or "").strip().strip("/")
    clean_id = (skill_id or "").strip().strip("/")
    if clean_repo.count("/") != 1 or not clean_id:
        raise SkillIndexError(f"非法 Skill 来源参数: {repo}/{skill_id}")

    candidates = [
        f"https://raw.githubusercontent.com/{clean_repo}/main/skills/{clean_id}/SKILL.md",
        f"https://raw.githubusercontent.com/{clean_repo}/main/{clean_id}/SKILL.md",
        f"https://raw.githubusercontent.com/{clean_repo}/main/SKILL.md",
        f"https://raw.githubusercontent.com/{clean_repo}/main/skills/binance-web3/{clean_id}/SKILL.md",
        f"https://raw.githubusercontent.com/{clean_repo}/master/skills/{clean_id}/SKILL.md",
        f"https://raw.githubusercontent.com/{clean_repo}/master/{clean_id}/SKILL.md",
    ]
    for url in candidates:
        try:
            text = await download_github_skill_md(
                url,
                max_bytes=max_bytes,
                timeout_seconds=timeout_seconds,
                resolver=resolver,
                client=client,
            )
            return text, url
        except SkillIndexError:
            continue

    # 回退：通过 GitHub Trees API 查找任意嵌套目录（如 skills/binance-web3/{id}/SKILL.md）
    tree_url = f"https://api.github.com/repos/{clean_repo}/git/trees/HEAD?recursive=1"
    safe_tree_url = _ensure_safe_https(tree_url, resolver=resolver)
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "AstraTrade-Desktop/0.2"}
    try:
        if client is not None:
            resp = await client.get(safe_tree_url, headers=headers, timeout=timeout_seconds)
        else:
            async with httpx.AsyncClient(timeout=timeout_seconds, trust_env=False) as http:
                resp = await http.get(safe_tree_url, headers=headers)
        resp.raise_for_status()
        data = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        msg = str(exc)
        if "403" in msg and "rate limit" in msg.lower():
            raise SkillIndexError(
                f"GitHub API 触发匿名限流（403），无法自动扫描嵌套目录 ({clean_repo}/{clean_id})，"
                "请稍后重试或点击「查看」手动下载导入"
            ) from exc
        raise SkillIndexError(f"定位 SKILL.md 路径失败 ({clean_repo}/{clean_id}): {exc}") from exc

    tree = data.get("tree") if isinstance(data, Mapping) else None
    matched_path = ""
    if isinstance(tree, list):
        target_suffix = f"/{clean_id}/skill.md"
        target_exact = f"{clean_id}/skill.md"
        for node in tree:
            if not isinstance(node, Mapping) or node.get("type") != "blob":
                continue
            p = str(node.get("path") or "")
            pl = p.lower()
            if pl.endswith(target_suffix) or pl == target_exact:
                matched_path = p
                break
        if not matched_path:
            for node in tree:
                if not isinstance(node, Mapping) or node.get("type") != "blob":
                    continue
                p = str(node.get("path") or "")
                if p.lower() == "skill.md":
                    matched_path = p
                    break
    if not matched_path:
        raise SkillIndexError(f"仓库 {clean_repo} 中未找到 {clean_id}/SKILL.md")

    final_url = f"https://raw.githubusercontent.com/{clean_repo}/HEAD/{matched_path}"
    text = await download_github_skill_md(
        final_url,
        max_bytes=max_bytes,
        timeout_seconds=timeout_seconds,
        resolver=resolver,
        client=client,
    )
    return text, final_url


async def browse_github_skills(
    repo: str = DEFAULT_GITHUB_SKILLS_REPO,
    *,
    path: str = "skills",
    timeout_seconds: float = 15.0,
    resolver: ResolverFunc | None = None,
    client: httpx.AsyncClient | None = None,
) -> list[dict[str, Any]]:
    """只读浏览 GitHub 公开 Skill 仓库目录（如 ``anthropics/skills``）。"""
    clean_repo = (repo or DEFAULT_GITHUB_SKILLS_REPO).strip().strip("/")
    if clean_repo.count("/") != 1:
        raise SkillIndexError(f"GitHub 仓库格式应为 owner/repo: {repo}")
    sub = (path or "").strip().strip("/")
    api_url = f"https://api.github.com/repos/{clean_repo}/contents" + (f"/{sub}" if sub else "")
    safe_url = _ensure_safe_https(api_url, resolver=resolver)
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "AstraTrade-Desktop/0.2"}
    try:
        if client is not None:
            resp = await client.get(safe_url, headers=headers, timeout=timeout_seconds)
        else:
            async with httpx.AsyncClient(timeout=timeout_seconds, trust_env=False) as http:
                resp = await http.get(safe_url, headers=headers)
        resp.raise_for_status()
        entries = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        msg = str(exc)
        if "403" in msg and "rate limit" in msg.lower():
            raise SkillIndexError(
                f"GitHub API 触发匿名限流（403），建议切回 skills.sh 搜索或稍后重试 ({clean_repo})"
            ) from exc
        raise SkillIndexError(f"浏览 GitHub 仓库失败 ({clean_repo}): {exc}") from exc

    if not isinstance(entries, list):
        return []
    result: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, Mapping) or entry.get("type") != "dir":
            continue
        name = str(entry.get("name") or "").strip()
        if not name:
            continue
        result.append(
            {
                "name": name,
                "repo": clean_repo,
                "path": str(entry.get("path") or name),
                "html_url": str(entry.get("html_url") or ""),
                "raw_skill_md": (
                    f"https://raw.githubusercontent.com/{clean_repo}/main/"
                    f"{entry.get('path') or name!s}/SKILL.md"
                ),
            }
        )
    return result


async def browse_mcp_registry_page(
    *,
    registry_url: str = DEFAULT_MCP_REGISTRY_URL,
    search: str = "",
    cursor: str = "",
    limit: int = 30,
    timeout_seconds: float = 15.0,
    resolver: ResolverFunc | None = None,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """分页浏览官方 MCP Registry ``v0.1/servers``（返回 ``items`` 与 ``next_cursor``）。"""
    safe_url = _ensure_safe_https(registry_url, resolver=resolver)
    params: dict[str, Any] = {"limit": max(1, min(int(limit), 100))}
    clean_search = (search or "").strip()
    if len(clean_search) >= 3:
        params["search"] = clean_search
    clean_cursor = (cursor or "").strip()
    if clean_cursor:
        params["cursor"] = clean_cursor
    try:
        if client is not None:
            resp = await client.get(safe_url, params=params, timeout=timeout_seconds)
        else:
            async with httpx.AsyncClient(timeout=timeout_seconds, trust_env=False) as http:
                resp = await http.get(safe_url, params=params)
        resp.raise_for_status()
        payload = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise SkillIndexError(f"浏览 MCP Registry 失败: {exc}") from exc

    raw_servers = payload.get("servers") if isinstance(payload, Mapping) else payload
    if not isinstance(raw_servers, list):
        return {"items": [], "next_cursor": "", "count": 0}

    metadata = payload.get("metadata") if isinstance(payload, Mapping) else None
    next_cursor = (
        str(metadata.get("nextCursor") or "").strip() if isinstance(metadata, Mapping) else ""
    )

    items: list[dict[str, Any]] = []
    for entry in raw_servers:
        if not isinstance(entry, Mapping):
            continue
        raw_srv = entry.get("server")
        server: Mapping[str, Any] = raw_srv if isinstance(raw_srv, Mapping) else entry
        name = str(server.get("name") or "").strip()
        if not name:
            continue
        repo_info = server.get("repository")
        repo_url = str(repo_info.get("url") or "") if isinstance(repo_info, Mapping) else ""
        packages = server.get("packages")
        pkg_count = len(packages) if isinstance(packages, list) else 0
        items.append(
            {
                "name": name,
                "description": str(server.get("description") or ""),
                "version": str(server.get("version") or ""),
                "repository_url": repo_url,
                "package_count": pkg_count,
                "trust": "external",
                "default_enabled_for": ["chat"],
                "default_policy": "ask",
            }
        )
    return {"items": items, "next_cursor": next_cursor, "count": len(items)}


async def browse_mcp_registry(
    *,
    registry_url: str = DEFAULT_MCP_REGISTRY_URL,
    search: str = "",
    cursor: str = "",
    limit: int = 20,
    timeout_seconds: float = 15.0,
    resolver: ResolverFunc | None = None,
    client: httpx.AsyncClient | None = None,
) -> list[dict[str, Any]]:
    """只读浏览官方 MCP Registry ``v0.1/servers`` 清单（支持 >=3 字符搜索）。"""
    page = await browse_mcp_registry_page(
        registry_url=registry_url,
        search=search,
        cursor=cursor,
        limit=limit,
        timeout_seconds=timeout_seconds,
        resolver=resolver,
        client=client,
    )
    items = page.get("items")
    return list(items) if isinstance(items, list) else []


__all__ = [
    "DEFAULT_GITHUB_SKILLS_REPO",
    "DEFAULT_MCP_REGISTRY_URL",
    "DEFAULT_SKILLS_SH_QUERY",
    "DEFAULT_SKILLS_SH_URL",
    "SkillIndexError",
    "browse_github_skills",
    "browse_mcp_registry",
    "browse_mcp_registry_page",
    "download_and_verify_skill_zip",
    "download_github_skill_md",
    "fetch_curated_skill_index",
    "resolve_and_download_github_skill_md",
    "search_skills_sh",
]
