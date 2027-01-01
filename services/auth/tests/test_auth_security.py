"""The security properties of sign-in and sessions (projects/tpcloud/security-audit-2026-12 in the
brain: each test names the finding it guards)."""

import uuid
from datetime import datetime, timedelta, timezone

import pyotp
from sqlmodel import Session as DBSession, select

from conftest import PASSWORD, client, make_user, next_code, sign_in
from database import engine, init_db
from models import Session as SessionModel, User
from security import SESSION_COOKIE, hash_token, issue_home_token, safe_path


def _email() -> str:
    return f"u-{uuid.uuid4().hex[:8]}@example.com"


def _age_reauth(c, minutes: int = 10) -> None:
    """Makes this browser's proof of who it is older than the window."""
    token = c.cookies.get(SESSION_COOKIE)
    with DBSession(engine) as db:
        s = db.exec(select(SessionModel).where(SessionModel.session_id == hash_token(token))).first()
        s.reauth_at = datetime.now(timezone.utc) - timedelta(minutes=minutes)
        db.add(s)
        db.commit()


# ── H6: tokens are only stored hashed ──

def test_database_never_holds_the_token(owner):
    user, secret = owner
    c = sign_in(user.email, secret)
    token = c.cookies.get(SESSION_COOKIE)
    assert token and len(token) >= 40
    with DBSession(engine) as db:
        ids = [s.session_id for s in db.exec(select(SessionModel).where(SessionModel.user_id == user.id)).all()]
    assert token not in ids
    assert hash_token(token) in ids
    assert c.get("/auth/passkey/me").status_code == 200


def test_old_plain_tokens_are_migrated_and_keep_working(owner):
    user, _ = owner
    plain = uuid.uuid4().hex
    with DBSession(engine) as db:
        db.add(SessionModel(session_id=plain, user_id=user.id, expires_at=datetime.now(timezone.utc) + timedelta(hours=1)))
        db.commit()
    init_db()
    with DBSession(engine) as db:
        assert db.exec(select(SessionModel).where(SessionModel.session_id == plain)).first() is None
    c = client()
    c.cookies.set(SESSION_COOKIE, plain, domain="cloud.test")
    assert c.get("/auth/passkey/me").status_code == 200


# ── M1: a password alone never signs in ──

def test_password_without_totp_must_enrol_before_signing_in():
    email = _email()
    make_user(email)
    c = client()
    r = c.post("/auth/password/login", json={"email": email, "password": PASSWORD})
    assert r.json() == {"totp_required": True, "enroll": True}
    assert c.get("/auth/passkey/me").status_code == 401
    assert c.get("/auth/account/profile").status_code == 403
    secret = c.post("/auth/password/totp/enroll/begin").json()["secret"]
    assert c.post("/auth/password/totp/enroll/complete", json={"code": "000000"}).status_code == 401
    r = c.post("/auth/password/totp/enroll/complete", json={"code": pyotp.TOTP(secret).now()})
    assert r.status_code == 200, r.text
    assert c.get("/auth/passkey/me").status_code == 200
    with DBSession(engine) as db:
        from secrets_box import unseal
        assert unseal(db.exec(select(User).where(User.email == email)).first().totp_secret) == secret


def test_enrolment_is_only_for_accounts_without_totp(owner):
    user, _ = owner
    c = client()
    c.post("/auth/password/login", json={"email": user.email, "password": PASSWORD})
    assert c.post("/auth/password/totp/enroll/begin").status_code == 400


# ── M2: the token changes when the session gains something ──

def test_token_rotates_when_totp_completes(owner):
    user, secret = owner
    c = client()
    c.post("/auth/password/login", json={"email": user.email, "password": PASSWORD})
    half = c.cookies.get(SESSION_COOKIE)
    c.post("/auth/password/totp/verify", json={"code": next_code(secret)})
    full = c.cookies.get(SESSION_COOKIE)
    assert full != half
    stale = client()
    stale.cookies.set(SESSION_COOKIE, half, domain="cloud.test")
    assert stale.get("/auth/passkey/me").status_code == 401


# ── H5: sensitive changes need a recent proof of who you are ──

