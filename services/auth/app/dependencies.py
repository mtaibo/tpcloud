from fastapi import Depends, HTTPException, Request
from sqlmodel import Session as DBSession
from datetime import datetime, timedelta, timezone

from database import get_session
from models import Session as SessionModel, User
from security import session_token
from sessions import find_session
from utils import as_utc

# How recently its owner must have proved who they are (a passkey, the password with its code, or a
# step-up at /auth/reauth) for a session to make a sensitive change: passkeys, password, two-step
# verification, approving a sign-in, managing users and the host.
REAUTH_WINDOW = timedelta(minutes=5)


def _get_db_session_and_user(request: Request, session: DBSession):
    # Never a home-route token: those only stand in for a session to read files (security.py).
    db_session = find_session(session, session_token(request))
    if not db_session:
        raise HTTPException(status_code=401, detail="Not authenticated")
    if as_utc(db_session.expires_at) < datetime.now(timezone.utc):
        raise HTTPException(status_code=401, detail="Session expired.")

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


def require_recent_auth(request: Request, session: DBSession = Depends(get_session)) -> User:
    """`require_login`, and its owner proved who they are in the last few minutes. Otherwise a 403
    the apps recognise (`reauth_required`): they ask for a passkey or a code (/auth/reauth) and try
    again. A stolen session alone can't add a passkey, change the password or approve a sign-in."""
    db_session, user = _get_db_session_and_user(request, session)
    if not db_session.totp_verified:
        raise HTTPException(status_code=403, detail="Two-step verification pending")
    if not recently_authenticated(db_session):
        raise HTTPException(status_code=403, detail="reauth_required")
    return user


def require_admin(user: User = Depends(require_login)) -> User:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Admin required")
    return user


def require_recent_admin(user: User = Depends(require_recent_auth)) -> User:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Admin required")
    return user
