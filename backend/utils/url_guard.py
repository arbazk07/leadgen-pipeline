"""
SSRF Protection for Target Scraping URLs
────────────────────────────────────────
Validates user-supplied target URLs before handing them to headless Chromium.
Allows only http/https schemes and blocks loopback, RFC1918 private, link-local
(including cloud metadata 169.254.169.254), multicast, and reserved IP ranges.
"""

from __future__ import annotations

import ipaddress
import re
import socket
from urllib.parse import urlparse

_SCHEME_PREFIX_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")


class UnsafeURLError(ValueError):
    """Raised when a URL fails SSRF safety validation."""


def _is_blocked_ip(ip_str: str) -> bool:
    ip = ipaddress.ip_address(ip_str)
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_scrape_url(raw_url: str, *, resolve_dns: bool = True) -> str:
    """Normalize and validate a target URL against SSRF attacks."""
    url = raw_url.strip()
    if not url:
        raise UnsafeURLError("URL must not be empty")
    if "://" not in url:
        if _SCHEME_PREFIX_RE.match(url):
            scheme = url.split(":", 1)[0]
            raise UnsafeURLError(f"Disallowed URL scheme: {scheme!r}")
        url = "https://" + url

    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https"):
        raise UnsafeURLError(f"Disallowed URL scheme: {parsed.scheme!r}")
    if parsed.username or parsed.password:
        raise UnsafeURLError("URLs containing embedded credentials are not allowed")

    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise UnsafeURLError("URL must contain a valid hostname")
    if (
        hostname in {"localhost", "localhost.localdomain"}
        or hostname.endswith(".local")
        or hostname.endswith(".internal")
    ):
        raise UnsafeURLError(f"Disallowed internal hostname: {hostname!r}")

    # Direct IP literal check (parse first so UnsafeURLError is never swallowed)
    parsed_ip = None
    try:
        parsed_ip = ipaddress.ip_address(hostname)
    except ValueError:
        parsed_ip = None

    if parsed_ip is not None:
        if _is_blocked_ip(hostname):
            raise UnsafeURLError(f"Blocked non-public IP address: {hostname}")
        return url

    if resolve_dns:
        try:
            infos = socket.getaddrinfo(
                hostname,
                parsed.port or (443 if parsed.scheme == "https" else 80),
                type=socket.SOCK_STREAM,
            )
        except socket.gaierror as exc:
            raise UnsafeURLError(f"Could not resolve hostname {hostname!r}") from exc
        for info in infos:
            ip_addr = info[4][0]
            if _is_blocked_ip(ip_addr):
                raise UnsafeURLError(f"Hostname {hostname!r} resolves to blocked IP {ip_addr}")

    return url
