"""Reject outbound URLs that point at cloud metadata or, by default, private networks.

Loopback is allowed only when EVALHOST_ALLOW_PRIVATE=1 (local demo and tests). Metadata
addresses are never allowed, even if a suite or a comment names them.
"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

_METADATA_HOSTS = frozenset({"169.254.169.254", "metadata.google.internal", "metadata.internal"})


class SsrfError(Exception):
    pass


def _blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address, *, allow_private: bool) -> str | None:
    if ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        return f"{ip} is not an allowed destination"
    if ip.is_link_local or str(ip) == "169.254.169.254":
        return f"{ip} is a link-local or metadata address"
    if (ip.is_private or ip.is_loopback) and not allow_private:
        return f"{ip} is a private address (set EVALHOST_ALLOW_PRIVATE=1 only for local demos)"
    return None


def check_outbound(url: str, *, allow_private: bool) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise SsrfError(f"refusing non-http URL scheme: {parsed.scheme or '(none)'}")
    host = parsed.hostname
    if not host:
        raise SsrfError("URL has no host")
    if host.lower() in _METADATA_HOSTS:
        raise SsrfError(f"refusing metadata host {host}")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as exc:
        raise SsrfError(f"could not resolve {host}: {exc}") from exc
    seen: set[str] = set()
    for info in infos:
        raw = str(info[4][0])
        if raw in seen:
            continue
        seen.add(raw)
        reason = _blocked_ip(ipaddress.ip_address(raw), allow_private=allow_private)
        if reason:
            raise SsrfError(reason)
