"""SSRF guard for every outbound URL TestPilot fetches.

Blocks private / loopback / link-local / reserved IPs and cloud metadata
endpoints. The ONLY exception is the bundled sample app: localhost (or the
in-process test host) URLs whose path starts with /sample-app or /sample-api.
"""
import ipaddress
import socket
from urllib.parse import urlparse

METADATA_HOSTS = {"metadata.google.internal", "metadata", "instance-data"}
SAMPLE_HOSTS = {"localhost", "127.0.0.1", "::1", "testserver"}
SAMPLE_PREFIXES = ("/sample-app", "/sample-api")


class UnsafeURLError(ValueError):
    pass


def is_sample_url(url: str) -> bool:
    p = urlparse(url)
    return (p.hostname or "") in SAMPLE_HOSTS and p.path.startswith(SAMPLE_PREFIXES)


def validate_url(url: str, *, allow_sample: bool = True) -> str:
    p = urlparse(url)
    if p.scheme not in ("http", "https"):
        raise UnsafeURLError(f"Only http/https URLs are allowed: {url}")
    host = p.hostname or ""
    if not host:
        raise UnsafeURLError(f"URL has no host: {url}")
    if allow_sample and is_sample_url(url):
        return url
    if host.lower() in METADATA_HOSTS:
        raise UnsafeURLError("Cloud metadata endpoints are blocked")
    # Resolve and check every address the host maps to.
    try:
        infos = socket.getaddrinfo(host, p.port or (443 if p.scheme == "https" else 80))
    except socket.gaierror:
        # Unresolvable hosts will fail at fetch time; still block literal IPs below.
        infos = []
    candidates = {info[4][0] for info in infos}
    try:
        candidates.add(str(ipaddress.ip_address(host)))
    except ValueError:
        pass
    for raw in candidates:
        ip = ipaddress.ip_address(raw)
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            raise UnsafeURLError(f"Blocked non-public address {raw} for host {host}")
    return url


def same_domain(url: str, root_url: str) -> bool:
    a, b = urlparse(url), urlparse(root_url)
    return (a.hostname or "") == (b.hostname or "") and (a.port or None) == (b.port or None)
