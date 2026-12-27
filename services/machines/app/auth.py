"""Who's asking: the owner's side checks the session against auth, like the other services."""

import os

import httpx
from fastapi import HTTPException, Request

AUTH_SERVICE_URL = os.getenv("AUTH_SERVICE_URL", "http://auth:8000")
_client = httpx.AsyncClient(timeout=10)


async def get_current_user(request: Request) -> dict:
    # Only what proves who's asking: never the rest of the browser's cookies.
    headers = {}
    session = request.cookies.get("__Host-tpcloud_session") or request.cookies.get("tpcloud_session")
    if session:
        headers["cookie"] = f"__Host-tpcloud_session={session}; tpcloud_session={session}"
    if authorization := request.headers.get("authorization"):
        headers["authorization"] = authorization
    if not headers:
        raise HTTPException(401, "Not authenticated")
    try:
        res = await _client.get(f"{AUTH_SERVICE_URL}/auth/passkey/me", headers=headers)
    except httpx.HTTPError:
        raise HTTPException(503, "Sign-in isn't answering right now")
    if res.status_code != 200:
        raise HTTPException(401, "Not authenticated")
    return res.json()


async def admin(request: Request) -> dict:
    """What runs on a machine and who's connected to it is for admins only."""
    user = await get_current_user(request)
    if user.get("home"):  # a home-route token only reads files
        raise HTTPException(401, "Not authenticated")
    if not user.get("is_admin"):
        raise HTTPException(403, "Admin required")
    return user


async def recent_admin(request: Request) -> dict:
    """`admin`, who also proved who they are a few minutes ago: adding a machine makes a lasting token."""
    user = await admin(request)
    if not user.get("recent_auth"):
        raise HTTPException(403, "reauth_required")
    return user