SENSITIVE = [
    ("post", "/auth/account/passkey/add/begin", None),
    ("patch", "/auth/account/password", {"new_password": "another long password", "current_password": PASSWORD}),
    ("post", "/auth/account/totp/setup/begin", None),
    ("delete", "/auth/account/totp", {"code": "123456"}),
    ("post", "/auth/admin/users", {"email": "x@example.com", "password": "a long enough password"}),
    ("post", "/auth/admin/host/settings/apply", {}),
    ("post", "/auth/admin/host/renew-ca", None),
]


def test_sensitive_changes_need_a_recent_reauth(owner):
    user, secret = owner
    c = sign_in(user.email, secret)
    _age_reauth(c)
    for method, path, body in SENSITIVE:
        r = c.request(method.upper(), path, json=body)
        assert r.status_code == 403 and r.json()["detail"] == "reauth_required", (path, r.status_code, r.text)


def test_reauth_with_totp_opens_the_window_and_rotates_the_token(owner):
    user, secret = owner
    c = sign_in(user.email, secret)
    _age_reauth(c)
    before = c.cookies.get(SESSION_COOKIE)
    assert c.post("/auth/reauth/totp", json={"code": "000000"}).status_code == 401
    assert c.post("/auth/reauth/totp", json={"code": next_code(secret, 1)}).status_code == 200
    assert c.cookies.get(SESSION_COOKIE) != before
    assert c.post("/auth/account/totp/setup/begin").status_code == 200


def test_methods_offer_password_only_without_passkey_or_totp(owner):
    user, secret = owner
    c = sign_in(user.email, secret)
    assert c.get("/auth/reauth/methods").json() == {"passkey": False, "totp": True, "password": False, "locked_until": None}
    assert c.post("/auth/reauth/password", json={"password": PASSWORD}).status_code == 400


def test_qr_approved_session_must_step_up(owner):
    user, secret = owner
    phone = sign_in(user.email, secret)
    browser = client()
    start = browser.post("/auth/qr/start").json()
    details = phone.get(f"/auth/qr/{start['id']}").json()
    assert start["match"] in details["choices"] and len(details["choices"]) == 3
    assert phone.post(f"/auth/qr/{start['id']}/approve", json={"match": start["match"]}).status_code == 200
    assert browser.get("/auth/qr/poll").json()["status"] == "approved"
    assert browser.get("/auth/passkey/me").status_code == 200
    r = browser.post("/auth/account/totp/setup/begin")
    assert r.status_code == 403 and r.json()["detail"] == "reauth_required"


# ── M7: QR approval needs the number on the other screen ──

def test_qr_wrong_number_denies_the_request(owner):
    user, secret = owner
    phone = sign_in(user.email, secret)
    browser = client()
    start = browser.post("/auth/qr/start").json()
    wrong = next(n for n in range(10, 100) if n != start["match"])
    assert phone.post(f"/auth/qr/{start['id']}/approve", json={"match": wrong}).status_code == 400
    assert phone.post(f"/auth/qr/{start['id']}/approve", json={"match": start["match"]}).status_code == 410
    assert browser.get("/auth/qr/poll").json()["status"] == "denied"


def test_qr_approve_needs_a_recent_reauth(owner):
    user, secret = owner
    phone = sign_in(user.email, secret)
    _age_reauth(phone)
    start = client().post("/auth/qr/start").json()
    r = phone.post(f"/auth/qr/{start['id']}/approve", json={"match": start["match"]})
    assert r.status_code == 403 and r.json()["detail"] == "reauth_required"


# ── H4: no change on behalf of another site or subdomain ──

def test_cross_site_writes_are_refused(owner):
    user, secret = owner
    c = sign_in(user.email, secret)
    start = client().post("/auth/qr/start").json()
    for headers in ({"Origin": "https://evil.example.com"}, {"Origin": "https://blog.test"}, {"Sec-Fetch-Site": "same-site"}, {"Sec-Fetch-Site": "cross-site"}):
        r = c.post(f"/auth/qr/{start['id']}/approve", json={"match": start["match"]}, headers=headers)
        assert r.status_code == 403 and r.json()["detail"] == "Cross-site request refused", headers
    assert c.post("/auth/passkey/logout", headers={"Origin": "https://evil.example.com"}).status_code == 403
    assert c.get("/auth/passkey/me").status_code == 200


