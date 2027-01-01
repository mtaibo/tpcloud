"""Single source of truth for auth's security primitives.

Every route in `services/auth` must rely on these helpers instead of rolling its own crypto,
cookie handling, rate limiting, CSRF check, or redirect sanitisation. See
`projects/tpcloud/auth-security` in the brain and `tests/test_auth_invariants.py` for the
invariants enforced across all routes.
"""

import hashlib
import hmac
import secrets
import threading
import time
from collections import deque
from datetime import datetime
from urllib.parse import urlsplit

import bcrypt
import pyotp

from fastapi import HTTPException, Request, Response

from config import COOKIE_SECURE, SESSION_COOKIE
from utils import say

# Where a native app gets its session's token: it sends it back as `Authorization: Bearer`, so
# one session works on every address of the network (a cookie belongs to a single host).
SESSION_HEADER = "X-TP-Session"

# Password bounds: bcrypt 5.x rejects inputs over 72 UTF-8 bytes with ValueError instead of
# silently truncating, so every password write/check goes through the helpers below.
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_BYTES = 72

# Checked against when an account doesn't exist, has no password, or the input exceeds bcrypt's
# 72-byte limit, so failed attempts take constant time and never leak account existence.
_DUMMY_PASSWORD_HASH = bcrypt.hashpw(b"tpcloud-dummy-password", bcrypt.gensalt()).decode()


def validate_new_password(password: str, user=None) -> str:
    """Validates a password being created or changed (never strips whitespace: spaces may be
    intentional in passphrases)."""
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=say(
                user,
                f"The password must be at least {MIN_PASSWORD_LENGTH} characters long",
                f"La contraseña debe tener al menos {MIN_PASSWORD_LENGTH} caracteres",
            ),
        )
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        raise HTTPException(
            status_code=400,
            detail=say(
                user,
                f"The password can be at most {MAX_PASSWORD_BYTES} bytes long",
                f"La contraseña puede tener como máximo {MAX_PASSWORD_BYTES} bytes",
            ),
        )
    return password


def hash_password(password: str) -> str:
    """Hashes a validated password with bcrypt. Refuses >72 UTF-8 bytes cleanly."""
    encoded = password.encode("utf-8")
    if len(encoded) > MAX_PASSWORD_BYTES:
        raise ValueError(f"Password exceeds {MAX_PASSWORD_BYTES} UTF-8 bytes")
    return bcrypt.hashpw(encoded, bcrypt.gensalt()).decode()


def verify_password(password: str, stored_hash: str | None) -> bool:
    """Constant-time password check that never raises on >72-byte inputs or missing hashes."""
    encoded = password.encode("utf-8") if isinstance(password, str) else b""
    too_long = len(encoded) > MAX_PASSWORD_BYTES
    candidate = b"tpcloud-overlength-dummy" if too_long else encoded
    target = stored_hash if (stored_hash and not too_long) else _DUMMY_PASSWORD_HASH
    try:
        matched = bcrypt.checkpw(candidate, target.encode("utf-8"))
    except ValueError:
        return False
    return bool(stored_hash) and not too_long and matched


# Home-route tokens: the public address's pages, at home, fetch their heavy content (thumbnails,
# previews, videos, downloads) straight from the local address. The session cookie can't go there
# (another site's cookie, and HttpOnly besides), so the page gets one of these instead: a stand-in
# for its session for an hour, kept in memory (a restart just sends the page through the tunnel
# until it asks for a new one). See routes/handoff.py `local_route`.
HOME_TOKEN_PREFIX = "home_"
HOME_TOKEN_LIFETIME = 3600
MAX_HOME_TOKENS = 2000
_home_tokens: dict[str, tuple[str, float]] = {}
_home_lock = threading.Lock()


def issue_home_token(session_id: str) -> str:
    token = HOME_TOKEN_PREFIX + secrets.token_urlsafe(32)
    now = time.time()
    with _home_lock:
        for t in [t for t, (_, until) in _home_tokens.items() if until < now]:
            _home_tokens.pop(t, None)
        while len(_home_tokens) >= MAX_HOME_TOKENS:
            del _home_tokens[next(iter(_home_tokens))]
        _home_tokens[token] = (session_id, now + HOME_TOKEN_LIFETIME)
    return token


def _session_of_home_token(token: str) -> str | None:
    with _home_lock:
        entry = _home_tokens.get(token)
        if not entry or entry[1] < time.time():
            _home_tokens.pop(token, None)
            return None
        return entry[0]


