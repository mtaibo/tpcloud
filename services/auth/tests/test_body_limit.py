"""A10: anyone can reach sign-in before any check, and a JSON body is read whole: it's capped."""

from fastapi.testclient import TestClient

import main


def test_a_big_body_is_refused_before_it_is_read():
    client = TestClient(main.app, base_url="https://cloud.test")
    big = b'{"email": "' + b"a" * 600_000 + b'"}'
    r = client.post("/auth/password/login", content=big, headers={"content-type": "application/json"})
    assert r.status_code == 413, r.status_code

    def chunks():
        for _ in range(60):
            yield b"a" * 10_000
    r = client.post("/auth/password/login", content=chunks(), headers={"content-type": "application/json"})
    assert r.status_code == 413, r.status_code
