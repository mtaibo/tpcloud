"""Authorization tiers for every route in `services/auth`.

Every endpoint MUST declare the narrowest dependency for its job (enforced by
`tests/test_auth_invariants.py`, which fails CI if a new route is added without classifying its
tier):

  1. Public                — no auth dependency (explicitly listed in the invariant matrix)
  2. require_half_session  — unverified password session waiting for TOTP or enrollment
  3. require_login /       — verified full session + existing user (NEVER accepts home tokens)
     current_session
  4. require_recent_auth / — tier 3 + `reauth_at` within REAUTH_WINDOW (5 min); required for all
     current_recent_session  credential, factor, QR-approve, and lasting-session mutations
  5. require_admin         — tier 3 + `user.is_admin`
  6. require_recent_admin  — tier 4 + `user.is_admin`
  7. require_internal_loopback — loopback only, never through a proxy
  8. require_internal_service  — tier 7 + the key the supervisor gives only TPCloud's own services
                                 (`/internal/*`): modules and shells on the machine are loopback too

Home-route tokens (`home_...`) are intentionally rejected by every dependency here: they are only
accepted inside `routes/passkey.py` (`/validate` for GET/HEAD and `/me` with `recent_auth=False`).
"""

import hmac
import os
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Request
from sqlmodel import Session as DBSession

from database import get_session
from models import Session as SessionModel, User
from security import session_token
from sessions import find_session
from utils import as_utc

INTERNAL_KEY = os.getenv("TPCLOUD_INTERNAL_KEY", "")

# How recently its owner must have proved who they are (a passkey, the password with its code, or a
# step-up at /auth/reauth) for a session to make a sensitive change: passkeys, password, two-step
# verification, approving a sign-in, managing users and the host.
REAUTH_WINDOW = timedelta(minutes=5)
# How long after signing in the login page may still settle the session's lifetime.
SIGNIN_WINDOW = timedelta(minutes=15)


def _get_db_session_and_user(request: Request, session: DBSession) -> tuple[SessionModel, User]:
    # Never a home-route token: those only stand in for a session to read files (security.py).
    db_session = find_session(session, session_token(request, allow_home=False))
    if not db_session:
        raise HTTPException(status_code=401, detail="Not authenticated")
    if as_utc(db_session.expires_at) <= datetime.now(timezone.utc):
        raise HTTPException(status_code=401, detail="Session expired.")

    user = session.get(User, db_session.user_id)
    if not user:
        raise HTTPException(status_code=401, detail="User not found.")

    return db_session, user


def require_half_session(request: Request, session: DBSession = Depends(get_session)) -> tuple[SessionModel, User]:
    """A password sign-in still waiting for its second factor (or initial TOTP enrollment)."""
    db_session = find_session(session, session_token(request, allow_home=False))
    if not db_session:
        raise HTTPException(status_code=401, detail="Invalid session.")
    if as_utc(db_session.expires_at) <= datetime.now(timezone.utc):
        raise HTTPException(status_code=401, detail="That took too long. Please sign in again.")
    user = session.get(User, db_session.user_id)
    if not user:
        raise HTTPException(status_code=401, detail="User not found.")
    return db_session, user


def current_session(request: Request, session: DBSession = Depends(get_session)) -> SessionModel:
    db_session, _ = _get_db_session_and_user(request, session)
    if not db_session.totp_verified:
        raise HTTPException(status_code=403, detail="Two-step verification pending")
    return db_session


def require_login(request: Request, session: DBSession = Depends(get_session)) -> User:
    db_session, user = _get_db_session_and_user(request, session)
    if not db_session.totp_verified:
        raise HTTPException(status_code=403, detail="Two-step verification pending")
    return user


def recently_authenticated(db_session: SessionModel) -> bool:
    at = as_utc(db_session.reauth_at)
    return at is not None and datetime.now(timezone.utc) - at <= REAUTH_WINDOW


def current_recent_session(
    request: Request, session: DBSession = Depends(get_session)
) -> tuple[SessionModel, User]:
    """Both the verified session row and its user, requiring a fresh step-up (`reauth_at`)."""
    db_session, user = _get_db_session_and_user(request, session)
    if not db_session.totp_verified:
        raise HTTPException(status_code=403, detail="Two-step verification pending")
    if not recently_authenticated(db_session):
        raise HTTPException(status_code=403, detail="reauth_required")
    return db_session, user


def current_fresh_session(
    request: Request, session: DBSession = Depends(get_session)
) -> tuple[SessionModel, User]:
    """A verified session that was signed in a moment ago (`SIGNIN_WINDOW`) or stepped up recently.
    For the login page's own follow-ups ("keep me signed in?"), which come right after any kind of
    sign-in, including a first TOTP enrolment that grants no step-up: a session stolen later can't use
    them to stretch itself to 30 days."""
    db_session, user = _get_db_session_and_user(request, session)
    if not db_session.totp_verified:
        raise HTTPException(status_code=403, detail="Two-step verification pending")
    created = as_utc(db_session.created_at)
    fresh = created is not None and datetime.now(timezone.utc) - created <= SIGNIN_WINDOW
    if not fresh and not recently_authenticated(db_session):
        raise HTTPException(status_code=403, detail="reauth_required")
    return db_session, user


def require_recent_auth(
    pair: tuple[SessionModel, User] = Depends(current_recent_session),
) -> User:
    """`require_login`, and its owner proved who they are in the last few minutes. Otherwise a 403
    the apps recognise (`reauth_required`): they ask for a passkey or a code (/auth/reauth) and try
    again. A stolen session alone can't add a passkey, change the password or approve a sign-in."""
    return pair[1]


def require_admin(user: User = Depends(require_login)) -> User:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Admin required")
    return user


def require_recent_admin(user: User = Depends(require_recent_auth)) -> User:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Admin required")
    return user


def require_internal_loopback(request: Request) -> None:
    """Loopback-only service-to-service endpoints: refused if called from outside localhost or
    through any proxy (Caddy always injects X-Real-IP / X-Forwarded-For)."""
    if (
        request.client is None
        or request.client.host not in ("127.0.0.1", "::1")
        or request.headers.get("x-forwarded-for")
        or request.headers.get("x-real-ip")
    ):
        raise HTTPException(status_code=404)


def require_internal_service(request: Request) -> None:
    """`require_internal_loopback`, and the caller holds the key the supervisor gives only to
    TPCloud's own services (Brain): every module and shell on this machine is loopback too."""
    require_internal_loopback(request)
    key = request.headers.get("x-tpcloud-internal-key") or ""
    if not INTERNAL_KEY or not hmac.compare_digest(key.encode(), INTERNAL_KEY.encode()):
        raise HTTPException(status_code=404)