def test_own_origins_and_native_clients_may_write(owner):
    user, secret = owner
    c = sign_in(user.email, secret)
    for headers in ({"Origin": "https://cloud.test"}, {"Origin": "https://cloud.local", "Sec-Fetch-Site": "same-site"}, {"Sec-Fetch-Site": "same-origin"}, {}):
        assert c.post("/auth/account/failures/reviewed", headers=headers).status_code == 200, headers



def test_a_modules_own_origin_only_uses_the_passkeys(owner):
    """TPDot's page at https://cloud.local:8444 may ask the browser for the network's passkeys, but
    is none of auth's own origins: no change to an account from there."""
    import config

    assert "https://cloud.local:8444" in client().get("/auth/webauthn").json()["origins"]
    assert "https://cloud.local:8444" not in config.ORIGINS
    user, secret = owner
    c = sign_in(user.email, secret)
    r = c.post("/auth/account/failures/reviewed", headers={"Origin": "https://cloud.local:8444"})
    assert r.status_code == 403


# ── M3: a home-route token only reads ──

def test_home_token_reads_files_only(owner):
    user, secret = owner
    c = sign_in(user.email, secret)
    home = issue_home_token(c.cookies.get(SESSION_COOKIE))
    bare = client()
    auth = {"Authorization": f"Bearer {home}"}
    assert bare.get("/auth/passkey/me", headers=auth).status_code == 200
    assert bare.get("/auth/passkey/validate", headers={**auth, "X-Forwarded-Method": "GET"}).status_code == 200
    assert bare.get("/auth/passkey/validate", headers={**auth, "X-Forwarded-Method": "DELETE"}, follow_redirects=False).status_code != 200
    assert bare.get("/auth/account/profile", headers=auth).status_code == 401
    assert bare.get("/auth/admin/users", headers=auth).status_code == 401


# ── M5: nothing sends a browser elsewhere after signing in ──

def test_safe_path_refuses_other_hosts():
    for bad in ["//evil.com", "/\t/evil.com", "/\n/evil.com", "/\r/evil.com", "/\\evil.com", "https://evil.com", "", None, "/login", "/\x7f/x"]:
        assert safe_path(bad) == "/", repr(bad)
    for good in ["/store/", "/store/?q=1", "/%2F/x", "/photos/a%09b"]:
        assert safe_path(good) == good


def test_signin_next_with_a_tab_lands_home():
    c = client()
    c.get("/auth/signin", params={"next": "/\t/evil.com"}, follow_redirects=False)
    assert c.post("/auth/login/continue").json()["next"] == "/"


# ── Handoff between the network's addresses still works with hashed tokens ──

def test_handoff_carries_the_session_to_the_other_address(owner):
    user, secret = owner
    public = sign_in(user.email, secret)
    local = client("cloud.local")
    nonce = local.post("/auth/handoff/begin").json()["nonce"]
    r = public.get("/auth/handoff/start", params={"to": "https://cloud.local", "nonce": nonce}, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].startswith("https://cloud.local/auth/handoff/finish?code=")
    code = r.headers["location"].split("code=")[1]
    r = local.get("/auth/handoff/finish", params={"code": code}, follow_redirects=False)
    assert r.status_code == 302
    assert local.cookies.get(SESSION_COOKIE) == public.cookies.get(SESSION_COOKIE)
    assert local.get("/auth/passkey/me").status_code == 200


def test_handoff_code_needs_the_browser_that_asked(owner):
    user, secret = owner
    public = sign_in(user.email, secret)
    victim = client("cloud.local")
    victim.post("/auth/handoff/begin")
    r = public.get("/auth/handoff/start", params={"to": "https://cloud.local", "nonce": "attacker-nonce"}, follow_redirects=False)
    code = r.headers["location"].split("code=")[1]
    victim.get("/auth/handoff/finish", params={"code": code}, follow_redirects=False)
    assert victim.get("/auth/passkey/me").status_code == 401


# ── Revoking still works by row, and "current" is recognised ──

def test_profile_marks_the_current_session_and_revoke_others_keeps_it(owner):
    user, secret = owner
    a = sign_in(user.email, secret)
    b = sign_in(user.email, secret)
    sessions = a.get("/auth/account/profile").json()["sessions"]
    assert sum(s["current"] for s in sessions) == 1 and sessions[0]["current"]
    assert a.delete("/auth/account/sessions/others").status_code == 200
    assert a.get("/auth/passkey/me").status_code == 200
    assert b.get("/auth/passkey/me").status_code == 401


