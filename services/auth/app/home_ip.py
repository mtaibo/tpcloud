"""The home network's public addresses, to tell a browser on the public address that is in fact at
home (so the local address is reachable from it) without the page touching the local network.

Asked to Cloudflare's trace endpoint every ten minutes, over IPv4 and over IPv6 (the tunnel already
talks to Cloudflare; nothing about the requests is sent). A client is at home when its address is
this IPv4, or shares this IPv6's /64 (every device on the home network gets an address in it).
"""

import ipaddress
import threading
import time

import httpx

_lock = threading.Lock()
_v4: ipaddress.IPv4Address | None = None
_v6_net: ipaddress.IPv6Network | None = None
_started = False

TRACES = {
    4: "https://1.1.1.1/cdn-cgi/trace",
    6: "https://[2606:4700:4700::1111]/cdn-cgi/trace",
}


def _ask(url: str):
    try:
        r = httpx.get(url, timeout=5)
        for line in r.text.splitlines():
            if line.startswith("ip="):
                return ipaddress.ip_address(line[3:].strip())
    except Exception:
        return None
    return None


def _refresh_forever():
    global _v4, _v6_net
    while True:
        v4 = _ask(TRACES[4])
        v6 = _ask(TRACES[6])
        with _lock:
            if isinstance(v4, ipaddress.IPv4Address):
                _v4 = v4
            if isinstance(v6, ipaddress.IPv6Address):
                _v6_net = ipaddress.IPv6Network(f"{v6}/64", strict=False)
        time.sleep(600)


def start():
    global _started
    if not _started:
        _started = True
        threading.Thread(target=_refresh_forever, daemon=True).start()


def at_home(client_ip: str) -> bool:
    try:
        ip = ipaddress.ip_address(client_ip)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    with _lock:
        if isinstance(ip, ipaddress.IPv4Address):
            return _v4 is not None and ip == _v4
        return _v6_net is not None and ip in _v6_net


_reach: dict[str, tuple[float, bool]] = {}
REACH_TTL = 120


def reaches(origin: str) -> bool:
    """Whether a browser at home (on a local address) can open the public address `origin`: asked
    of that very address from here, which shares the home's connection. Having internet isn't
    enough: Spanish ISPs block some Cloudflare IPs during football matches, the public name among
    them, while 1.1.1.1 still answers. A failed ask takes seconds, so only the first one is waited
    for: after that the last answer is given and renewed in the background every two minutes."""
    with _lock:
        hit = _reach.get(origin)
        stale = hit is None or time.time() - hit[0] >= REACH_TTL
        if stale and hit is not None:
            _reach[origin] = (time.time(), hit[1])  # one renewal at a time
    if hit is None:
        return _check(origin)
    if stale:
        threading.Thread(target=_check, args=(origin,), daemon=True).start()
    return hit[1]


def _check(origin: str) -> bool:
    try:
        ok = httpx.get(f"{origin}/.well-known/tpcloud", timeout=3).status_code < 500
    except Exception:
        ok = False
    with _lock:
        _reach[origin] = (time.time(), ok)
    return ok
