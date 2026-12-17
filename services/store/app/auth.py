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
_CACHE_MAX = 500
_in_flight: dict[tuple[str, str], asyncio.Future] = {}

# Read-only Store paths a home-route token (`home=True`) is allowed to fetch at home (matching
# `web/cloud/public/sw-local.js`). Never writes, never /api/shares, /api/backup, /api/admin, etc.
_HOME_ALLOWED_PREFIXES = (
    "/api/files/list",
    "/api/files/search",
    "/api/files/tree",
    "/api/files/thumbnail",
    "/api/files/poster",
    "/api/files/preview",
    "/api/files/view",
    "/api/files/download",
    "/api/files/download-zip",
    "/api/files/disk",
    "/api/photos",
    "/api/albums",
)


def _home_path_allowed(request: Request) -> bool:
    if request.method not in ("GET", "HEAD"):
        return False
    path = request.url.path
    if path.startswith("/api/photos/sanitize"):
        return False
    return any(path == p or path.startswith(p + "/") for p in _HOME_ALLOWED_PREFIXES)


def _credentials(request: Request) -> tuple[str, str]:
    """What proves who's asking: only the session cookie value (ignoring unrelated cookies so
    random cookie padding cannot explode `_cache`) and the Authorization header."""
    sess_cookie = (
        request.cookies.get("__Host-tpcloud_session")
        or request.cookies.get("tpcloud_session")
        or ""
    )
    cookie_header = f"__Host-tpcloud_session={sess_cookie}; tpcloud_session={sess_cookie}" if sess_cookie else ""
    return cookie_header, request.headers.get("authorization", "")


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


async def get_current_user(request: Request, *, fresh: bool = False) -> dict:
    internal = _internal_user(request)
    if internal is not None:
        return internal
    cookie = _credentials(request)
    now = time.monotonic()

    cached = None if fresh else _cache.get(cookie)
    if cached and cached[1] > now:
        user = cached[0]
    else:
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

    if user.get("home") and not _home_path_allowed(request):
        raise HTTPException(status_code=403, detail="Home-route token cannot access this endpoint")
    return user


async def _lookup(cookie: tuple[str, str]) -> dict | None:
    cookies, authorization = cookie
    headers = {"cookie": cookies} if cookies else {}
    if authorization:
        headers["authorization"] = authorization
    resp = await _client.get(f"{AUTH_SERVICE_URL}/auth/passkey/me", headers=headers)
    if resp.status_code != 200:
        _cache.pop(cookie, None)
        return None

    now = time.monotonic()
    user = resp.json()
    if len(_cache) >= _CACHE_MAX and cookie not in _cache:
        stale = [k for k, v in _cache.items() if v[1] <= now]
        for k in stale:
            del _cache[k]
        while len(_cache) >= _CACHE_MAX:
            del _cache[next(iter(_cache))]
    _cache[cookie] = (user, now + _CACHE_TTL)
    return user