def new_token() -> str:
    """A new session token (256 bits). Only its hash is stored (see `hash_token`)."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """What the database keeps of a session token: reading the database (or a backup of it) gives
    no session anyone can use."""
    return hashlib.sha256(token.encode()).hexdigest()


def session_token(request: Request, allow_home: bool = False) -> str | None:
    """The session a request carries: the cookie for browsers, the bearer token for the apps. A
    home-route token stands in for a browser's session only where `allow_home` says so: the session
    checks the gateway and the services make for reading files, never the account or admin API."""
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        return token
    scheme, _, value = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() == "bearer" and value.strip():
        value = value.strip()
        if value.startswith(HOME_TOKEN_PREFIX):
            return _session_of_home_token(value) if allow_home else None
        return value
    return None


def is_home_token(request: Request) -> bool:
    if request.cookies.get(SESSION_COOKIE):
        return False
    scheme, _, value = request.headers.get("Authorization", "").partition(" ")
    return scheme.lower() == "bearer" and value.strip().startswith(HOME_TOKEN_PREFIX)


# Requests that change something, refused when a browser says they come from another site or from
# another subdomain of this one (SameSite=Lax cookies still go to a same-site subdomain's requests).
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def cross_site(request: Request, origins: list[str]) -> bool:
    """Whether a state-changing request comes from a page that isn't one of this network's own.
    Native apps and the CLI send neither header and carry no browser cookies, so they pass."""
    if request.method not in UNSAFE_METHODS:
        return False
    origin = request.headers.get("Origin")
    if origin is not None:
        return origin.rstrip("/").lower() not in {o.lower() for o in origins}
    return request.headers.get("Sec-Fetch-Site", "").lower() in ("cross-site", "same-site")


def set_session_cookie(response: Response, session_id: str, max_age: int | None) -> None:
    """`max_age=None` makes it a browser-session cookie, gone when the browser closes."""
    response.set_cookie(
        key=SESSION_COOKIE,
        value=session_id,
        path="/",
        httponly=True,
        secure=COOKIE_SECURE,
        samesite="lax",
        max_age=max_age,
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(key=SESSION_COOKIE, path="/", secure=COOKIE_SECURE, httponly=True, samesite="lax")


def set_short_cookie(response: Response, key: str, value: str, max_age: int) -> None:
    response.set_cookie(
        key=key, value=value, path="/", httponly=True, secure=COOKIE_SECURE, samesite="lax", max_age=max_age
    )


def clear_cookie(response: Response, key: str) -> None:
    response.delete_cookie(key=key, path="/", secure=COOKIE_SECURE, httponly=True, samesite="lax")


def has_control_chars(value: str) -> bool:
    return any(ord(c) < 0x20 or ord(c) == 0x7F for c in value)


def safe_path(value: str | None) -> str:
    """Only ever a path on this host, so nothing can send a person elsewhere after signing in."""
    if not value or not value.startswith("/") or "\\" in value:
        return "/"
    # Browsers drop tabs and newlines from a URL, so "/\t/evil.com" would become "//evil.com".
    if has_control_chars(value):
        return "/"
    if value.startswith("//"):
        return "/"
    if value == "/login" or value.startswith("/login/") or value.startswith("/login?"):
        return "/"
    return value[:2000]


def safe_origin_url(url: str | None, allowed_origins: set[str]) -> str | None:
    """Validates a full URL (e.g. handoff `back`): no control chars or backslashes, and its
    origin must belong to `allowed_origins`."""
    if not url or has_control_chars(url) or "\\" in url:
        return None
    parts = urlsplit(url)
    origin = f"{parts.scheme}://{parts.netloc}".lower()
    if parts.scheme not in ("http", "https") or not parts.netloc or origin not in allowed_origins:
        return None
    return url[:2000]


# How long an attempt let through by `FailureLimiter.check` counts as running if nothing says how it
# ended (a success that doesn't reset its key, an error): longer than any password or code check.
PENDING_ATTEMPT_TTL = 30.0


class FailureLimiter:
    """Thread-safe sliding-window failure counter per key (email, IP, user). Strictly bounded to
    `max_keys` with expired pruning + oldest-key FIFO eviction so random keys cannot grow memory
    or CPU unboundedly."""

    def __init__(self, limit: int, window_seconds: float, max_keys: int = 10_000):
        self.limit = limit
        self.window = window_seconds
        self.max_keys = max_keys
        self._failures: dict[str, deque[float]] = {}
        # Attempts let through and not finished yet (`check` → `fail`/`reset`), so a burst sent at
        # once can't all pass before the first of them is counted (the password check takes time).
        self._pending: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str, now: float) -> deque[float]:
        failures = self._failures.get(key)
        if failures is None:
            return deque()
        while failures and failures[0] <= now - self.window:
            failures.popleft()
        if not failures:
            del self._failures[key]
        return failures

    def _in_flight(self, key: str, now: float) -> deque[float]:
        pending = self._pending.get(key)
        if pending is None:
            return deque()
        while pending and pending[0] <= now - PENDING_ATTEMPT_TTL:
            pending.popleft()
        if not pending:
            del self._pending[key]
        return pending

    def check(self, *keys: str, reserve: bool = True) -> None:
        """Refuses once the failures so far and the attempts still running reach the limit, and
        counts this one as running (until its `fail`, `done`, `reset`, or PENDING_ATTEMPT_TTL).
        `reserve=False` only looks, for a step that never fails by itself (starting a sign-in)."""
        now = time.monotonic()
        with self._lock:
            blocked = any(len(self._recent(k, now)) + len(self._in_flight(k, now)) >= self.limit for k in keys)
            if not blocked and reserve:
                if len(self._pending) >= self.max_keys:
                    for k in list(self._pending):
                        self._in_flight(k, now)
                    while len(self._pending) >= self.max_keys:
                        del self._pending[next(iter(self._pending))]
                for k in keys:
                    self._pending.setdefault(k, deque()).append(now)
        if blocked:
            raise HTTPException(status_code=429, detail="Too many attempts. Wait a few minutes.")

    def fail(self, *keys: str) -> None:
        now = time.monotonic()
        with self._lock:
            for k in keys:
                pending = self._pending.get(k)
                if pending:
                    pending.popleft()
                    if not pending:
                        del self._pending[k]
            if len(self._failures) >= self.max_keys:
                for k in list(self._failures):
                    self._recent(k, now)
                while len(self._failures) >= self.max_keys:
                    del self._failures[next(iter(self._failures))]
            for k in keys:
                self._failures.setdefault(k, deque()).append(now)

    def done(self, *keys: str) -> None:
        """An attempt `check` let through went right: it no longer counts as running."""
        with self._lock:
            for k in keys:
                pending = self._pending.get(k)
                if pending:
                    pending.popleft()
                    if not pending:
                        del self._pending[k]

    def reset(self, *keys: str) -> None:
        with self._lock:
            for k in keys:
                self._failures.pop(k, None)
                self._pending.pop(k, None)

    def clear(self) -> None:
        with self._lock:
            self._failures.clear()
            self._pending.clear()


class ExpiringDict:
    """Thread-safe bounded dict whose entries vanish after `ttl` seconds, for ephemeral state
    (passkey challenges, QR requests, handoff codes, pending TOTP setups)."""

    def __init__(self, ttl: float, max_size: int = 10_000):
        self.ttl = ttl
        self.max_size = max_size
        self._items: dict = {}
        self._lock = threading.Lock()

    def _prune(self, now: float) -> None:
        for k in [k for k, (_, t) in self._items.items() if t <= now]:
            del self._items[k]

    def set(self, key, value, ttl: float | None = None) -> None:
        now = time.monotonic()
        with self._lock:
            if len(self._items) >= self.max_size and key not in self._items:
                self._prune(now)
                while len(self._items) >= self.max_size:
                    del self._items[next(iter(self._items))]
            self._items[key] = (value, now + (self.ttl if ttl is None else ttl))

    def get(self, key):
        """Non-mutating read: never resets TTL."""
        now = time.monotonic()
        with self._lock:
            item = self._items.get(key)
            if item is None or item[1] <= now:
                self._items.pop(key, None)
                return None
            return item[0]

    def pop(self, key):
        now = time.monotonic()
        with self._lock:
            item = self._items.pop(key, None)
            if item is None or item[1] <= now:
                return None
            return item[0]

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


# 5 wrong passwords for one account, or 20 from one address, in 15 minutes.
login_failures = FailureLimiter(limit=5, window_seconds=15 * 60)
ip_failures = FailureLimiter(limit=20, window_seconds=15 * 60)
# Wrong TOTP codes (sign-in, setup, disabling) and wrong current passwords, per user.
user_failures = FailureLimiter(limit=5, window_seconds=15 * 60)


_last_totp_step: dict[int, int] = {}
_totp_lock = threading.Lock()


def verify_totp(secret: str, code: str, user_id: int) -> bool:
    """A code from the current 30 s step or the one either side of it, each usable only once per
    user, so a code seen over someone's shoulder can't be replayed while it's still valid. Atomic
    under `_totp_lock` so concurrent requests cannot both accept the same code. `secret` as stored
    (encrypted, see secrets_box) or a fresh one being set up."""
    from secrets_box import unseal

    secret = unseal(secret)
    if not secret:
        return False
    code = code.strip()
    if not (len(code) == 6 and code.isdigit()):
        return False
    totp = pyotp.TOTP(secret)
    now_step = totp.timecode(datetime.now())
    with _totp_lock:
        for step in (now_step - 1, now_step, now_step + 1):
            if hmac.compare_digest(totp.generate_otp(step), code):
                if step <= _last_totp_step.get(user_id, -1):
                    return False
                _last_totp_step[user_id] = step
                return True
    return False
