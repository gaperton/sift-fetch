"""SSRF guard: only fetch hosts that resolve exclusively to public addresses."""
import asyncio
import ipaddress
import time
from typing import cast

from ..config import ALLOW_PRIVATE

_dns_cache: dict[str, tuple[str | None, float]] = {}


def _ip_public(ip):
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


async def host_problem(host):
    """None if every address the host resolves to is public (or ALLOW_PRIVATE), else why not."""
    if ALLOW_PRIVATE:
        return None
    if not host:
        return "no host"
    host = host.strip("[]").lower()
    try:
        return None if _ip_public(ipaddress.ip_address(host)) else "blocked: private address"
    except ValueError:
        pass
    hit = _dns_cache.get(host)
    if hit and hit[1] > time.monotonic():
        return hit[0]
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None)
        public = bool(infos) and all(_ip_public(ipaddress.ip_address(cast(str, i[4][0]).split("%")[0])) for i in infos)
        problem = None if public else "blocked: private address"
    except OSError:
        problem = "dns: cannot resolve host"
    _dns_cache[host] = (problem, time.monotonic() + 60)
    return problem


async def host_allowed(host):
    return await host_problem(host) is None
