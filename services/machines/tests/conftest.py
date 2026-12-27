"""machines-api's tests, on a throwaway database. Who's signed in comes from X-Test-* headers (auth
itself is tested in services/auth/tests)."""

import os
import sys
import tempfile
from pathlib import Path

os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="tpcloud-machines-tests-")
os.environ["TPCLOUD_STATE_DIR"] = os.environ["DATA_DIR"]
os.environ["TPCLOUD_URL"] = "https://cloud.test"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi import HTTPException, Request  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import auth, main, state  # noqa: E402


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    async def user(request: Request) -> dict:
        who = request.headers.get("X-Test-User")
        if not who:
            raise HTTPException(401, "Not authenticated")
        return {
            "email": who,
            "is_admin": who == "admin@x.y",
            "recent_auth": "X-Test-Stale" not in request.headers,
            "home": "X-Test-Home" in request.headers,
        }

    monkeypatch.setattr(auth, "get_current_user", user)
    monkeypatch.setattr(main, "_live_until", 0.0)
    state._knocks.clear()
    for m in main.machines.list():
        main.machines.remove(m)
    yield


@pytest.fixture
def client():
    return TestClient(main.app, base_url="https://cloud.test")


ADMIN = {"X-Test-User": "admin@x.y"}
