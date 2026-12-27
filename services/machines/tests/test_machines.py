import asyncio
import json
import time

import pytest
from conftest import ADMIN

from app import host, main, state
from app.store import Machines

REPORT = {
    "hostname": "desktop", "booted": 1000, "cpu": {"load": 12.5, "temp": 50}, "network": {"ip": "192.168.1.9", "tailscale": "100.72.0.1"},
    "mode": {"name": "remote", "user": "ana"}, "use": {"ssh": ["100.104.0.1"], "streaming": False},
}


def add(client, name="Desktop"):
    r = client.post("/api/machines", json={"name": name}, headers=ADMIN)
    assert r.status_code == 200, r.text
    body = r.json()
    return body["id"], {"Authorization": f"Bearer {body['token']}"}


def listed(client, machine_id, **params):
    return next(m for m in client.get("/api/machines", headers=ADMIN, params=params).json() if m["id"] == machine_id)


@pytest.fixture
def knock(monkeypatch):
    """Whether the machine answers when the server knocks."""
    answer = {"value": False}

    async def opened(ip, port):
        return answer["value"]

    monkeypatch.setattr(state, "_open", opened)

    def set_to(value):
        answer["value"] = value
        state._knocks.clear()

    return set_to


def test_a_report_shows_the_machine_on(client):
    mid, key = add(client)
    assert listed(client, mid)["state"] == "new"
    assert client.post("/agent/report", json=REPORT, headers=key).json() == {"next": state.EVERY}
    m = listed(client, mid)
    assert (m["state"], m["since"]) == ("on", 1000)
    assert m["report"]["mode"]["name"] == "remote" and m["report"]["use"]["ssh"] == ["100.104.0.1"]


def test_reports_come_faster_while_someone_looks(client):
    mid, key = add(client)
    listed(client, mid, live=True)
    assert client.post("/agent/report", json=REPORT, headers=key).json() == {"next": state.LIVE_EVERY}


@pytest.mark.parametrize("reason,shown", [("off", "off"), ("sleep", "asleep"), ("restart", "restarting")])
def test_goodbyes(client, knock, reason, shown):
    mid, key = add(client)
    client.post("/agent/report", json=REPORT, headers=key)
    assert client.post("/agent/bye", json={"reason": reason}, headers=key).status_code == 200
    assert listed(client, mid)["state"] == shown
    # One already on its way doesn't bring it back; a later one does.
    client.post("/agent/report", json=REPORT, headers=key)
    assert listed(client, mid)["state"] == shown
    main.machines.get(mid).bye_at -= 10
    client.post("/agent/report", json=REPORT, headers=key)
    assert listed(client, mid)["state"] == "on"


def test_quiet_without_a_goodbye_is_never_called_off(client, knock):
    mid, key = add(client)
    client.post("/agent/report", json=REPORT, headers=key)
    main.machines.get(mid).seen -= state.QUIET_AFTER + 1
    assert listed(client, mid)["state"] == "lost"
    knock(True)
    assert listed(client, mid)["state"] == "silent"


def test_off_but_answering_again_is_on_with_no_agent(client, knock):
    mid, key = add(client)
    client.post("/agent/report", json=REPORT, headers=key)
    client.post("/agent/bye", json={"reason": "off"}, headers=key)
    knock(True)
    assert listed(client, mid)["state"] == "off", "it still answers while it goes down"
    main.machines.get(mid).bye_at -= state.SETTLES + 1
    assert listed(client, mid)["state"] == "silent"


def test_only_knocks_at_home_or_in_the_tailnet():
    for good in ("192.168.1.9", "10.0.0.2", "100.72.243.69"):
        assert state._address(good) == good
    for bad in ("127.0.0.1", "8.8.8.8", "169.254.169.254", "0.0.0.0", "::1", "example.com", ""):
        assert state._address(bad) is None, bad


def test_tokens_only_send_their_own_machine_reports(client):
    mid, key = add(client)
    assert client.get("/api/machines", headers=key).status_code == 401
    for bad in ({}, {"Authorization": "Bearer tpm_nope"}, {"Authorization": "Bearer "}, ADMIN):
        assert client.post("/agent/report", json=REPORT, headers=bad).status_code == 401
    assert client.delete(f"/api/machines/{mid}", headers=ADMIN).status_code == 200
    assert client.post("/agent/report", json=REPORT, headers=key).status_code == 401


