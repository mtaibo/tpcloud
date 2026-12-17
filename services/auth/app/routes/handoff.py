"""One session per browser, valid on every one of the network's addresses.

Browsers keep cookies per name, so being signed in at cloud.example.com says nothing to
cloud.local, even though the same auth answers both. The same session is carried over instead:
the other address's cookie gets the very same token, so it's one session (one row in Devices,
renewed together, signing out on either ends it on both). It travels in a top-level visit, which
carries the address's own cookie:

  Pull (the login page at A, signed out, asks B; only public B, see the login page):
    A  POST /auth/handoff/begin        → a nonce, kept in a __Host- short cookie on A
    A  → B /auth/handoff/start?to=A&nonce=…
         B signed in: a one-time code (60 s) for A and that nonce → A /auth/handoff/finish?code=…
         B signed out:                                            → A /login?handoff=none
    A  /auth/handoff/finish             → the code's nonce must be A's cookie: B's session, here too

  Push (right after signing in at a local address A, so the public address B has it too):
    A  → B /auth/handoff/pull?from=A&back=<page on A>   B sets its nonce and asks A as above,
    and B's finish goes back to that page on A.

Every address named must be one of the network's own (no open redirect, no control characters), a
code works once, only on the address it was made for and only in the browser that started (the
__Host- nonce cookie), so nobody — not even a sibling subdomain — can sign a browser in as someone
else by cookie tossing or sending it a link.
"""

import secrets
import time
from datetime import datetime, timezone
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from sqlmodel import Session as DBSession

import home_ip
from config import ADDRESSES, HANDOFF_COOKIE, LOCAL_SEEN_COOKIE, NEXT_COOKIE
from database import get_session
from dependencies import _get_db_session_and_user
from security import (
    ExpiringDict,
    HOME_TOKEN_LIFETIME,
    clear_cookie,
    has_control_chars,
    issue_home_token,
    safe_origin_url,
    safe_path,
    session_token,
    set_session_cookie,
    set_short_cookie,
)
from sessions import find_session
from utils import as_utc, cookie_lifetime, get_client_ip

router = APIRouter(prefix="/auth/handoff")

NONCE_COOKIE = HANDOFF_COOKIE
LOCAL_SEEN_AGE = 365 * 24 * 3600
CODE_LIFETIME = 60

_codes = ExpiringDict(ttl=CODE_LIFETIME, max_size=5000)


def _origins() -> set[str]:
    return {f"{urlsplit(a).scheme}://{urlsplit(a).netloc}".lower() for a in ADDRESSES}


def _origin_of(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}".lower()


def _here(request: Request) -> str:
    """This request's origin as the browser sees it: every address of a network is https, and
    the gateway passes the browser's Host on."""
    return f"https://{(request.headers.get('host') or '').lower()}"


def _is_local(origin: str) -> bool:
    from routes.network import address_kind

    return any(_origin_of(a) == origin and address_kind(a) == "local" for a in ADDRESSES)


def _mark_local_seen(response) -> None:
    set_short_cookie(response, LOCAL_SEEN_COOKIE, "1", LOCAL_SEEN_AGE)


@router.post("/begin")
def begin(request: Request):
    """The login page, about to ask another address: a nonce for this browser, the network's
    addresses and, on a public address, a local one to ask when this browser is at home (its
    address is the home network's) and has been signed in there before: then that local address
    is reachable and may hold its session (signed in there with no internet, say)."""
    from routes.network import address_kind

    home_ip.start()
    nonce = secrets.token_urlsafe(24)
    addresses = [{"origin": _origin_of(a), "kind": address_kind(a)} for a in ADDRESSES]
    here = _here(request)
    local = None
    if not _is_local(here) and request.cookies.get(LOCAL_SEEN_COOKIE) and home_ip.at_home(get_client_ip(request)):
        local = next((a["origin"] for a in addresses if a["kind"] == "local"), None)
    # On a local address the browser is at home: whether it can open the public address, which the
    # page can't check itself (its policy only lets it talk to its own address). Sending it there
    # when it can't leaves it on a page that never loads instead of this login.
    public = next((a["origin"] for a in addresses if a["kind"] == "public" and a["origin"] != here), None)
    online = _is_local(here) and public is not None and home_ip.reaches(public)
    from config import passkey_address_for

    response = JSONResponse({
        "nonce": nonce, "addresses": addresses, "local": local, "online": online,
        # Where this network's passkeys are used when not here (cloud.local on a network with a domain).
        "passkey_address": passkey_address_for(request.headers.get("host", "")),
    })
    set_short_cookie(response, NONCE_COOKIE, nonce, 5 * 60)
    return response


