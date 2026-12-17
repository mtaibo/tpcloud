"""store-api's tests: the app on a throwaway files disk and database. Who's signed in comes from an
X-Test-User header (auth itself is tested in services/auth/tests)."""

import os
import sys
import tempfile
from pathlib import Path

_tmp = Path(tempfile.mkdtemp(prefix="tpcloud-store-tests-")).resolve()
os.environ["EXTERNAL_DISK_PATH"] = str(_tmp / "files")
os.environ["DATA_DIR"] = str(_tmp / "data")
os.environ["TPCLOUD_URL"] = "https://cloud.test"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi import HTTPException, Request  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import app.auth  # noqa: E402
from app.database import init_db  # noqa: E402
from app.main import app as store_app  # noqa: E402

FILES = _tmp / "files"
for area in ("users", "shared", "photos"):
    (FILES / area).mkdir(parents=True, exist_ok=True)
init_db()
_REAL_GET_CURRENT_USER = app.auth.get_current_user


async def _test_user(request: Request, *, fresh: bool = False) -> dict:
    email = request.headers.get("X-Test-User")
    if not email:
        raise HTTPException(401, "Not authenticated")
    return {
        "email": email,
        "is_admin": False,
        "recent_auth": not bool(request.headers.get("X-Test-Stale")),
    }


@pytest.fixture(autouse=True)
def _signed_in(monkeypatch):
    real = _REAL_GET_CURRENT_USER
    for name, module in list(sys.modules.items()):
        if name.startswith("app.") and getattr(module, "get_current_user", None) is real:
            monkeypatch.setattr(module, "get_current_user", _test_user)
    yield


@pytest.fixture
def client():
    return TestClient(store_app, base_url="https://cloud.test")


def as_user(email: str) -> dict:
    return {"X-Test-User": email}
