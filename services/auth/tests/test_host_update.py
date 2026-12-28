"""The host's version and its modules' (what `tpcloud update` offers), and what an update asks for."""

import json

import pytest

import routes.admin as admin
from conftest import sign_in


@pytest.fixture
def host(owner, tmp_path, monkeypatch):
    (tmp_path / "run").mkdir()
    (tmp_path / "requests").mkdir()
    monkeypatch.setattr(admin, "_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(admin, "VERSION", "0.12.0")
    monkeypatch.setattr(admin, "BUILD", "")
    user, secret = owner

    def write(name, value):
        (tmp_path / "run" / name).write_text(json.dumps(value))

    return sign_in(user.email, secret), write, tmp_path / "requests"


def _module(**over):
    return {"name": "media", "title": "TPMedia", "version": "0.3.1", "build": "", "latest": "0.3.2", **over}


def test_lists_modules_still_behind(host):
    client, write, _ = host
    write("modules.json", [{"name": "media", "version": "0.3.1"}, {"name": "tools", "version": "2.0.0"}])
    write("latest.json", {"version": "0.12.0", "checked": 1, "modules": [
        _module(),
        _module(name="tools", version="1.0.0"),  # updated since the host looked
        _module(name="gone"),  # removed since
    ]})
    h = client.get("/auth/admin/host").json()
    assert h["modules"] == [_module()]
    assert h["has_modules"] is True and h["available"] is False


def test_lists_modules_installed_from_a_folder(host):
    client, write, _ = host
    cram = {"name": "cram", "title": "Cram", "version": "0.6.0", "repo": "ana/cram", "folder": "/home/ana/cram"}
    write("modules.json", [{"name": "cram", "version": "0.6.0"}])
    write("latest.json", {"version": "0.12.0", "checked": 1, "folder_modules": [cram, {**cram, "name": "gone"}]})
    assert client.get("/auth/admin/host").json()["folder_modules"] == [cram]


def test_a_look_from_before_modules(host):
    client, write, _ = host
    write("latest.json", {"version": "0.12.1", "checked": 1})
    h = client.get("/auth/admin/host").json()
    assert h["modules"] == [] and h["folder_modules"] == [] and h["has_modules"] is False and h["available"] is True


@pytest.mark.parametrize("latest,available", [("0.11.5", False), ("0.12.0", True), ("0.12.1", True)])
def test_a_local_build_gives_way_to_its_release(host, monkeypatch, latest, available):
    client, write, _ = host
    monkeypatch.setattr(admin, "BUILD", "1a2b3c4d5e6f")
    write("latest.json", {"version": latest, "checked": 1})
    # Installing the release with its number isn't done until the local build is gone.
    write("update.json", {"state": "installing", "detail": "0.12.0", "at": 1})
    h = client.get("/auth/admin/host").json()
    assert h["available"] is available and h["build"] == "1a2b3c4d5e6f"
    assert h["update"]["state"] == "installing"


@pytest.mark.parametrize("query,asked", [("", "update"), ("?modules=true", "update-all")])
def test_what_an_update_asks_for(host, query, asked):
    client, _, requests = host
    r = client.post(f"/auth/admin/host/update{query}")
    assert r.status_code == 200, r.text
    assert [p.name for p in requests.iterdir()] == [asked]


@pytest.mark.parametrize("checking,state", [({}, "done"), ({"checking": True}, "installing")])
def test_an_update_being_checked_isnt_over(host, checking, state):
    client, write, _ = host
    write("update.json", {"state": "installing", "detail": "0.12.0", "at": 4_000_000_000, **checking})
    assert client.get("/auth/admin/host").json()["update"]["state"] == state
