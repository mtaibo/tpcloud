"""Store under a burst: a client walking the whole tree asks for dozens of folders at once."""

import asyncio
import time

import httpx
from app.main import app as store_app

from conftest import FILES, as_user

ME = "burst@test.com"


def test_many_folders_listed_at_once():
    home = FILES / "users" / ME
    for i in range(60):
        (home / f"folder{i}" / "sub").mkdir(parents=True, exist_ok=True)

    async def burst():
        transport = httpx.ASGITransport(app=store_app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="https://cloud.test", headers=as_user(ME)) as c:
            return await asyncio.gather(
                *(c.get("/api/files/list", params={"path": f"users/{ME}/folder{i}"}) for i in range(60))
            )

    start = time.monotonic()
    answers = asyncio.run(burst())
    # Waiting for a database connection blocks the event loop, so nobody could give theirs back.
    assert [r.status_code for r in answers] == [200] * 60
    assert time.monotonic() - start < 10
