"""Three wrong passwords, or three wrong codes, and an account's password and codes stop working for
a day. Passkeys and QR sign-in never lock: whoever knows an email can lock its password, but the
owner still gets in with a passkey, and only the day passing or `sudo tpcloud users unlock <email>`
on the server opens it again (a restart doesn't).

Kept in the database (`users.password_failures`, `code_failures`, `locked_until`), so the count
survives restarts and the `tpcloud` command can clear it. Attempts are counted as they start, under
one lock: guesses sent all at once get three tries between them, never three each. An email with no
account gets the same answers from memory, so the lock tells nobody whether it exists.
"""

import threading
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from sqlmodel import Session as DBSession

from models import User
from utils import as_utc

MAX_FAILURES = 3
LOCK_FOR = timedelta(hours=24)
# Failures older than this are forgotten: three typos over a month don't lock anyone.
FORGET_AFTER = timedelta(hours=24)
# How long an attempt that was let through counts as running if nothing says how it ended.
PENDING_TTL = 30.0

PASSWORD = "password"
CODE = "code"
_COLUMN = {PASSWORD: "password_failures", CODE: "code_failures"}

_lock = threading.Lock()
# Attempts let through and still being checked, by (key, kind): monotonic start times.
_pending: dict[tuple[str, str], list[float]] = {}
# Emails with no account: failures and lock in memory only, answering exactly like a real one.
_ghosts: dict[str, dict] = {}
_GHOSTS_MAX = 10_000


class Locked(HTTPException):
    def __init__(self, until: datetime, email: str):
        super().__init__(
            status_code=429,
            detail=(
                "Too many wrong attempts: this account's password and codes are locked for a day. "
                "Sign in with a passkey, or unlock it on the server with "
                f"`sudo tpcloud users unlock {email}`."
            ),
        )
        self.until = until


def locked_response(exc: Locked) -> JSONResponse:
    return JSONResponse({"detail": exc.detail, "locked_until": exc.until.isoformat()}, status_code=429)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _monotonic() -> float:
    import time

    return time.monotonic()


def _running(key: str, kind: str) -> int:
    now = _monotonic()
    times = [t for t in _pending.get((key, kind), []) if now - t < PENDING_TTL]
    if times:
        _pending[(key, kind)] = times
    else:
        _pending.pop((key, kind), None)
    return len(times)


def _release(key: str, kind: str) -> None:
    times = _pending.get((key, kind))
    if times:
        times.pop(0)
        if not times:
            _pending.pop((key, kind), None)


def _state(db: DBSession, user: User | None, email: str) -> dict:
    """Failures and lock for an account (read fresh: the `tpcloud` command may have cleared it)."""
    if user is not None:
        db.refresh(user)
        return {
            PASSWORD: user.password_failures or 0,
            CODE: user.code_failures or 0,
            "last": as_utc(user.last_failure_at),
            "until": as_utc(user.locked_until),
        }
    ghost = _ghosts.get(email) or {}
    return {PASSWORD: ghost.get(PASSWORD, 0), CODE: ghost.get(CODE, 0), "last": ghost.get("last"),
            "until": ghost.get("until")}


def _key(user: User | None, email: str) -> str:
    return f"user:{user.id}" if user is not None else f"email:{email}"


def begin(db: DBSession, user: User | None, email: str, kind: str) -> None:
    """Before checking a password or a code: refuses while the account is locked, or when the
    failures so far plus the attempts still running already make three. Counts this one as running."""
    email = email.strip().lower()
    key = _key(user, email)
    with _lock:
        state = _state(db, user, email)
        now = _now()
        if state["until"] and state["until"] > now:
            raise Locked(state["until"], email)
        failures = state[kind] if state["last"] and now - state["last"] < FORGET_AFTER else 0
        if failures + _running(key, kind) >= MAX_FAILURES:
            raise Locked(state["until"] or now + LOCK_FOR, email)
        _pending.setdefault((key, kind), []).append(_monotonic())


def failed(db: DBSession, user: User | None, email: str, kind: str) -> bool:
    """The password or code was wrong: one more failure, and the lock on the third. True if it
    just locked."""
    email = email.strip().lower()
    key = _key(user, email)
    with _lock:
        _release(key, kind)
        now = _now()
        state = _state(db, user, email)
        fresh = state["last"] and now - state["last"] < FORGET_AFTER
        counts = {k: (state[k] if fresh else 0) for k in (PASSWORD, CODE)}
        counts[kind] += 1
        just_locked = counts[kind] >= MAX_FAILURES
        until = now + LOCK_FOR if just_locked else state["until"]
        if user is not None:
            user.password_failures, user.code_failures = counts[PASSWORD], counts[CODE]
            user.last_failure_at = now
            user.locked_until = until
            db.add(user)
            db.commit()
        else:
            if len(_ghosts) >= _GHOSTS_MAX and email not in _ghosts:
                for old in [e for e, g in _ghosts.items() if not g.get("until") or g["until"] <= now]:
                    del _ghosts[old]
                while len(_ghosts) >= _GHOSTS_MAX:
                    del _ghosts[next(iter(_ghosts))]
            _ghosts[email] = {**counts, "last": now, "until": until}
        return just_locked


def succeeded(db: DBSession, user: User, email: str, kind: str) -> None:
    """The password or code was right: its failures start again from zero."""
    email = email.strip().lower()
    with _lock:
        _release(_key(user, email), kind)
        db.refresh(user)
        setattr(user, _COLUMN[kind], 0)
        if not (user.password_failures or user.code_failures):
            user.last_failure_at = None
        db.add(user)
        db.commit()


def abandoned(user: User | None, email: str, kind: str) -> None:
    """An attempt `begin` let through ended without a verdict (a request that expired, say)."""
    with _lock:
        _release(_key(user, email.strip().lower()), kind)


def status(user: User) -> dict:
    """For the account's own pages: whether its password and codes are locked, and until when."""
    until = as_utc(user.locked_until)
    locked = bool(until and until > _now())
    return {"locked_until": until.isoformat() if locked else None}


def unlock(db: DBSession, user: User) -> None:
    user.password_failures = 0
    user.code_failures = 0
    user.last_failure_at = None
    user.locked_until = None
    db.add(user)
    db.commit()


def clear_memory() -> None:
    """For the tests."""
    with _lock:
        _pending.clear()
        _ghosts.clear()
