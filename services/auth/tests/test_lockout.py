"""A21: three wrong passwords or three wrong codes lock an account's password and codes for a day.
Sent all at once they still get three checks between them, a restart doesn't open it, and
`tpcloud users unlock` on the server does."""

import os
import subprocess
import sys
import threading
import uuid
from pathlib import Path

from sqlmodel import Session as DBSession

import lockout
from conftest import PASSWORD, client, make_user, next_code, sign_in
from database import engine
from models import User


def _email() -> str:
    return f"u-{uuid.uuid4().hex[:8]}@example.com"


def _login(email, password, ip="203.0.113.1"):
    return client().post("/auth/password/login", json={"email": email, "password": password},
                         headers={"X-Real-IP": ip})


def _all_at_once(n, fn):
    answers = []
    threads = [threading.Thread(target=lambda i=i: answers.append(fn(i))) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return answers


def test_three_wrong_passwords_lock_even_the_right_one_for_a_day():
    user, _ = make_user(_email(), totp=True)
    assert [_login(user.email, f"wrong-{i}").status_code for i in range(2)] == [401, 401]
    third = _login(user.email, "wrong-3")
    assert third.status_code == 429 and third.json()["locked_until"]
    assert "sudo tpcloud users unlock" in third.json()["detail"]
    right = _login(user.email, PASSWORD, ip="198.51.100.9")
    assert right.status_code == 429
    # A restart forgets what's in memory, not the lock.
    lockout.clear_memory()
    assert _login(user.email, PASSWORD, ip="198.51.100.10").status_code == 429


def test_a_right_password_starts_the_count_again():
    user, _ = make_user(_email(), totp=True)
    assert [_login(user.email, "wrong").status_code for _ in range(2)] == [401, 401]
    assert _login(user.email, PASSWORD).status_code == 200
    assert [_login(user.email, "wrong").status_code for _ in range(2)] == [401, 401]


def test_thirty_passwords_at_once_get_three_checks(monkeypatch):
    import routes.password_auth as pa
    user, _ = make_user(_email(), totp=True)
    checks = []
    real = pa.verify_password

    def counted(password, stored):
        checks.append(password)
        return real(password, stored)

    monkeypatch.setattr(pa, "verify_password", counted)
    answers = _all_at_once(30, lambda i: _login(user.email, f"guess-{i:03d}", ip=f"203.0.113.{i}").status_code)
    assert len(checks) <= 3, len(checks)
    assert answers.count(429) >= 27
    assert _login(user.email, PASSWORD, ip="198.51.100.11").status_code == 429


def test_three_wrong_codes_lock_and_thirty_at_once_get_three_checks(monkeypatch):
    import routes.password_auth as pa
    user, secret = make_user(_email(), totp=True)
    checks = []
    real = pa.verify_totp

    def counted(secret_, code, user_id):
        checks.append(code)
        return real(secret_, code, user_id)

    monkeypatch.setattr(pa, "verify_totp", counted)

    def attempt(i):
        c = client()
        assert c.post("/auth/password/login", json={"email": user.email, "password": PASSWORD},
                      headers={"X-Real-IP": f"203.0.113.{i}"}).status_code in (200, 429)
        return c.post("/auth/password/totp/verify", json={"code": f"{i:06d}"}).status_code

    answers = _all_at_once(30, attempt)
    assert len(checks) <= 3, len(checks)
    assert 200 not in answers
    # Locked: neither the right password nor the right code gets in now.
    c = client()
    assert c.post("/auth/password/login", json={"email": user.email, "password": PASSWORD}).status_code == 429


def test_an_email_with_no_account_answers_exactly_like_one_with_it():
    real, _ = make_user(_email(), totp=True)
    ghost = _email()
    seq = lambda email: [_login(email, f"wrong-{i}").status_code for i in range(4)]  # noqa: E731
    assert seq(real.email) == seq(ghost) == [401, 401, 429, 429]


def test_the_owner_sees_the_lock_and_the_server_opens_it():
    user, secret = make_user(_email(), totp=True)
    signed_in = sign_in(user.email, secret)
    for i in range(3):
        _login(user.email, f"wrong-{i}")
    assert signed_in.get("/auth/account/profile").json()["locked_until"]
    assert signed_in.get("/auth/reauth/methods").json()["locked_until"]

    app_dir = Path(__file__).resolve().parent.parent / "app"
    out = subprocess.run([sys.executable, str(app_dir / "scripts" / "manage.py"), "unlock", user.email],
                         cwd=app_dir, env=os.environ.copy(), capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert "work again" in out.stdout
    assert signed_in.get("/auth/account/profile").json()["locked_until"] is None
    assert _login(user.email, PASSWORD, ip="198.51.100.12").status_code == 200


def test_a_stolen_session_gets_three_codes_to_step_up_with():
    user, secret = make_user(_email(), totp=True)
    thief = sign_in(user.email, secret)
    from test_auth_security import _age_reauth
    _age_reauth(thief)
    answers = [thief.post("/auth/reauth/totp", json={"code": f"{i:06d}"}).status_code for i in range(4)]
    assert answers == [401, 401, 429, 429]
    assert thief.post("/auth/reauth/totp", json={"code": next_code(secret, 1)}).status_code == 429
    with DBSession(engine) as db:
        assert db.get(User, user.id).locked_until is not None
