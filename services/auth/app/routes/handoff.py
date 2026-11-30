"""Carrying a browser's session from one of the network's addresses to another.

Browsers keep cookies per name, so being signed in at cloud.example.com says nothing to
cloud.local, even though the same auth answers both. When the login page at one address (A) finds
no session, it asks another address (B) for it with a top-level visit, which carries B's cookie:

  A  POST /auth/handoff/begin        → a nonce, kept in a short cookie on A
  A  → B /auth/handoff/start?to=A&nonce=…
       B signed in: a one-time code (60 s) for A and that nonce → A /auth/handoff/finish?code=…
       B signed out:                                            → A /login?handoff=none
  A  /auth/handoff/finish             → the code's nonce must be A's cookie: a new session on A

The `to` address must be one of the network's own (no open redirect), the code works once, only on
the address it was made for, and only in the browser that started (the nonce), so nobody can sign a
browser in as someone else by sending it a link.
"""

import secrets
import threading
import time
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from sqlmodel import Session as DBSession

from config import ADDRESSES, NEXT_COOKIE
from database import get_session
from dependencies import _get_db_session_and_user
from models import User
from security import clear_cookie, safe_path, set_short_cookie
from sessions import start_session

router = APIRouter(prefix="/auth/handoff")

NONCE_COOKIE = "tpcloud_handoff"
CODE_LIFETIME = 60

_codes: dict[str, dict] = {}
_lock = threading.Lock()


def _origins() -> set[str]:
    return {f"{urlsplit(a).scheme}://{urlsplit(a).netloc}".lower() for a in ADDRESSES}


def _here(request: Request) -> str:
    """This request's origin as the browser sees it: every address of a network is https, and
    the gateway passes the browser's Host on."""
    return f"https://{(request.headers.get('host') or '').lower()}"


def _sweep(now: float) -> None:
    for code in [c for c, v in _codes.items() if v["expires"] < now]:
        _codes.pop(code, None)


@router.post("/begin")
def begin():
    """The login page, about to ask another address: a nonce for this browser."""
    from routes.network import address_kind

    nonce = secrets.token_urlsafe(24)
    addresses = [{"origin": f"{urlsplit(a).scheme}://{urlsplit(a).netloc}".lower(), "kind": address_kind(a)} for a in ADDRESSES]
    response = JSONResponse({"nonce": nonce, "addresses": addresses})
    set_short_cookie(response, NONCE_COOKIE, nonce, 5 * 60)
    return response


@router.get("/start")
def start(request: Request, to: str, nonce: str, session: DBSession = Depends(get_session)):
    """On the address that may have the session: sends the browser back to `to` with a code if
    it's signed in here, or to its login page if not."""
    target = to.rstrip("/").lower()
    if target not in _origins() or target == _here(request) or not nonce:
        raise HTTPException(status_code=400, detail="Not an address of this network.")
    try:
        db_session, user = _get_db_session_and_user(request, session)
        if not db_session.totp_verified:
            raise HTTPException(status_code=401)
    except HTTPException:
        return RedirectResponse(f"{target}/login?handoff=none", status_code=302)
    code = secrets.token_urlsafe(32)
    now = time.time()
    with _lock:
        _sweep(now)
        _codes[code] = {
            "user_id": user.id,
            "remember": db_session.remember,
            "target": target,
            "source": urlsplit(_here(request)).hostname or "",
            "nonce": nonce,
            "expires": now + CODE_LIFETIME,
        }
    return RedirectResponse(f"{target}/auth/handoff/finish?code={quote(code)}", status_code=302)


@router.get("/finish")
def finish(request: Request, background_tasks: BackgroundTasks, code: str, session: DBSession = Depends(get_session)):
    """Back on the address that had no session: the code becomes a session here, and the browser
    goes where it was headed."""
    with _lock:
        entry = _codes.pop(code, None)
    nonce = request.cookies.get(NONCE_COOKIE)
    ok = (
        entry is not None
        and entry["expires"] >= time.time()
        and entry["target"] == _here(request)
        and nonce is not None
        and secrets.compare_digest(entry["nonce"], nonce)
    )
    user = session.get(User, entry["user_id"]) if ok else None
    if not user:
        response = RedirectResponse("/login?handoff=none", status_code=302)
        clear_cookie(response, NONCE_COOKIE)
        return response
    response = RedirectResponse(safe_path(request.cookies.get(NEXT_COOKIE)), status_code=302)
    start_session(session, background_tasks, request, response, user, "handoff", entry["remember"], approved_by=entry["source"])
    clear_cookie(response, NONCE_COOKIE)
    clear_cookie(response, NEXT_COOKIE)
    return response
