"""网页抓取 SSRF 与 DNS 重绑定防护。"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlparse

BLOCKED_HOSTS = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "metadata.google.internal",
        "metadata.goog",
    }
)

IpAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
ResolverFunc = Callable[[str, int], list[str]]


class SsrfBlockedError(ValueError):
    """目标 URL 触发 SSRF 安全策略被拦截。"""


@dataclass(frozen=True, slots=True)
class ValidatedUrl:
    """已校验并固定解析 IP 的目标 URL。"""

    url: str
    scheme: str
    hostname: str
    port: int
    pinned_ip: str


def _is_forbidden_ip(ip: IpAddress) -> bool:
    """拦截内网、回环、链路本地、保留与多播地址。"""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return _is_forbidden_ip(ip.ipv4_mapped)
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def _default_resolve(hostname: str, port: int) -> list[str]:
    """使用系统 DNS 解析主机全部 A/AAAA 记录。"""
    infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    ips: list[str] = []
    for info in infos:
        raw = info[4][0]
        if raw and raw not in ips:
            ips.append(str(raw))
    return ips


def validate_url(
    url: str,
    *,
    resolver: ResolverFunc | None = None,
    check_ip: bool = True,
) -> ValidatedUrl:
    """校验 URL 协议与主机名；``check_ip=True`` 时同时执行 SSRF 内网/保留 IP 拦截。

    Raises:
        SsrfBlockedError: URL 协议非法、缺少主机名或（启用 ``check_ip`` 时）命中受限地址。
    """
    raw = (url or "").strip()
    if not raw:
        raise SsrfBlockedError("URL 不能为空")
    parsed = urlparse(raw)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise SsrfBlockedError(f"不支持的 URL 协议: {scheme or '(空)'}")
    if parsed.username or parsed.password:
        raise SsrfBlockedError("禁止在 URL 中携带认证信息")
    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise SsrfBlockedError("URL 缺少主机名")

    port = parsed.port or (443 if scheme == "https" else 80)
    if not check_ip:
        return ValidatedUrl(
            url=raw,
            scheme=scheme,
            hostname=hostname,
            port=port,
            pinned_ip="",
        )

    if hostname in BLOCKED_HOSTS or hostname.endswith(".local") or hostname.endswith(".internal"):
        raise SsrfBlockedError(f"禁止访问内部主机: {hostname}")

    # 主机名本身是 IP 字面量时直接校验。
    try:
        literal_ip = ipaddress.ip_address(hostname)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        if _is_forbidden_ip(literal_ip):
            raise SsrfBlockedError(f"禁止访问受限 IP: {literal_ip}")
        return ValidatedUrl(
            url=raw,
            scheme=scheme,
            hostname=hostname,
            port=port,
            pinned_ip=str(literal_ip),
        )

    resolve_fn = resolver or _default_resolve
    try:
        resolved_ips = resolve_fn(hostname, port)
    except OSError as exc:
        raise SsrfBlockedError(f"域名解析失败: {hostname} ({exc})") from exc
    if not resolved_ips:
        raise SsrfBlockedError(f"域名无有效解析记录: {hostname}")

    for raw_ip in resolved_ips:
        try:
            ip = ipaddress.ip_address(raw_ip)
        except ValueError as exc:
            raise SsrfBlockedError(f"无效解析地址: {raw_ip}") from exc
        if _is_forbidden_ip(ip):
            raise SsrfBlockedError(f"禁止访问受限地址: {hostname} -> {ip}")

    return ValidatedUrl(
        url=raw,
        scheme=scheme,
        hostname=hostname,
        port=port,
        pinned_ip=resolved_ips[0],
    )


__all__ = ["ResolverFunc", "SsrfBlockedError", "ValidatedUrl", "validate_url"]