def test_admins_only_and_recent_for_what_lasts(client):
    mid, _ = add(client)
    assert client.get("/api/machines").status_code == 401
    assert client.get("/api/machines", headers={"X-Test-User": "bob@x.y"}).status_code == 403
    assert client.get("/api/machines", headers={**ADMIN, "X-Test-Home": "1"}).status_code == 401
    stale = {**ADMIN, "X-Test-Stale": "1"}
    for r in (client.post("/api/machines", json={"name": "x"}, headers=stale), client.delete(f"/api/machines/{mid}", headers=stale)):
        assert (r.status_code, r.json()["detail"]) == (403, "reauth_required")


def test_other_sites_cant_change_anything(client):
    mid, _ = add(client)
    for extra in ({"Origin": "https://evil.test"}, {"Origin": "null"}, {"Sec-Fetch-Site": "same-site"}):
        assert client.delete(f"/api/machines/{mid}", headers={**ADMIN, **extra}).status_code == 403


def test_odd_reports_are_refused_or_trimmed(client):
    mid, key = add(client)
    post = lambda **kw: client.post("/agent/report", headers=key, **kw).status_code  # noqa: E731
    assert post(content=b"x" * (main.MAX_BODY + 1)) == 413
    assert post(content=b"[") == 422
    assert post(json={"cpu": {"load": "a lot"}}) == 422
    assert post(content=b'{"cpu":{"load":NaN}}') == 422
    assert post(json={"mode": {"name": "party"}}) == 422
    assert post(json={"hostname": "ok", "secret": "dropped"}) == 200
    assert "secret" not in listed(client, mid)["report"]


def test_names(client):
    mid, _ = add(client, "  My   desktop ")
    assert listed(client, mid)["name"] == "My desktop"
    assert client.patch(f"/api/machines/{mid}", json={"name": "PC"}, headers=ADMIN).json()["name"] == "PC"
    assert client.patch(f"/api/machines/{mid}", json={"name": "  "}, headers=ADMIN).status_code == 422
    assert client.patch("/api/machines/none", json={"name": "PC"}, headers=ADMIN).status_code == 404


def test_survives_a_restart_and_keeps_no_token(tmp_path):
    first = Machines(tmp_path)
    m, token = first.add("PC", "a@x.y")
    first.reported(m, {"hostname": "pc"})
    first.left(m, "off")
    again = Machines(tmp_path).by_token(token)
    assert (again.name, again.report, again.bye) == ("PC", {"hostname": "pc"}, "off")
    assert token.encode() not in b"".join(p.read_bytes() for p in tmp_path.iterdir())


def test_the_disk_gets_one_write_a_minute(tmp_path, monkeypatch):
    all_ = Machines(tmp_path)
    m, _ = all_.add("PC", "a@x.y")
    writes = []
    monkeypatch.setattr(all_, "_save", lambda m: (writes.append(1), setattr(m, "saved", time.time())))
    for _ in range(20):
        all_.reported(m, {})
    assert len(writes) == 1


def test_the_server_reports_through_the_control_socket(monkeypatch, tmp_path):
    async def run():
        asked = []

        async def supervisor(reader, writer):
            asked.append(json.loads(await reader.readline()))
            writer.write(json.dumps({"hostname": "pi", "kind": "server"}).encode() + b"\n")
            await writer.drain()
            writer.close()

        monkeypatch.setattr(host, "SOCKET", tmp_path / "c.sock")
        monkeypatch.setattr(host, "_last", (0, None))
        monkeypatch.setattr(host, "_lock", asyncio.Lock())
        server = await asyncio.start_unix_server(supervisor, path=str(tmp_path / "c.sock"))
        async with server:
            first, second = await host.report(), await host.report()
        assert asked == [{"op": "machine"}], "asked once, then kept a moment"
        assert first == second and first["hostname"] == "pi"

    asyncio.run(run())
