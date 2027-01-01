"""auth's tests: the app against a throwaway SQLite database, as https://cloud.test (plus a local
address, cloud.local, for the handoff between them)."""

import os
import sys
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp(prefix="tpcloud-auth-tests-")
os.environ["TPCLOUD_URL"] = "https://cloud.test"
os.environ["TPCLOUD_ADDRESSES"] = "https://cloud.local"
os.environ["TPCLOUD_MODULE_ORIGINS"] = "https://cloud.local:8444"
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/tpauth.db"
os.environ["TPCLOUD_TOTP_KEY_FILE"] = f"{_tmp}/keys/totp.key"
os.environ.pop("TPCLOUD_GEOIP", None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))

import bcrypt  # noqa: E402
import pyotp  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlmodel import Session as DBSession  # noqa: E402

import main  # noqa: E402
import security  # noqa: E402
from database import engine, init_db  # noqa: E402
from models import User  # noqa: E402
from secrets_box import seal  # noqa: E402

PASSWORD = "correct horse battery staple"
init_db()


@pytest.fixture(autouse=True)
def _fresh_limits():
    """Every test starts with no failed attempts counted and no used TOTP steps."""
    for limiter in (security.login_failures, security.ip_failures, security.user_failures):
        limiter._failures.clear()
    security._last_totp_step.clear()
    import lockout
    lockout.clear_memory()
    yield


def make_user(email: str, *, totp: bool = False, admin: bool = False) -> tuple[User, str | None]:
    secret = pyotp.random_base32() if totp else None
    with DBSession(engine) as db:
        user = User(
            email=email,
            display_name=email.split("@")[0],
            password_hash=bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt(4)).decode(),
            totp_secret=seal(secret) if secret else None,
            is_admin=admin,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        return user, secret


def client(host: str = "cloud.test") -> TestClient:
    return TestClient(main.app, base_url=f"https://{host}")


def next_code(secret: str, offset: int = 0) -> str:
    """A valid code for the next 30-second step not used yet by this test (verify_totp takes the
    step either side of now, each once)."""
    totp = pyotp.TOTP(secret)
    import time
    return totp.at(time.time() + offset * 30)


def sign_in(email: str, secret: str, c: TestClient | None = None) -> TestClient:
    """A browser signed in with password and code (a fresh proof of who it is)."""
    c = c or client()
    # Each code works once per account: a second browser in the same test may reuse the step.
    security._last_totp_step.clear()
    r = c.post("/auth/password/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    r = c.post("/auth/password/totp/verify", json={"code": next_code(secret)})
    assert r.status_code == 200, r.text
    return c


@pytest.fixture
def owner():
    import uuid
    user, secret = make_user(f"owner-{uuid.uuid4().hex[:8]}@example.com", totp=True, admin=True)
    return user, secret
