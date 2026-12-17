import asyncio
import hmac
import os
import time

import httpx
from fastapi import HTTPException, Request

AUTH_SERVICE_URL = os.getenv("AUTH_SERVICE_URL", "http://auth:8000")
# Brain reads its owner's files through this API as that owner. The key is made by the supervisor
# on every start and handed only to the two processes (never written to disk); the gateway strips
# these headers from anything coming from outside, and a request that came through a proxy is
# refused anyway.
INTERNAL_KEY = os.getenv("TPCLOUD_INTERNAL_KEY", "")

_client = httpx.AsyncClient()
_cache: dict[str, tuple[dict, float]] = {}
# Short: a session signed out or revoked stops working here within seconds.
_CACHE_TTL = 5.0
_in_flight: dict[str, asyncio.Future] = {}


def _credentials(request: Request) -> tuple[str, str]:
    """What proves who's asking: the session cookie (browsers) or a bearer token (the apps)."""
    return request.headers.get("cookie", ""), request.headers.get("authorization", "")


def _internal_user(request: Request) -> dict | None:
    key = request.headers.get("x-tpcloud-internal-key")
    if key is None:
        return None
    local = request.client is not None and request.client.host in ("127.0.0.1", "::1")
    proxied = request.headers.get("x-forwarded-for") or request.headers.get("x-real-ip")
    email = request.headers.get("x-tpcloud-internal-user", "").strip().lower()
    if not INTERNAL_KEY or not local or proxied or not email or not hmac.compare_digest(key, INTERNAL_KEY):
        raise HTTPException(status_code=401, detail="Not authenticated")
    return {"email": email, "is_admin": False, "internal": True}


async def get_current_user(request: Request) -> dict:
    internal = _internal_user(request)
    if internal is not None:
        return internal
    cookie = _credentials(request)
    now = time.monotonic()

    cached = _cache.get(cookie)
    if cached and cached[1] > now:
        return cached[0]

    # A gallery asks for a couple of hundred thumbnails at once: they share one lookup instead of
    # each sending its own to auth while the cache is empty.
    pending = _in_flight.get(cookie)
    if pending is None:
        pending = asyncio.ensure_future(_lookup(cookie))
        _in_flight[cookie] = pending
        pending.add_done_callback(lambda _: _in_flight.pop(cookie, None))
    user = await asyncio.shield(pending)
    if user is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


async def _lookup(cookie: tuple[str, str]) -> dict | None:
    cookies, authorization = cookie
    headers = {"cookie": cookies}
    if authorization:
        headers["authorization"] = authorization
    resp = await _client.get(f"{AUTH_SERVICE_URL}/auth/passkey/me", headers=headers)
    if resp.status_code != 200:
        _cache.pop(cookie, None)
        return None

    now = time.monotonic()
    user = resp.json()
    _cache[cookie] = (user, now + _CACHE_TTL)
    if len(_cache) > 500:
        cutoff = time.monotonic()
        stale = [k for k, v in _cache.items() if v[1] <= cutoff]
        for k in stale:
            del _cache[k]
    return user
