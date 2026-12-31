"""A8: who has an account is told only to TPCloud's own services (the key the supervisor gives them),
not to any program on the machine (a module's user, a shell)."""

import dependencies
import pytest
from fastapi import HTTPException
from starlette.requests import Request


def _request(headers: dict[str, str]) -> Request:
    raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
    return Request({"type": "http", "method": "GET", "path": "/internal/accounts/x", "headers": raw,
                    "client": ("127.0.0.1", 50000), "query_string": b""})


def test_only_a_service_with_the_key_is_told(monkeypatch):
    monkeypatch.setattr(dependencies, "INTERNAL_KEY", "k" * 64)
    for headers in ({}, {"X-TPCloud-Internal-Key": "wrong"}, {"X-TPCloud-Internal-Key": "k" * 64, "X-Real-IP": "1.2.3.4"}):
        with pytest.raises(HTTPException):
            dependencies.require_internal_service(_request(headers))
    dependencies.require_internal_service(_request({"X-TPCloud-Internal-Key": "k" * 64}))


def test_no_key_given_tells_nobody(monkeypatch):
    monkeypatch.setattr(dependencies, "INTERNAL_KEY", "")
    with pytest.raises(HTTPException):
        dependencies.require_internal_service(_request({"X-TPCloud-Internal-Key": ""}))
