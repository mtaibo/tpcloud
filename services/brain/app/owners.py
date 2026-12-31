"""Whether the account behind a grant still exists, asked to auth (on this machine) and cached, so
the grants and tokens of a deleted account stop working within minutes, whatever else happens."""

from __future__ import annotations

import os
import time
import urllib.parse

import httpx

AUTH_SERVICE_URL = os.getenv("AUTH_SERVICE_URL", "http://auth:8000")
# What proves to auth that this is Brain and not another program on the machine (see auth's
# require_internal_service).
INTERNAL = {"X-TPCloud-Internal-Key": os.getenv("TPCLOUD_INTERNAL_KEY", "")}
TTL = 300.0

_client = httpx.AsyncClient(timeout=5.0)
_known: dict[str, tuple[bool, float]] = {}


async def exists(owner: str) -> bool:
    now = time.monotonic()
    hit = _known.get(owner)
    if hit and hit[1] > now:
        return hit[0]
    try:
        r = await _client.get(f"{AUTH_SERVICE_URL}/internal/accounts/{urllib.parse.quote(owner)}", headers=INTERNAL)
        if r.status_code == 200:
            value = bool(r.json().get("exists"))
            _known[owner] = (value, now + TTL)
            return value
    except (httpx.HTTPError, ValueError):
        pass
    # Auth didn't answer (restarting, or an older auth without the endpoint): keep what was known
    # last, and an account never seen deleted counts as there. Everything else is down with auth.
    return hit[0] if hit else True


def forget() -> None:
    _known.clear()
