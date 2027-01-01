"""Automated security invariant & route-policy suite for `services/auth`.

Purpose: whenever a new feature or endpoint is added to `services/auth`, CI enforces that:
  1. Every route in `main.app` is explicitly classified in `ROUTE_POLICY` below (no unreviewed routes).
  2. Every route's FastAPI dependencies match its declared auth tier (cannot drift silently).
  3. Every state-changing route rejects cross-site & same-site-subdomain `Origin` / `Sec-Fetch-Site`.
  4. Every non-media route refuses `home_` bearer tokens.
  5. Every security property from the 2026-12 pass-1 and pass-2 audits stays enforced.

When adding a route to `services/auth`, update `ROUTE_POLICY` below AND review the checklist in
`projects/tpcloud/auth-security` in the brain.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import time
import uuid

import pyotp
import pytest
from fastapi.routing import APIRoute
from sqlmodel import Session as DBSession, select

import config
import dependencies
import main
import security
from conftest import PASSWORD, client, make_user, next_code, sign_in
from database import engine
from models import PasskeyCredential, Session as SessionModel, User
from routes import qr as qr_route
from security import FailureLimiter, ExpiringDict, SESSION_COOKIE, hash_token, issue_home_token


def _email() -> str:
    return f"inv-{uuid.uuid4().hex[:8]}@example.com"


def _age_reauth(c, minutes: int = 10) -> None:
    token = c.cookies.get(SESSION_COOKIE)
    with DBSession(engine) as db:
        s = db.exec(select(SessionModel).where(SessionModel.session_id == hash_token(token))).first()
        s.reauth_at = datetime.now(timezone.utc) - timedelta(minutes=minutes)
        db.add(s)
        db.commit()


def _add_dummy_passkey(user_id: int, rp_id: str | None = None) -> PasskeyCredential:
    with DBSession(engine) as db:
        cred = PasskeyCredential(
            user_id=user_id,
            credential_id=f"cred-{uuid.uuid4().hex}",
            public_key="AAAA",
            device_name="Test Key",
            rp_id=rp_id,
        )
        db.add(cred)
        db.commit()
        db.refresh(cred)
        return cred


# ── Route Security Policy Matrix ─────────────────────────────────────────────
# Every (METHOD, PATH) registered on `main.app` MUST appear here with its tier:
#   public       - intentionally unauthenticated (login, public metadata, QR start/poll, handoff)
#   half         - requires `require_half_session` (unverified password session for TOTP/enroll)
#   login        - requires `require_login` or `current_session`
#   fresh        - requires `current_fresh_session` (signed in <= 15 min ago, or step-up <= 5 min)
#   recent       - requires `require_recent_auth` or `current_recent_session` (step-up <= 5 min)
#   admin        - requires `require_admin`
#   recent_admin - requires `require_recent_admin` (admin + step-up <= 5 min)
#   home_read    - gateway/service session checks that may accept `home_` tokens (read-only)
#   internal     - requires `require_internal_loopback` (loopback, never proxied)
ROUTE_POLICY: dict[tuple[str, str], str] = {
    # Health & internal
    ("GET", "/health"): "public",
    ("GET", "/internal/accounts/{email}"): "internal_service",
    ("GET", "/auth/modules/users"): "internal",
    # Public network metadata & local CA
    ("GET", "/auth/network"): "public",
    ("GET", "/auth/network/ca.crt"): "public",
    ("GET", "/auth/network/ca.mobileconfig"): "public",
    ("GET", "/auth/webauthn"): "public",
    # Login flow & redirects
    ("GET", "/auth/signin"): "public",
    ("POST", "/auth/login/continue"): "public",
    ("POST", "/auth/login/remember"): "fresh",
    # Handoff & home route
    ("POST", "/auth/handoff/begin"): "public",
    ("GET", "/auth/handoff/start"): "public",
    ("GET", "/auth/handoff/finish"): "public",
    ("GET", "/auth/handoff/pull"): "public",
    ("POST", "/auth/handoff/local-route"): "public",
    # Passkey sign-in & session validation
    ("POST", "/auth/passkey/login/begin"): "public",
    ("POST", "/auth/passkey/login/complete"): "public",
    ("POST", "/auth/passkey/logout"): "public",
    ("GET", "/auth/passkey/check"): "public",
    ("GET", "/auth/passkey/me"): "home_read",
    ("GET", "/auth/passkey/validate"): "home_read",
    # Password + TOTP sign-in & first-time enrollment
    ("POST", "/auth/password/login"): "public",
    ("POST", "/auth/password/totp/enroll/begin"): "half",
    ("POST", "/auth/password/totp/enroll/complete"): "half",
    ("POST", "/auth/password/totp/verify"): "half",
    # QR sign-in
    ("POST", "/auth/qr/start"): "public",
    ("GET", "/auth/qr/poll"): "public",
    ("GET", "/auth/qr/{request_id}"): "login",
    ("POST", "/auth/qr/{request_id}/approve"): "recent",
    ("POST", "/auth/qr/{request_id}/deny"): "login",
    # Step-up re-authentication
    ("GET", "/auth/reauth/methods"): "login",
    ("POST", "/auth/reauth/passkey/begin"): "login",
    ("POST", "/auth/reauth/passkey/complete"): "login",
    ("POST", "/auth/reauth/totp"): "login",
    ("POST", "/auth/reauth/password"): "login",
    # Account self-service
    ("GET", "/auth/account/profile"): "login",
    ("GET", "/auth/account/activity"): "login",
    ("POST", "/auth/account/failures/reviewed"): "login",
    ("PATCH", "/auth/account/profile"): "login",
    ("PATCH", "/auth/account/password"): "recent",
    ("DELETE", "/auth/account/passkey/{credential_id}"): "recent",
    ("POST", "/auth/account/passkey/add/begin"): "recent",
    ("POST", "/auth/account/passkey/add/complete"): "recent",
    ("PATCH", "/auth/account/session/{session_row_id}"): "login",
    ("DELETE", "/auth/account/session/{session_row_id}"): "recent",
    ("DELETE", "/auth/account/sessions/others"): "recent",
    # TOTP management
    ("GET", "/auth/account/totp/status"): "login",
    ("POST", "/auth/account/totp/setup/begin"): "recent",
    ("POST", "/auth/account/totp/setup/complete"): "recent",
    ("DELETE", "/auth/account/totp"): "recent",
    # Admin
    ("GET", "/auth/admin/users"): "admin",
    ("POST", "/auth/admin/users"): "recent_admin",
    ("PATCH", "/auth/admin/users/{user_id}"): "recent_admin",
    ("DELETE", "/auth/admin/users/{user_id}"): "recent_admin",
    ("GET", "/auth/admin/sessions"): "admin",
    ("DELETE", "/auth/admin/sessions/{session_row_id}"): "recent_admin",
    ("GET", "/auth/admin/host"): "admin",
    ("POST", "/auth/admin/host/check"): "admin",
    ("POST", "/auth/admin/host/update"): "recent_admin",
    ("GET", "/auth/admin/host/overview"): "admin",
    ("GET", "/auth/admin/host/settings"): "admin",
    ("POST", "/auth/admin/host/settings/check"): "admin",
    ("POST", "/auth/admin/host/settings/apply"): "recent_admin",
    ("GET", "/auth/admin/host/settings/progress"): "admin",
    ("POST", "/auth/admin/host/backup"): "recent_admin",
    ("POST", "/auth/admin/host/renew-ca"): "recent_admin",
}

TIER_DEPENDENCIES = {
    "half": {dependencies.require_half_session},
    "login": {dependencies.require_login, dependencies.current_session},
    "fresh": {dependencies.current_fresh_session},
    "recent": {dependencies.require_recent_auth, dependencies.current_recent_session},
    "admin": {dependencies.require_admin},
    "recent_admin": {dependencies.require_recent_admin},
    "internal": {dependencies.require_internal_loopback},
    "internal_service": {dependencies.require_internal_service},
}


def _collect_dep_callables(dependant) -> set:
    found = set()
    for sub in dependant.dependencies:
        if sub.call is not None:
            found.add(sub.call)
        found |= _collect_dep_callables(sub)
    return found


def _walk_routes(route_list) -> list[APIRoute]:
    found: list[APIRoute] = []
    for route in route_list:
        if isinstance(route, APIRoute):
            found.append(route)
        elif hasattr(route, "original_router"):
            found.extend(_walk_routes(route.original_router.routes))
        elif hasattr(route, "routes"):
            found.extend(_walk_routes(route.routes))
    return found


def _app_routes() -> dict[tuple[str, str], APIRoute]:
    routes: dict[tuple[str, str], APIRoute] = {}
    for route in _walk_routes(main.app.routes):
        for method in route.methods:
            if method in ("HEAD", "OPTIONS"):
                continue
            routes[(method, route.path)] = route
    return routes


def test_every_route_is_classified_in_security_policy():
    """Fails CI if any route is added or removed without updating ROUTE_POLICY."""
    actual = set(_app_routes().keys())
    declared = set(ROUTE_POLICY.keys())
    missing = actual - declared
    stale = declared - actual
    assert not missing, f"New auth route(s) missing from ROUTE_POLICY: {sorted(missing)}"
    assert not stale, f"Stale route(s) in ROUTE_POLICY: {sorted(stale)}"


def test_every_route_wires_its_declared_auth_dependency():
    """Ensures ROUTE_POLICY cannot drift from the actual FastAPI Depends() wiring."""
    routes = _app_routes()
    for key, tier in ROUTE_POLICY.items():
        expected = TIER_DEPENDENCIES.get(tier)
        if not expected:
            continue
        deps = _collect_dep_callables(routes[key].dependant)
        assert deps & expected, f"Route {key} declared tier {tier!r} but lacks {expected} (found {deps})"


def test_every_unsafe_route_refuses_cross_site_and_same_site_requests():
    """Every POST/PUT/PATCH/DELETE route must be blocked by the CSRF middleware for foreign
    Origins and cross-site / same-site Sec-Fetch-Site headers."""
    c = client()
    for (method, path) in ROUTE_POLICY:
        if method not in security.UNSAFE_METHODS:
            continue
        concrete = path.replace("{user_id}", "1").replace("{session_row_id}", "1").replace("{credential_id}", "x").replace("{request_id}", "x")
        for headers in (
            {"Origin": "https://evil.example.com"},
            {"Origin": "https://sub.cloud.test"},
            {"Sec-Fetch-Site": "same-site"},
            {"Sec-Fetch-Site": "cross-site"},
        ):
            r = c.request(method, concrete, headers=headers)
            assert r.status_code == 403 and r.json()["detail"] == "Cross-site request refused", (
                method,
                concrete,
                headers,
                r.status_code,
                r.text,
            )


def test_every_non_home_route_refuses_home_tokens(owner):
    """Home-route tokens must NEVER authenticate any login/recent/admin/half route."""
    user, secret = owner
    c = sign_in(user.email, secret)
    home = issue_home_token(c.cookies.get(SESSION_COOKIE))
    bare = client()
    auth = {"Authorization": f"Bearer {home}"}

    for (method, path), tier in ROUTE_POLICY.items():
        if tier not in ("half", "login", "recent", "admin", "recent_admin"):
            continue
        concrete = path.replace("{user_id}", "1").replace("{session_row_id}", "1").replace("{credential_id}", "x").replace("{request_id}", "x")
        r = bare.request(method, concrete, headers=auth, json={} if method in security.UNSAFE_METHODS else None)
        assert r.status_code == 401, (method, concrete, tier, r.status_code, r.text)


# ── A-R1: QR choices are generated once (cannot intersect repeated GETs) ─────

def test_qr_choices_stay_identical_across_repeated_gets(owner):
    user, secret = owner
    phone = sign_in(user.email, secret)
    start = client().post("/auth/qr/start").json()
    first = phone.get(f"/auth/qr/{start['id']}").json()["choices"]
    for _ in range(5):
        again = phone.get(f"/auth/qr/{start['id']}").json()["choices"]
        assert again == first
    assert start["match"] in first and len(first) == 3


# ── A-R6: QR concurrent poll mints at most one session & approved QR expires ─

def test_qr_poll_mints_at_most_one_session_under_concurrency(owner):
    user, secret = owner
    phone = sign_in(user.email, secret)
    browser = client()
    start = browser.post("/auth/qr/start").json()
    qr_cookie = browser.cookies.get(config.QR_COOKIE)
    assert phone.post(f"/auth/qr/{start['id']}/approve", json={"match": start["match"]}).status_code == 200

    def do_poll():
        c = client()
        c.cookies.set(config.QR_COOKIE, qr_cookie, domain="cloud.test")
        return c.get("/auth/qr/poll").json()["status"]

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: do_poll(), range(6)))
    assert results.count("approved") == 1
    assert all(r in ("approved", "expired") for r in results)


def test_qr_approved_entry_expires_after_grace_window(owner):
    user, secret = owner
    phone = sign_in(user.email, secret)
    browser = client()
    start = browser.post("/auth/qr/start").json()
    assert phone.post(f"/auth/qr/{start['id']}/approve", json={"match": start["match"]}).status_code == 200
    item = qr_route._requests.get(start["id"])
    item.created = time.time() - qr_route.QR_LIFETIME - 60
    item.approved_at = time.time() - qr_route.QR_COLLECT_GRACE - 5
    assert browser.get("/auth/qr/poll").json()["status"] == "expired"


# ── A-R2: Password-only TOTP enrollment security ─────────────────────────────

def test_passkey_account_cannot_self_enroll_totp_via_password():
    email = _email()
    user, _ = make_user(email, totp=False)
    _add_dummy_passkey(user.id)
    c = client()
    r = c.post("/auth/password/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 403
    assert c.cookies.get(SESSION_COOKIE) is None


def test_initial_totp_enrollment_does_not_grant_recent_auth():
    email = _email()
    make_user(email, totp=False)
    c = client()
    assert c.post("/auth/password/login", json={"email": email, "password": PASSWORD}).json()["enroll"] is True
    secret = c.post("/auth/password/totp/enroll/begin").json()["secret"]
    assert c.post("/auth/password/totp/enroll/complete", json={"code": pyotp.TOTP(secret).now()}).status_code == 200
    assert c.get("/auth/passkey/me").json()["recent_auth"] is False
    r = c.post("/auth/account/passkey/add/begin")
    assert r.status_code == 403 and r.json()["detail"] == "reauth_required"


# ── A-R3: bcrypt 5.0 >72-byte passwords never 500 ────────────────────────────

def test_overlength_passwords_never_crash_and_count_as_failures(owner):
    user, secret = owner
    huge = "a" * 100
    c = client()
    r = c.post("/auth/password/login", json={"email": user.email, "password": huge})
    assert r.status_code == 401
    # Failure was recorded (not skipped by a 500 crash).
    from database import engine
    from sqlmodel import Session as DBSession
    with DBSession(engine) as db:
        assert db.get(User, user.id).password_failures == 1

    authed = sign_in(user.email, secret)
    assert authed.patch("/auth/account/password", json={"current_password": PASSWORD, "new_password": huge}).status_code == 400
    assert authed.patch("/auth/account/password", json={"current_password": huge, "new_password": "another valid passphrase"}).status_code == 401
    assert authed.post("/auth/admin/users", json={"email": _email(), "password": huge}).status_code == 400

    # Password-only user testing /reauth/password with >72B
    pw_only_email = _email()
    pw_user, _ = make_user(pw_only_email, totp=False)
    # Create a full verified session directly to exercise /reauth/password
    raw = security.new_token()
    with DBSession(engine) as db:
        db.add(SessionModel(session_id=hash_token(raw), user_id=pw_user.id, expires_at=datetime.now(timezone.utc) + timedelta(hours=1)))
        db.commit()
    p = client()
    p.cookies.set(SESSION_COOKIE, raw, domain="cloud.test")
    assert p.post("/auth/reauth/password", json={"password": huge}).status_code == 401


# ── A-R4: Passkey registration enforces require_user_verification=True ───────

def test_add_passkey_complete_requires_user_verification(owner, monkeypatch):
    user, secret = owner
    c = sign_in(user.email, secret)
    assert c.post("/auth/account/passkey/add/begin").status_code == 200

    seen = {}

    class FakeVerification:
        credential_id = b"fake-cred-id"
        credential_public_key = b"fake-pub-key"
        sign_count = 1

    def fake_verify(**kwargs):
        seen.update(kwargs)
        return FakeVerification()

    import webauthn
    monkeypatch.setattr(webauthn, "verify_registration_response", fake_verify)
    r = c.post("/auth/account/passkey/add/complete", json={"device_name": "Mac"})
    assert r.status_code == 200
    assert seen.get("require_user_verification") is True


# ── A-R5: All cookies use __Host- under HTTPS & handoff rejects control chars ─

def test_all_configured_cookies_use_host_prefix_under_https():
    assert config.COOKIE_SECURE is True
    for name in (
        config.SESSION_COOKIE,
        config.NEXT_COOKIE,
        config.QR_COOKIE,
        config.HANDOFF_COOKIE,
        config.LOCAL_SEEN_COOKIE,
    ):
        assert name.startswith("__Host-"), name


def test_handoff_sets_host_cookie_and_rejects_control_chars_in_back(owner):
    user, secret = owner
    local = client("cloud.local")
    r = local.post("/auth/handoff/begin")
    assert r.status_code == 200
    assert any(cookie.startswith("__Host-tpcloud_handoff=") for cookie in r.headers.get_list("set-cookie"))

    public = sign_in(user.email, secret)
    bad = public.get(
        "/auth/handoff/start",
        params={"to": "https://cloud.local", "nonce": "abc", "back": "https://cloud.local/\r\nX-Injected: 1"},
        follow_redirects=False,
    )
    assert bad.status_code == 400
    bad_pull = public.get(
        "/auth/handoff/pull",
        params={"back": "https://cloud.local/\t/evil"},
        follow_redirects=False,
    )
    assert bad_pull.status_code == 400


# ── A-R7: Passkey login/begin never enumerates accounts or credential IDs ────

def test_passkey_login_begin_does_not_enumerate_emails(owner):
    user, _ = owner
    _add_dummy_passkey(user.id)
    c = client()
    known = c.post("/auth/passkey/login/begin", params={"email": user.email}).json()
    unknown = c.post("/auth/passkey/login/begin", params={"email": "nobody@example.com"}).json()
    assert known.get("allowCredentials", []) == []
    assert unknown.get("allowCredentials", []) == []


# ── A-R8: POST /auth/login/remember only right after signing in ──────────────

def _age_signin(c, minutes: int) -> None:
    token = c.cookies.get(SESSION_COOKIE)
    with DBSession(engine) as db:
        s = db.exec(select(SessionModel).where(SessionModel.session_id == hash_token(token))).first()
        s.created_at = datetime.now(timezone.utc) - timedelta(minutes=minutes)
        db.add(s)
        db.commit()


def test_login_remember_only_right_after_signing_in(owner):
    user, secret = owner
    c = sign_in(user.email, secret)
    assert c.post("/auth/login/remember", json={"remember": True}).status_code == 200
    # Still fresh (a slow "keep me signed in?" answer) even once the step-up window is over.
    _age_reauth(c)
    assert c.post("/auth/login/remember", json={"remember": True}).status_code == 200
    # Hours later, a stolen session can't stretch itself to a month.
    _age_signin(c, 60)
    r = c.post("/auth/login/remember", json={"remember": True})
    assert r.status_code == 403 and r.json()["detail"] == "reauth_required"


def test_login_remember_works_after_first_totp_enrolment():
    """A first enrolment grants no step-up, but the page's "keep me signed in?" must still work."""
    user, _ = make_user("enrol-remember@example.com")
    c = client()
    r = c.post("/auth/password/login", json={"email": user.email, "password": PASSWORD, "remember": False})
    assert r.json()["enroll"] is True
    secret = c.post("/auth/password/totp/enroll/begin").json()["secret"]
    assert c.post("/auth/password/totp/enroll/complete", json={"code": pyotp.TOTP(secret).now()}).status_code == 200
    assert c.get("/auth/passkey/me").json()["recent_auth"] is False
    assert c.post("/auth/login/remember", json={"remember": True}).json() == {"remember": True}


