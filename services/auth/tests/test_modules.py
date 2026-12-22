"""External modules: who's asking (the gateway's identity headers), their cards, and the list of
accounts a module reads with its own key, only on 127.0.0.1."""

import json

from fastapi.testclient import TestClient

import main
import routes.modules as modules
from conftest import make_user, sign_in


def _files(tmp_path, monkeypatch, cards, keys):
    cards_file, keys_file = tmp_path / "modules.json", tmp_path / "keys.json"
    cards_file.write_text(json.dumps(cards))
    keys_file.write_text(json.dumps(keys))
    monkeypatch.setattr(modules, "CARDS_FILE", str(cards_file))
    monkeypatch.setattr(modules, "KEYS_FILE", str(keys_file))


def test_validate_says_who_it_is(owner):
    user, secret = owner
    c = sign_in(user.email, secret)
    r = c.get("/auth/passkey/validate", headers={"X-Forwarded-Method": "GET"})
    assert r.status_code == 200
    assert r.headers["X-TPCloud-User"] == user.email
    assert r.headers["X-TPCloud-User-Id"] == str(user.id)
    assert r.headers["X-TPCloud-Admin"] == "1"


def test_validate_says_nothing_without_a_session():
    r = TestClient(main.app, base_url="https://cloud.test").get("/auth/passkey/validate", follow_redirects=False)
    assert r.status_code != 200
    assert "X-TPCloud-User-Id" not in r.headers


def test_validate_marks_people_who_arent_admins():
    import uuid
    user, secret = make_user(f"ana-{uuid.uuid4().hex[:6]}@example.com", totp=True)
    r = sign_in(user.email, secret).get("/auth/passkey/validate")
    assert r.headers["X-TPCloud-Admin"] == "0"


def test_cards_go_to_me_and_the_network_card(owner, tmp_path, monkeypatch):
    cards = [
        {"name": "media", "title": "Media", "icon": "film", "tint": "red", "path": "/media/", "admin": False, "secret": "never"},
        {"name": "tools", "title": "Tools", "icon": "wrench", "tint": "gray", "path": "/tools/", "admin": True},
    ]
    _files(tmp_path, monkeypatch, cards, {})
    user, secret = owner
    me = sign_in(user.email, secret).get("/auth/passkey/me").json()
    assert [m["name"] for m in me["external_modules"]] == ["media", "tools"]
    assert "secret" not in me["external_modules"][0]
    # Before signing in: only what isn't for admins, and only how to show it.
    card = TestClient(main.app, base_url="https://cloud.test").get("/auth/network").json()
    assert card["external_modules"] == [{"name": "media", "title": "Media", "icon": "film", "tint": "red", "path": "/media/"}]


def test_admin_only_cards_are_hidden_from_others(tmp_path, monkeypatch):
    import uuid
    _files(tmp_path, monkeypatch, [{"name": "tools", "title": "Tools", "path": "/tools/", "admin": True}], {})
    user, secret = make_user(f"bea-{uuid.uuid4().hex[:6]}@example.com", totp=True)
    assert sign_in(user.email, secret).get("/auth/passkey/me").json()["external_modules"] == []


def test_broken_files_mean_no_modules(tmp_path, monkeypatch):
    monkeypatch.setattr(modules, "CARDS_FILE", str(tmp_path / "missing.json"))
    assert modules.external_modules() == []
    (tmp_path / "bad.json").write_text("{not json")
    monkeypatch.setattr(modules, "CARDS_FILE", str(tmp_path / "bad.json"))
    assert modules.external_modules() == []


def _local() -> TestClient:
    return TestClient(main.app, base_url="http://127.0.0.1:8401", client=("127.0.0.1", 50000))


def test_a_module_lists_accounts_with_its_key(owner, tmp_path, monkeypatch):
    _files(tmp_path, monkeypatch, [], {"media": "k" * 64, "other": "o" * 64})
    r = _local().get("/auth/modules/users", headers={"X-TPCloud-Module-Key": "k" * 64})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["module"] == "media"
    me = next(u for u in body["users"] if u["email"] == owner[0].email)
    assert me["is_admin"] is True and me["id"] == owner[0].id
    assert "password_hash" not in me and "totp_secret" not in me


def test_no_list_without_the_right_key_or_from_outside(tmp_path, monkeypatch):
    _files(tmp_path, monkeypatch, [], {"media": "k" * 64})
    assert _local().get("/auth/modules/users").status_code == 404
    assert _local().get("/auth/modules/users", headers={"X-TPCloud-Module-Key": "x" * 64}).status_code == 404
    # Through the gateway (it adds X-Real-IP) or from another machine: as if it didn't exist.
    proxied = {"X-TPCloud-Module-Key": "k" * 64, "X-Real-IP": "203.0.113.9"}
    assert _local().get("/auth/modules/users", headers=proxied).status_code == 404
    outside = TestClient(main.app, base_url="https://cloud.test", client=("203.0.113.9", 50000))
    assert outside.get("/auth/modules/users", headers={"X-TPCloud-Module-Key": "k" * 64}).status_code == 404