@router.get("/start")
def start(request: Request, to: str, nonce: str, back: str | None = None, session: DBSession = Depends(get_session)):
    """On the address that may have the session: sends the browser back to `to` with a code if
    it's signed in here, or to its login page if not (to `back` for a push)."""
    origins = _origins()
    target = to.rstrip("/").lower()
    if target not in origins or target == _here(request) or not nonce or has_control_chars(nonce):
        raise HTTPException(status_code=400, detail="Not an address of this network.")
    clean_back = None
    if back is not None:
        clean_back = safe_origin_url(back, origins)
        if not clean_back:
            raise HTTPException(status_code=400, detail="Not an address of this network.")
    try:
        db_session, _ = _get_db_session_and_user(request, session)
        if not db_session.totp_verified or db_session.client_type != "web":
            raise HTTPException(status_code=401)
    except HTTPException:
        return RedirectResponse(clean_back or f"{target}/login?handoff=none", status_code=302)
    code = secrets.token_urlsafe(32)
    now = time.time()
    _codes.set(
        code,
        {
            # The token itself (the database only has its hash): the other address's cookie gets it.
            "token": session_token(request),
            "back": clean_back,
            "target": target,
            "source": urlsplit(_here(request)).hostname or "",
            "nonce": nonce,
            "expires": now + CODE_LIFETIME,
        },
    )
    response = RedirectResponse(f"{target}/auth/handoff/finish?code={quote(code)}", status_code=302)
    if _is_local(target):
        _mark_local_seen(response)
    return response


@router.get("/finish")
def finish(request: Request, code: str, session: DBSession = Depends(get_session)):
    """Back on the address that had no session: the same session becomes valid here too (its
    cookie, with its token), and the browser goes where it was headed."""
    entry = _codes.pop(code)
    nonce = request.cookies.get(NONCE_COOKIE)
    ok = (
        entry is not None
        and entry["expires"] >= time.time()
        and entry["target"] == _here(request)
        and nonce is not None
        and secrets.compare_digest(entry["nonce"], nonce)
    )
    db_session = find_session(session, entry["token"]) if ok else None
    if db_session and (not db_session.totp_verified or as_utc(db_session.expires_at) <= datetime.now(timezone.utc)):
        db_session = None
    if not db_session:
        response = RedirectResponse((entry or {}).get("back") or "/login?handoff=none", status_code=302)
        clear_cookie(response, NONCE_COOKIE)
        return response
    response = RedirectResponse(entry["back"] or safe_path(request.cookies.get(NEXT_COOKIE)), status_code=302)
    set_session_cookie(response, entry["token"], cookie_lifetime(db_session))
    clear_cookie(response, NONCE_COOKIE)
    clear_cookie(response, NEXT_COOKIE)
    if _is_local(_origin_of(f"https://{entry['source']}")):
        _mark_local_seen(response)
    return response


@router.get("/pull")
def pull(request: Request, back: str):
    """On a public address, sent here by a local one right after signing in there: asks it for
    its session (as a pull would) and goes back to `back`, on that address, with it here too."""
    origins = _origins()
    clean_back = safe_origin_url(back, origins)
    source = _origin_of(clean_back) if clean_back else ""
    here = _here(request)
    if not clean_back or source not in origins or source == here:
        raise HTTPException(status_code=400, detail="Not an address of this network.")
    nonce = secrets.token_urlsafe(24)
    response = RedirectResponse(
        f"{source}/auth/handoff/start?to={quote(here, safe='')}&nonce={quote(nonce)}&back={quote(clean_back, safe='')}",
        status_code=302,
    )
    set_short_cookie(response, NONCE_COOKIE, nonce, 5 * 60)
    return response


@router.post("/local-route")
def local_route(request: Request, session: DBSession = Depends(get_session)):
    """For the public address's pages (Files, Photos) at home: the local address to fetch their
    heavy content from, and a token standing in for this session there for an hour (its cookie
    can't go). Nothing when the browser isn't at home or this already is the local address: then
    everything goes through the public address as usual."""
    here = _here(request)
    local = None
    if not _is_local(here) and home_ip.at_home(get_client_ip(request)):
        from routes.network import address_kind

        local = next((_origin_of(a) for a in ADDRESSES if address_kind(a) == "local"), None)
    if not local:
        return {"local": None}
    db_session, _ = _get_db_session_and_user(request, session)
    if not db_session.totp_verified or db_session.client_type != "web":
        raise HTTPException(status_code=403, detail="Two-step verification pending")
    return {"local": local, "token": issue_home_token(session_token(request)), "expires_in": HOME_TOKEN_LIFETIME}