# ── A-R9: Home-route tokens always report recent_auth=False on /me ───────────

def test_home_token_always_reports_recent_auth_false(owner):
    user, secret = owner
    c = sign_in(user.email, secret)
    # Underlying session IS recently authenticated
    assert c.get("/auth/passkey/me").json()["recent_auth"] is True
    home = issue_home_token(c.cookies.get(SESSION_COOKIE))
    bare = client()
    me = bare.get("/auth/passkey/me", headers={"Authorization": f"Bearer {home}"}).json()
    assert me["home"] is True
    assert me["recent_auth"] is False


# ── A-R10: Thread-safe TOTP anti-replay & bounded FailureLimiter/ExpiringDict ─

def test_concurrent_totp_verify_accepts_code_only_once():
    secret = pyotp.random_base32()
    code = pyotp.TOTP(secret).now()
    uid = 888_001
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: security.verify_totp(secret, code, uid), range(8)))
    assert results.count(True) == 1


def test_failure_limiter_enforces_max_keys_eviction():
    limiter = FailureLimiter(limit=5, window_seconds=900, max_keys=10)
    for i in range(50):
        limiter.fail(f"email:user{i}@example.com")
    assert len(limiter._failures) <= 10


def test_expiring_dict_get_does_not_extend_ttl():
    d = ExpiringDict(ttl=0.15, max_size=10)
    d.set("k", "v")
    time.sleep(0.08)
    assert d.get("k") == "v"
    time.sleep(0.10)
    assert d.get("k") is None


