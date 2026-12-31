import asyncio
import os
import time

import httpx
from fastapi import HTTPException, Request

AUTH_SERVICE_URL = os.getenv("AUTH_SERVICE_URL", "http://auth:8000")

_client = httpx.AsyncClient()
_cache: dict[str, tuple[dict, float]] = {}
# Short: a session signed out or revoked stops working here within seconds.
_CACHE_TTL = 5.0
_in_flight: dict[str, asyncio.Future] = {}


def client_ip(request) -> str | None:
    """The caller's address as the gateway saw it: X-Real-IP, which it sets itself from the
    addresses it trusts. The first X-Forwarded-For entry is whatever the client wrote there (the
    tunnel appends to it), so it never names who asked."""
    return (request.headers.get("x-real-ip") or "").strip() or None


def _credentials(request: Request) -> tuple[str, str]:
    """What proves who's asking: the session cookie (browsers) or a bearer token (the apps)."""
    session_cookie = ""
    for name in ("__Host-tpcloud_session", "tpcloud_session"):
        val = request.cookies.get(name)
        if val:
            session_cookie = f"{name}={val}"
            break
    return session_cookie, request.headers.get("authorization", "")


async def get_current_user(request: Request, *, fresh: bool = False) -> dict:
    cookie = _credentials(request)
    now = time.monotonic()

    if not fresh:
        cached = _cache.get(cookie)
        if cached and cached[1] > now:
            return cached[0]

    # A gallery asks for a couple of hundred thumbnails at once: they share one lookup instead of
    # each sending its own to auth while the cache is empty.
    pending = None if fresh else _in_flight.get(cookie)
    if pending is None:
        pending = asyncio.ensure_future(_lookup(cookie))
        if not fresh:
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
        while len(_cache) > 500:
            _cache.pop(next(iter(_cache)), None)
    return user
