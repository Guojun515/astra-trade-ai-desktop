"""精选 Skill 索引（index.json + sha256）、GitHub 仓库浏览与官方 MCP Registry v0.1 客户端。"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import httpx

from astra_trade.backend.modules.agent.tools.common import (
    ResolverFunc,
    SsrfBlockedError,
    validate_url,
)

DEFAULT_MCP_REGISTRY_URL = "https://registry.modelcontextprotocol.io/v0.1/servers"
DEFAULT_GITHUB_SKILLS_REPO = "anthropics/skills"
DEFAULT_MAX_PACKAGE_BYTES = 10 * 1024 * 1024


class SkillIndexError(ValueError):
    """索引拉取、哈希校验或 Registry 浏览失败。"""


def _ensure_safe_https(url: str, *, resolver: ResolverFunc | None = None) -> str:
    raw = (url or "").strip()
    if not raw.lower().startswith("https://"):
        raise SkillIndexError(f"远程索引仅允许 HTTPS 地址: {raw or '(空)'}")
    try:
        validated = validate_url(raw, resolver=resolver)
    except SsrfBlockedError as exc:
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


async def browse_mcp_registry(
    *,
    registry_url: str = DEFAULT_MCP_REGISTRY_URL,
    search: str = "",
    limit: int = 20,
    timeout_seconds: float = 15.0,
    resolver: ResolverFunc | None = None,
    client: httpx.AsyncClient | None = None,
) -> list[dict[str, Any]]:
    """只读浏览官方 MCP Registry ``v0.1/servers`` 清单（支持 >=3 字符搜索）。"""
    safe_url = _ensure_safe_https(registry_url, resolver=resolver)
    params: dict[str, Any] = {"limit": max(1, min(int(limit), 100))}
    clean_search = (search or "").strip()
    if len(clean_search) >= 3:
        params["search"] = clean_search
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
        return []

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
    return items


__all__ = [
    "DEFAULT_GITHUB_SKILLS_REPO",
    "DEFAULT_MCP_REGISTRY_URL",
    "SkillIndexError",
    "browse_github_skills",
    "browse_mcp_registry",
    "download_and_verify_skill_zip",
    "fetch_curated_skill_index",
]