# ── A-R11: TOTP disable rules & /reauth/methods rp_id filtering ──────────────

def test_totp_cannot_be_disabled_without_passkey_on_password_account(owner):
    user, secret = owner
    c = sign_in(user.email, secret)
    r = c.delete("/auth/account/totp")
    assert r.status_code == 400
    # Once a passkey is present, disabling TOTP works via recent_auth without needing another code.
    _add_dummy_passkey(user.id)
    assert c.delete("/auth/account/totp").status_code == 200
    with DBSession(engine) as db:
        assert db.get(User, user.id).totp_secret is None


def test_reauth_methods_filters_passkeys_by_rp_id(owner):
    user, secret = owner
    _add_dummy_passkey(user.id, rp_id="other.rp.example")
    c = sign_in(user.email, secret)
    methods = c.get("/auth/reauth/methods").json()
    assert methods["passkey"] is False
    assert methods["totp"] is True
    assert methods["password"] is False


# ── A-R12: Session model fail-closed, deleted-user rejection, password rotation ─

def test_session_model_has_no_plaintext_default_factory():
    field = SessionModel.model_fields["session_id"]
    assert field.default_factory is None


def test_deleted_user_session_fails_validate_and_check():
    email = _email()
    user, secret = make_user(email, totp=True)
    c = sign_in(email, secret)
    assert c.get("/auth/passkey/check").status_code == 200
    assert c.get("/auth/passkey/validate", follow_redirects=False).status_code == 200
    # Delete the user row directly (simulating out-of-band deletion)
    with DBSession(engine) as db:
        u = db.get(User, user.id)
        for s in db.exec(select(SessionModel).where(SessionModel.user_id == user.id)).all():
            # Leave session row intact to prove validate/check verify User existence!
            pass
        db.exec(select(User).where(User.id == user.id))
        # Temporarily disable FK in this connection to simulate an orphan session row
        from sqlalchemy import text
        db.exec(text("PRAGMA foreign_keys=OFF"))
        db.delete(u)
        db.commit()
    assert c.get("/auth/passkey/check").status_code == 401
    assert c.get("/auth/passkey/validate", follow_redirects=False).status_code == 302


