"""Whether a machine is on. It says so itself, every few seconds, and says goodbye before it shuts
down or sleeps. When it goes quiet without a goodbye, the server knocks on it: an answer means it's on
with its agent stopped; none can be a power cut or just no network, so it's never called "off"."""

import asyncio
import ipaddress
import time

from .store import Machine

EVERY = 15       # seconds between reports
LIVE_EVERY = 2   # while someone is looking
QUIET_AFTER = 45
# A machine going down still answers for a moment; one that restarts should be back by then.
SETTLES = 60
RESTARTS_WITHIN = 300
KNOCK_PORTS = (22, 47989)
KNOCK_CACHE = 15

_TAILNET = ipaddress.ip_network("100.64.0.0/10")
_knocks: dict[str, tuple[float, bool]] = {}


def _address(text: str) -> str | None:
    """Only addresses at home or in the tailnet: a report can't send the server knocking elsewhere."""
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return None
    if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        return None
    return str(ip) if ip.is_private or (ip.version == 4 and ip in _TAILNET) else None


async def _open(ip: str, port: int) -> bool:
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(ip, port), 1.5)
    except ConnectionRefusedError:
        return True  # nobody listens there, but something said so
    except (OSError, asyncio.TimeoutError):
        return False
    writer.close()
    return True


async def answers(m: Machine) -> bool:
    known = _knocks.get(m.id)
    if known and time.monotonic() - known[0] < KNOCK_CACHE:
        return known[1]
    net = m.report.get("network") or {}
    ips = [ip for ip in (_address(net.get("tailscale") or ""), _address(net.get("ip") or "")) if ip]
    found = any(await asyncio.gather(*(_open(ip, port) for ip in ips for port in KNOCK_PORTS)))
    _knocks[m.id] = (time.monotonic(), found)
    return found


async def state_of(m: Machine) -> tuple[str, float | None]:
    """(state, since when): on, off, asleep, restarting, silent (on, its agent isn't), lost or new."""
    now = time.time()
    if m.bye and m.bye_at:
        gone = now - m.bye_at
        if m.bye == "restart" and gone < RESTARTS_WITHIN:
            return "restarting", m.bye_at
        if gone > SETTLES and await answers(m):
            return "silent", m.bye_at
        return {"off": "off", "sleep": "asleep", "restart": "lost"}[m.bye], m.bye_at
    if m.seen is None:
        return "new", m.created
    if now - m.seen <= QUIET_AFTER:
        return "on", m.report.get("booted")
    return ("silent" if await answers(m) else "lost"), m.seen