def test_a_stolen_session_cant_sign_its_owner_out_everywhere_else(owner):
    """A17: closing other sessions is how the owner throws out a thief, so a session that hasn't
    proved who it is lately can't do it to the owner, one by one or all at once."""
    user, secret = owner
    thief = sign_in(user.email, secret)
    mine = sign_in(user.email, secret)
    _age_reauth(thief)
    mine_id = next(s["id"] for s in mine.get("/auth/account/profile").json()["sessions"] if s["current"])
    assert thief.delete(f"/auth/account/session/{mine_id}").json()["detail"] == "reauth_required"
    assert thief.delete("/auth/account/sessions/others").json()["detail"] == "reauth_required"
    assert mine.get("/auth/passkey/me").status_code == 200
    thief_id = next(s["id"] for s in thief.get("/auth/account/profile").json()["sessions"] if s["current"])
    assert mine.delete(f"/auth/account/session/{thief_id}").status_code == 200
    assert thief.get("/auth/passkey/me").status_code == 401


def test_native_sign_in_keeps_its_token_through_totp(owner):
    """The `tpcloud` command keeps the token of its password sign-in: completing the code mustn't
    change it under it (browsers' tokens do change, see test_token_rotates_when_totp_completes)."""
    user, secret = owner
    c = client()
    native = {"X-TP-Client": "cli"}
    r = c.post("/auth/password/login", json={"email": user.email, "password": PASSWORD}, headers=native)
    token = r.headers["X-TP-Session"]
    app = client()
    bearer = {**native, "Authorization": f"Bearer {token}"}
    assert app.post("/auth/password/totp/verify", json={"code": next_code(secret)}, headers=bearer).status_code == 200
    assert app.get("/auth/passkey/me", headers=bearer).status_code == 200


# ── M8: two-step verification secrets are encrypted at rest ──

def test_totp_secret_is_encrypted_and_plain_ones_are_migrated():
    import os
    import stat
    from secrets_box import unseal
    email = _email()
    with DBSession(engine) as db:
        db.add(User(email=email, display_name="p", password_hash=None, totp_secret="JBSWY3DPEHPK3PXP"))
        db.commit()
    init_db()
    with DBSession(engine) as db:
        stored = db.exec(select(User).where(User.email == email)).first().totp_secret
    assert stored.startswith("fernet:") and "JBSWY3DPEHPK3PXP" not in stored
    assert unseal(stored) == "JBSWY3DPEHPK3PXP"
    key = os.environ["TPCLOUD_TOTP_KEY_FILE"]
    assert stat.S_IMODE(os.stat(key).st_mode) == 0o600


def test_enrolled_secret_is_stored_encrypted():
    email = _email()
    make_user(email)
    c = client()
    c.post("/auth/password/login", json={"email": email, "password": PASSWORD})
    secret = c.post("/auth/password/totp/enroll/begin").json()["secret"]
    c.post("/auth/password/totp/enroll/complete", json={"code": pyotp.TOTP(secret).now()})
    with DBSession(engine) as db:
        stored = db.exec(select(User).where(User.email == email)).first().totp_secret
    assert stored.startswith("fernet:") and secret not in stored


def test_a_secret_this_key_cant_open_accepts_no_code():
    from security import verify_totp
    from cryptography.fernet import Fernet
    other = "fernet:" + Fernet(Fernet.generate_key()).encrypt(b"JBSWY3DPEHPK3PXP").decode()
    assert not verify_totp(other, pyotp.TOTP("JBSWY3DPEHPK3PXP").now(), 999999)


def test_a_burst_of_guesses_at_once_gets_no_more_tries_than_one_at_a_time(owner):
    """A19: the limit was checked before the slow password check and the failure written after it,
    so guesses sent all at once each saw the count from before the others and got through."""
    import threading
    user, _ = owner
    answers = []

    def guess(i):
        c = client()
        r = c.post("/auth/password/login", json={"email": user.email, "password": f"wrong-guess-{i:04d}"},
                   headers={"X-Real-IP": f"203.0.113.{i}"})
        answers.append(r.status_code)

    threads = [threading.Thread(target=guess, args=(i,)) for i in range(30)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert answers.count(401) <= 5, (answers.count(401), answers.count(429))
