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
_last_ok = 0.0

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
    global _v4, _v6_net, _last_ok
    while True:
        v4 = _ask(TRACES[4])
        v6 = _ask(TRACES[6])
        with _lock:
            if v4 or v6:
                _last_ok = time.time()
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


def online() -> bool:
    """Whether the home has internet now, so a browser at home (on a local address) can reach the
    public one: Cloudflare answered in the last quarter of an hour, or answers a quick ask now."""
    global _last_ok
    if time.time() - _last_ok < 900:
        return True
    if _ask(TRACES[4]) is not None or _ask(TRACES[6]) is not None:
        _last_ok = time.time()
        return True
    return False