def test_change_password_rotates_token_and_preserves_spaces(owner):
    user, secret = owner
    c = sign_in(user.email, secret)
    before = c.cookies.get(SESSION_COOKIE)
    spaced = "  spaces around passphrase  "
    r = c.patch("/auth/account/password", json={"current_password": PASSWORD, "new_password": spaced})
    assert r.status_code == 200
    after = c.cookies.get(SESSION_COOKIE)
    assert after != before
    # Login works with exact spaced password, not stripped version.
    fresh = client()
    assert fresh.post("/auth/password/login", json={"email": user.email, "password": spaced.strip()}).status_code == 401
    assert fresh.post("/auth/password/login", json={"email": user.email, "password": spaced}).status_code == 200


def test_the_profile_gives_a_passkeys_public_key_and_survives_a_broken_one(owner):
    import base64
    import cbor2
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import load_der_public_key

    user, secret = owner
    numbers = ec.generate_private_key(ec.SECP256R1()).public_key().public_numbers()
    cose = cbor2.dumps({1: 2, 3: -7, -1: 1, -2: numbers.x.to_bytes(32, "big"), -3: numbers.y.to_bytes(32, "big")})
    good, broken = _add_dummy_passkey(user.id), _add_dummy_passkey(user.id)
    with DBSession(engine) as db:
        db.get(PasskeyCredential, good.id).public_key = base64.urlsafe_b64encode(cose).rstrip(b"=").decode()
        db.commit()
    c = sign_in(user.email, secret)
    keys = {p["credential_id"]: p["public_key"] for p in c.get("/auth/account/profile").json()["passkeys"]}
    der = base64.urlsafe_b64decode(keys[good.credential_id] + "==")
    assert load_der_public_key(der).public_numbers() == numbers
    assert keys[broken.credential_id] is None
