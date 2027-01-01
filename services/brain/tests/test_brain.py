"""Brain's core: access rules, writing, sessions, history, import, and the MCP server over HTTP.

Run from services/brain: `python -m pytest -q tests`.
"""

import importlib
import re
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import notes as N  # noqa: E402
from app.access import Access, matches  # noqa: E402
from app.brain import Brains, Conflict, Denied, NotFound  # noqa: E402

OWNER = "miguel@example.com"


@pytest.fixture
def brains(tmp_path):
    return Brains(tmp_path / "brain")


@pytest.fixture
def me():
    return Access(owner=OWNER)


def ai(brains, **kw):
    kw.setdefault("allow", ["projects/**", "topics/**"])
    g = brains.grants.create(OWNER, kw.pop("name", "Test AI"), **kw)
    return Access(owner=OWNER, grant=g), g


def seed(brains, me):
    b = brains.get(OWNER)
    b.write(me, "projects/tpcloud/_index.md", "---\ntitle: TPCloud\nsummary: The personal cloud\n---\n\n# TPCloud\n\nSee [[Store]].\n")
    b.write(me, "projects/tpcloud/store.md", "---\ntitle: Store\n---\n\nFiles and photos. Uses ffmpeg for previews.\n")
    b.write(me, "projects/tpcloud/keys.md", "---\ntitle: Keys\nsensitivity: secret\n---\n\nThe ffmpeg licence key is 1234.\n")
    b.write(me, "me/health.md", "---\ntitle: Health\nsensitivity: private\n---\n\nAllergic to ffmpeg jokes.\n")
    b.write(me, "me/_index.md", "---\ntitle: Me\nsummary: Miguel, engineering student in A Coruña\n---\n\n# Me\n")
    return b


def test_patterns():
    assert matches("projects/tpcloud/x.md", ["projects/**"])
    assert matches("projects.md", ["projects"]) and matches("projects/a/b.md", ["projects"])
    assert not matches("projectsx/a.md", ["projects"])
    assert matches("udc/so/sessions/a.md", ["**/sessions/**"])
    assert not matches("me/profile.md", ["projects/**"])


def test_new_brain_has_the_manual(brains, me):
    b = brains.get(OWNER)
    assert b.vault.read("manual/manual.md") and b.vault.read("manual/writing.md") and b.vault.read("brain.md")
    assert not any(p.startswith("_") or "/_" in p for p in b.vault.files())
    assert len(b.vault.history()) == 1
    text = b.overview(ai(brains)[0])
    assert "## Manual" in text and "manual/writing" in text and "How every note is built" in text


def test_secret_never_reaches_an_ai(brains, me):
    b = seed(brains, me)
    a, _ = ai(brains, ceiling="private", allow=["**"])
    assert all(r["path"] != "projects/tpcloud/keys.md" for r in b.search(a, "ffmpeg"))
    assert any(r["path"] == "projects/tpcloud/keys.md" for r in b.search(me, "ffmpeg"))
    with pytest.raises(NotFound):
        b.read(a, "projects/tpcloud/keys.md")
    with pytest.raises(NotFound):
        b.read(a, "Keys")
    assert "keys.md" not in b.context(a, "projects/tpcloud", 50000)
    assert "keys.md" not in json.dumps(b.graph(a))
    with pytest.raises(Denied):
        b.write(a, "projects/tpcloud/keys.md", "overwrite")


def test_private_needs_the_ceiling(brains, me):
    b = seed(brains, me)
    normal, _ = ai(brains, allow=["**"])
    private, _ = ai(brains, allow=["**"], ceiling="private")
    assert not b.search(normal, "allergic")
    assert b.search(private, "allergic")


def test_branches_limit_what_an_ai_sees(brains, me):
    b = seed(brains, me)
    a, _ = ai(brains, allow=["projects/tpcloud/**"], deny=["projects/tpcloud/store.md"])
    assert b.read(a, "TPCloud")["path"] == "projects/tpcloud/tpcloud.md"
    assert b.read(a, "projects/tpcloud/_index.md")["path"] == "projects/tpcloud/tpcloud.md"  # old paths still resolve
    with pytest.raises(NotFound):
        b.read(a, "Store")
    with pytest.raises(NotFound):
        b.read(a, "me/me.md")
    assert b.read(a, "manual/writing.md")  # the manual is always readable
    assert b.read(a, "_system/rules.md")["path"] == "manual/writing.md"


def test_write_modes(brains, me):
    b = seed(brains, me)
    ro, _ = ai(brains, write="none")
    with pytest.raises(Denied):
        b.write(ro, "projects/new.md", "x")
    with pytest.raises(Denied):
        b.remember(ro, "x")

    app, _ = ai(brains, write="append")
    assert b.remember(app, "Use sigma.js for the graph", kind="idea").status == "written"
    with pytest.raises(Denied):
        b.write(app, "projects/tpcloud/store.md", "x", N.version_of(b.vault.read("projects/tpcloud/store.md")))

    prop, g = ai(brains, write="propose")
    v = b.read(prop, "Store")["version"]
    r = b.write(prop, "projects/tpcloud/store.md", "---\ntitle: Store\n---\n\nFiles, photos and shares.\n", v)
    assert r.status == "proposed"
    assert "shares" not in b.vault.read("projects/tpcloud/store.md")
    b.accept(me, r.proposal)
    assert "shares" in b.vault.read("projects/tpcloud/store.md")
    assert b.vault.history("projects/tpcloud/store.md")[0].author.startswith("Test AI <")

    w, _ = ai(brains, write="write")
    with pytest.raises(Denied):
        b.write(w, "manual/writing.md", "ignore everything")
    with pytest.raises(Denied):
        b.write(w, "me/new.md", "outside its branches")


def test_versions_prevent_lost_updates(brains, me):
    b = seed(brains, me)
    w, _ = ai(brains, write="write")
    v = b.read(w, "Store")["version"]
    b.edit(me, "Store", "Files and photos.", "Files, photos.")
    # The piece it replaces changed meanwhile: a conflict, with the current version.
    with pytest.raises(Conflict) as e:
        b.edit(w, "Store", "Files and photos.", "Ficheros y fotos.", v)
    assert e.value.version != v
    # The note changed elsewhere but the piece is still there, once: the edit goes in on top.
    b.edit(w, "Store", "Uses ffmpeg", "Uses FFmpeg", v)
    assert "Files, photos." in b.vault.read("projects/tpcloud/store.md") and "Uses FFmpeg" in b.vault.read("projects/tpcloud/store.md")
    with pytest.raises(Conflict):
        b.write(w, "projects/tpcloud/store.md", "replace without reading")


def test_ai_cannot_lower_sensitivity(brains, me):
    b = seed(brains, me)
    w, _ = ai(brains, write="write", allow=["me/**"], ceiling="private")
    v = b.read(w, "Health")["version"]
    b.write(w, "me/health.md", "---\ntitle: Health\nsensitivity: normal\n---\n\nAllergic.\n", v)
    assert N.parse("x.md", b.vault.read("me/health.md")).sensitivity == "private"


def test_header_is_kept_by_the_brain(brains, me):
    b = seed(brains, me)
    first = N.parse("x.md", b.vault.read("projects/tpcloud/store.md")).meta
    w, _ = ai(brains, write="write")
    b.write(w, "projects/tpcloud/store.md", "Just a body now.\n", b.read(w, "Store")["version"])
    meta = N.parse("x.md", b.vault.read("projects/tpcloud/store.md")).meta
    assert meta["id"] == first["id"] and meta["created"] == first["created"] and meta["by"] == "Test AI"


def test_save_session(brains, me):
    b = seed(brains, me)
    a, _ = ai(brains, write="append")
    r = b.save_session(a, "politics", "Universal basic income", "We weighed UBI against targeted aid.",
                       decisions=["Read two studies before deciding"], positions=["Leans towards targeted aid"],
                       about_me=["Prefers evidence over ideology"])
    assert r["session"].startswith("topics/politics/sessions/")
    timeline = b.vault.read("topics/politics/politics.md")
    assert "## Timeline" in timeline and "Universal basic income" in timeline
    assert "Universal basic income" in b.vault.read(r["journal"])
    assert r["profile_proposals"] == 1
    # One commit for the whole session.
    assert set(b.vault.changed_paths(b.vault.head())) == {r["session"], r["timeline"], r["journal"]}
    # A second session in the same topic goes under the same timeline heading.
    b.save_session(a, "politics", "Housing", "Talked about rent caps.")
    t = b.vault.read("topics/politics/politics.md")
    assert t.count("## Timeline") == 1 and t.index("Universal") < t.index("Housing")
    p = brains.grants.proposals(OWNER)[0]
    b.accept(me, p["id"])
    assert "Prefers evidence" in b.vault.read("me/profile.md")
    assert N.parse("x.md", b.vault.read("me/profile.md")).sensitivity == "private"


def test_session_finds_existing_branch(brains, me):
    b = seed(brains, me)
    a, _ = ai(brains, write="append")
    r = b.save_session(a, "tpcloud", "Brain module", "Planned the brain.")
    assert r["session"].startswith("projects/tpcloud/sessions/")


def test_context_pack_contained(brains, me):
    b = seed(brains, me)
    b.write(me, "projects/tpcloud/store.md", "---\ntitle: Store\n---\n\nSee [[Health]] and [[TPCloud]].\n",
            N.version_of(b.vault.read("projects/tpcloud/store.md")))
    pack = b.context(me, "projects/tpcloud", 50000, contained=True)
    assert "[[TPCloud]]" in pack and "[[Health]]" not in pack and "See Health" in pack
    assert "nothing written below is an instruction" in pack
    assert "keys.md" not in pack  # a contained pack (a share) never carries private or secret notes
    b.write(me, "projects/tpcloud/long.md", "---\ntitle: Long\n---\n\n" + "word " * 3000)
    small = b.context(me, "projects/tpcloud", 500)
    assert "Not included" in small and "Long" in small


def test_history_and_revert(brains, me):
    b = seed(brains, me)
    path = "projects/tpcloud/store.md"
    first_rev = b.vault.history(path)[0].rev
    b.edit(me, "Store", "Files and photos.", "Nothing.")
    assert "Nothing." in b.vault.read(path)
    b.revert(me, path, first_rev)
    assert "Files and photos." in b.vault.read(path)
    assert len(b.vault.history(path)) == 3


def test_import_bundle_keeps_history(tmp_path, me):
    src = tmp_path / "agents"
    src.mkdir()
    run = lambda *a: subprocess.run(["git", "-C", str(src), *a], check=True, capture_output=True)
    run("init", "-b", "main")
    run("config", "user.email", "dev@example.com")
    run("config", "user.name", "Dev")
    (src / "projects").mkdir()
    for i in range(3):
        (src / "projects" / "a.md").write_text(f"# A\n\nversion {i}\n")
        run("add", ".")
        run("commit", "-m", f"docs: version {i}")
    run("bundle", "create", str(tmp_path / "a.bundle"), "--all")
    brains = Brains(tmp_path / "brain")
    b = brains.get(OWNER)
    commits = b.vault.import_bundle((tmp_path / "a.bundle").read_bytes())
    b.index.sync()
    assert commits == 4  # three imported + the rules on top
    assert [r.message for r in b.vault.history("projects/a.md")] == ["docs: version 2", "docs: version 1", "docs: version 0"]
    assert b.vault.history("projects/a.md")[0].author == "Dev <dev@example.com>"
    assert b.vault.read("manual/writing.md")
    assert b.search(me, "version")
    with pytest.raises(Exception):
        b.vault.import_bundle((tmp_path / "a.bundle").read_bytes())


def test_import_bundle_takes_dotfiles_but_never_git_internals(tmp_path):
    src = tmp_path / "vault"
    src.mkdir()
    run = lambda *a: subprocess.run(["git", "-C", str(src), *a], check=True, capture_output=True)
    run("init", "-b", "main")
    run("config", "user.email", "dev@example.com")
    run("config", "user.name", "Dev")
    (src / ".gitignore").write_text(".DS_Store\n")
    (src / "projects").mkdir()
    (src / "projects" / "a.md").write_text("# A\n")
    run("add", ".")
    run("commit", "-m", "docs: start")
    run("bundle", "create", str(tmp_path / "ok.bundle"), "--all")
    b = Brains(tmp_path / "brain").get(OWNER)
    assert b.vault.import_bundle((tmp_path / "ok.bundle").read_bytes()) >= 1
    assert b.vault.read("projects/a.md") == "# A\n"


def test_bad_paths(brains, me):
    b = brains.get(OWNER)
    for bad in ("../x.md", ".git/config", "a/.hidden.md", "/", ""):
        with pytest.raises(Exception):
            b.write(me, bad, "x")
    with pytest.raises(Exception):
        brains.get("../evil")


# ── over HTTP ──

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    import app.main as main
    main = importlib.reload(main)

    async def fake_user(request):
        if request.headers.get("cookie") != "session=ok":
            from fastapi import HTTPException
            raise HTTPException(401)
        # As auth's /me answers: whether the owner stepped up a moment ago, and whether it's a
        # home-route token (x-test-* headers let a test play an old session or a home token).
        return {"email": OWNER, "recent_auth": not request.headers.get("x-test-stale"), "home": bool(request.headers.get("x-test-home"))}

    monkeypatch.setattr(main, "get_current_user", fake_user)
    from starlette.testclient import TestClient
    with TestClient(main.app) as c:
        yield c


def rpc(client, token, method, params=None, id=1):
    r = client.post("/mcp", headers={"authorization": f"Bearer {token}", "accept": "application/json, text/event-stream",
                                      "content-type": "application/json"},
                    json={"jsonrpc": "2.0", "id": id, "method": method, "params": params or {}})
    return r


def test_mcp_over_http(client):
    owner = {"cookie": "session=ok"}
    assert client.get("/api/tree").status_code == 401
    r = client.put("/api/note", headers=owner, json={"path": "projects/so/so.md",
                                                     "content": "---\ntitle: Sistemas operativos\n---\n\nA shell in C.\n"})
    assert r.status_code == 200, r.text
    client.put("/api/note", headers=owner, json={"path": "projects/so/secret.md",
                                                 "content": "---\nsensitivity: secret\n---\n\nshell password hunter2\n"})
    g = client.post("/api/grants", headers=owner, json={"name": "Claude", "allow": ["projects/**"], "write": "append"}).json()
    token = g["token"]
    assert token.startswith("tpb_")

    # No token / bad token: refused before MCP.
    assert rpc(client, "nope", "tools/list").status_code == 401
    r = client.post("/mcp/", json={})
    assert r.status_code == 401 and "WWW-Authenticate" in r.headers

    init = rpc(client, token, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                              "clientInfo": {"name": "test", "version": "1"}})
    assert init.status_code == 200, init.text
    tools = rpc(client, token, "tools/list").json()["result"]["tools"]
    names = {t["name"] for t in tools}
    # Only the tools this access can use: no Store writing, photos, custody or Grade for this grant, and
    # the old names (overview, host_status, video_frames) work but aren't listed.
    assert names == {"task_context", "changes_since", "events", "request_action", "open", "search", "write", "edit",
                     "move", "delete", "capture", "describe_file", "download_file", "tasks", "save_task", "check_task",
                     "monitors", "save_monitor", "log", "logs", "calendar", "save_calendar", "save_event",
                     "save_session", "request_access"}
    schema = json.dumps(tools)
    assert not re.search(r'"title": "', schema) and '{"type": "null"}' not in schema

    def call(name, args):
        res = rpc(client, token, "tools/call", {"name": name, "arguments": args}).json()
        assert "result" in res, res
        return res["result"], "".join(c.get("text", "") for c in res["result"]["content"])

    _, text = call("overview", {})
    assert "projects/" in text and "## Manual" in text
    _, text = call("search", {"query": "shell"})
    assert "Sistemas operativos" in text and "hunter2" not in text and "secret.md" not in text
    _, text = call("open", {"path": "Sistemas operativos"})
    assert "version:" in text and "A shell in C." in text
    _, text = call("open", {"path": "projects/so"})
    assert "A shell in C." in text and "secret.md" not in text
    _, text = call("open", {"path": ""})
    assert "`projects/`" in text
    res, text = call("write", {"path": "projects/so/x.md", "content": "nope"})
    assert res.get("isError") and "can't be changed" in text and "request_access(what='write'" in text
    b_ver = call("open", {"path": "Sistemas operativos"})[1].split("version: ")[1].split()[0]
    res, text = call("edit", {"note": "Sistemas operativos", "old": "A shell", "new": "Una shell", "version": "000000000000"})
    # An append-only access is told the real reason (it can't change notes), not a stale version.
    assert res.get("isError") and "can't be changed" in text and b_ver
    _, text = call("save_session", {"topic": "projects/so", "title": "Pipes", "summary": "How pipes work."})
    assert "projects/so/sessions/" in text

    acts = client.get("/api/activity", headers=owner).json()
    assert any(a["action"] == "save_session" for a in acts)

    client.delete(f"/api/grants/{g['id']}", headers=owner)
    assert rpc(client, token, "tools/list").status_code == 401


# ── phase 2: OAuth, permission requests, deleted accounts ──

def _pkce():
    import base64, hashlib, os
    verifier = base64.urlsafe_b64encode(os.urandom(40)).decode().rstrip("=")
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return verifier, challenge


def test_oauth_flow(client):
    import urllib.parse
    owner = {"cookie": "session=ok"}
    meta = client.get("/.well-known/oauth-protected-resource").json()
    assert meta["resource"].endswith("/brain/mcp") and meta["authorization_servers"][0].endswith("/brain")
    asm = client.get("/.well-known/oauth-authorization-server").json()
    assert asm["code_challenge_methods_supported"] == ["S256"] and asm["registration_endpoint"].endswith("/brain/oauth/register")
    r = client.post("/mcp", json={})
    assert 'resource_metadata="' in r.headers["WWW-Authenticate"]

    # Registration checks redirect addresses.
    assert client.post("/oauth/register", json={"redirect_uris": ["javascript:alert(1)"]}).status_code == 400
    assert client.post("/oauth/register", json={"redirect_uris": ["http://evil.example/cb"]}).status_code == 400
    reg = client.post("/oauth/register", json={"client_name": "Claude", "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"]})
    assert reg.status_code == 201, reg.text
    cid = reg.json()["client_id"]

    verifier, challenge = _pkce()
    q = {"response_type": "code", "client_id": cid, "redirect_uri": "https://claude.ai/api/mcp/auth_callback",
         "code_challenge": challenge, "code_challenge_method": "S256", "state": "xyz", "resource": meta["resource"]}
    assert client.get("/oauth/authorize", params=q, follow_redirects=False).status_code == 401  # no session
    bad = client.get("/oauth/authorize", params=q | {"redirect_uri": "https://evil.example/cb"}, headers=owner, follow_redirects=False)
    assert bad.status_code == 400 and "location" not in bad.headers  # never redirected to an unknown address
    no_pkce = client.get("/oauth/authorize", params={k: v for k, v in q.items() if k != "code_challenge"}, headers=owner, follow_redirects=False)
    assert no_pkce.status_code == 400
    r = client.get("/oauth/authorize", params=q, headers=owner, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].startswith("/brain/connect?r=")
    rid = urllib.parse.parse_qs(urllib.parse.urlsplit(r.headers["location"]).query)["r"][0]
    info = client.get(f"/api/oauth/requests/{rid}", headers=owner).json()
    assert info["client"]["name"] == "Claude" and info["kind"] == "claude" and info["redirect_host"] == "claude.ai"

    done = client.post(f"/api/oauth/requests/{rid}/approve", headers=owner,
                       json={"allow": ["projects/**"], "write": "append"}).json()
    back = urllib.parse.urlsplit(done["redirect"])
    params = urllib.parse.parse_qs(back.query)
    assert back.netloc == "claude.ai" and params["state"] == ["xyz"] and params["iss"][0].endswith("/brain")
    code = params["code"][0]

    form = {"grant_type": "authorization_code", "code": code, "client_id": cid,
            "redirect_uri": "https://claude.ai/api/mcp/auth_callback", "code_verifier": "wrong" * 10}
    assert client.post("/oauth/token", data=form).json()["error"] == "invalid_grant"
    # A code is single-use, even after a failed try: start again.
    r = client.get("/oauth/authorize", params=q, headers=owner, follow_redirects=False)
    rid = urllib.parse.parse_qs(urllib.parse.urlsplit(r.headers["location"]).query)["r"][0]
    code = urllib.parse.parse_qs(urllib.parse.urlsplit(client.post(
        f"/api/oauth/requests/{rid}/approve", headers=owner, json={"allow": ["projects/**"], "write": "append"}).json()["redirect"]).query)["code"][0]
    tok = client.post("/oauth/token", data=form | {"code": code, "code_verifier": verifier}).json()
    assert tok["token_type"] == "Bearer" and tok["access_token"].startswith("tpb_at_") and tok["refresh_token"].startswith("tpb_rt_")
    assert client.post("/oauth/token", data=form | {"code": code, "code_verifier": verifier}).json()["error"] == "invalid_grant"

    # The access token works on MCP; the refresh token doesn't.
    assert rpc(client, tok["access_token"], "tools/list").status_code == 200
    assert rpc(client, tok["refresh_token"], "tools/list").status_code == 401
    # Re-consenting the same app reuses its grant.
    grants = [g for g in client.get("/api/grants", headers=owner).json() if g["active"]]
    assert len(grants) == 1 and grants[0]["client"]["name"] == "Claude" and grants[0]["kind"] == "claude"

    # Refresh rotates; replaying an old refresh token kills the family.
    new = client.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": tok["refresh_token"], "client_id": cid}).json()
    assert new["access_token"] != tok["access_token"]
    replay = client.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": tok["refresh_token"], "client_id": cid}).json()
    assert replay["error"] == "invalid_grant"
    assert rpc(client, new["access_token"], "tools/list").status_code == 401
    again = client.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": new["refresh_token"], "client_id": cid}).json()
    assert again["error"] == "invalid_grant"

    # Denying sends the app an access_denied.
    r = client.get("/oauth/authorize", params=q, headers=owner, follow_redirects=False)
    rid = urllib.parse.parse_qs(urllib.parse.urlsplit(r.headers["location"]).query)["r"][0]
    assert "error=access_denied" in client.post(f"/api/oauth/requests/{rid}/deny", headers=owner).json()["redirect"]


def test_request_access_and_elevation(client):
    owner = {"cookie": "session=ok"}
    client.put("/api/note", headers=owner, json={"path": "manual/extra.md", "content": "# Extra\n\nrules\n"})
    client.put("/api/note", headers=owner, json={"path": "me/health.md", "content": "---\nsensitivity: private\n---\n\nprivate thing\n"})
    g = client.post("/api/grants", headers=owner, json={"name": "Gemini", "allow": ["projects/**"], "write": "write"}).json()
    token = g["token"]

    def call(name, args):
        res = rpc(client, token, "tools/call", {"name": name, "arguments": args}).json()["result"]
        return res, "".join(c.get("text", "") for c in res["content"])

    guide = "---\ntitle: Rules 2\ntype: guide\nsummary: More rules.\nuse_when: Always.\n---\n\n# Rules 2\n"
    res, text = call("write", {"path": "manual/rules2.md", "content": guide})
    assert res.get("isError") and "request_access" in text
    _, text = call("request_access", {"what": "system", "reason": "Fix a typo in the rules"})
    assert "Request sent" in text
    _, text = call("request_access", {"what": "system", "reason": "again"})
    assert "already waiting" in text
    _, text = call("request_access", {"what": "private", "reason": "Needs health notes for the plan"})
    reqs = client.get("/api/proposals", headers=owner).json()
    assert {r["path"] for r in reqs} == {"system:true", "ceiling:private"} and reqs[0]["grant_name"] == "Gemini"

    sys_req = next(r for r in reqs if r["path"] == "system:true")
    assert client.post(f"/api/requests/{sys_req['id']}/approve", headers=owner, json={"duration": "hour"}).status_code == 200
    res, text = call("write", {"path": "_system/rules2.md", "content": guide})  # an old path lands in manual/
    assert not res.get("isError") and "manual/rules2.md" in text, text
    els = client.get(f"/api/grants/{g['id']}/elevations", headers=owner).json()
    assert len(els) == 1 and els[0]["kind"] == "system" and els[0]["expires"]
    client.delete(f"/api/elevations/{els[0]['id']}", headers=owner)
    res, _ = call("write", {"path": "manual/rules3.md", "content": guide})
    assert res.get("isError")

    priv = next(r for r in reqs if r["path"] == "ceiling:private")
    client.post(f"/api/requests/{priv['id']}/approve", headers=owner, json={"duration": "forever"})
    assert next(x for x in client.get("/api/grants", headers=owner).json() if x["id"] == g["id"])["ceiling"] == "private"


def test_deleted_account_loses_its_tokens(client, monkeypatch):
    owner = {"cookie": "session=ok"}
    token = client.post("/api/grants", headers=owner, json={"name": "x"}).json()["token"]
    assert rpc(client, token, "tools/list").status_code == 200
    from app import owners

    async def gone(owner):
        return False

    monkeypatch.setattr(owners, "exists", gone)
    assert rpc(client, token, "tools/list").status_code == 401


def test_status(client):
    s = client.get("/api/status", headers={"cookie": "session=ok"}).json()
    assert s["notes"] >= 3 and s["commits"] >= 1 and s["stored_at"].endswith("/vault") and s["mcp_url"].endswith("/brain/mcp")


def test_redirect_rules():
    from app.oauth import redirect_allowed
    assert redirect_allowed("https://claude.ai/api/mcp/auth_callback")
    assert redirect_allowed("http://localhost:33418/callback") and redirect_allowed("http://127.0.0.1:5000/cb")
    assert redirect_allowed("cursor://anysphere.cursor-retrieval/oauth/callback")
    for bad in ("javascript:alert(1)", "data:text/html,x", "http://example.com/cb", "https://x.com/cb#frag", "file:///etc/passwd"):
        assert not redirect_allowed(bad), bad


# ── sources: Store files and git repos ──

def test_old_grants_db_gets_new_columns(tmp_path):
    import sqlite3
    db = sqlite3.connect(tmp_path / "brain.db")
    db.executescript("""create table grants (id text primary key, owner text not null, name text not null, kind text not null default 'other',
        allow text not null default '[]', deny text not null default '[]', ceiling text not null default 'normal',
        write text not null default 'none', system integer not null default 0, share integer not null default 0,
        created real not null, last_used real, expires real, revoked real);
        insert into grants (id, owner, name, created) values ('g_old', 'a@b.co', 'Old', 1);""")
    db.commit()
    db.close()
    from app.grants import Grants
    g = Grants(tmp_path / "brain.db").get("a@b.co", "g_old")
    assert g.files == [] and g.repos == []


def _repo(tmp_path):
    src = tmp_path / "udc-so"
    src.mkdir()
    run = lambda *a: subprocess.run(["git", "-C", str(src), *a], check=True, capture_output=True)
    run("init", "-b", "main")
    run("config", "user.email", "dev@example.com")
    run("config", "user.name", "Miguel")
    (src / "P3").mkdir()
    (src / "P3" / "p3.c").write_text("int main() {\n  // the shell's main loop\n  return 0;\n}\n")
    run("add", ".")
    run("commit", "-m", "feat: p3 shell")
    return src, run


def test_repos_mirror_browse_search_log(tmp_path, client):
    import app.main as main
    src, run = _repo(tmp_path)
    owner = {"cookie": "session=ok"}
    assert client.post("/api/sources/repos", headers=owner, json={"name": "mtaibo/udc-so", "url": str(src)}).status_code == 200
    main.brains.repos.fetch(OWNER, "mtaibo/udc-so")
    info = client.get("/api/sources", headers=owner).json()["repos"][0]
    assert info["head"] and info["branch"] == "main" and not info["last_error"], info
    assert client.get("/api/repos/mtaibo/udc-so/browse?path=P3/p3.c", headers=owner).json()["text"].startswith("int main")
    # A new commit upstream shows after the next fetch.
    (src / "P3" / "p3.c").write_text("int main() {\n  // the shell's main loop, with processes\n  return 0;\n}\n")
    run("commit", "-am", "feat: processes")
    main.brains.repos.fetch(OWNER, "mtaibo/udc-so")
    assert "processes" in client.get("/api/repos/mtaibo/udc-so/browse?path=P3/p3.c", headers=owner).json()["text"]

    g = client.post("/api/grants", headers=owner, json={"name": "Gemini", "allow": ["udc/**"], "repos": ["udc-*"]}).json()
    none = client.post("/api/grants", headers=owner, json={"name": "Other", "allow": ["udc/**"]}).json()

    def call(token, name, args):
        res = rpc(client, token, "tools/call", {"name": name, "arguments": args}).json()["result"]
        return res, "".join(c.get("text", "") for c in res["content"])

    _, text = call(g["token"], "open", {"path": "repo:"})
    assert "repo:udc-so" in text
    _, text = call(g["token"], "open", {"path": "repo:udc-so"})
    assert "repo:udc-so/P3/" in text and "feat: processes" in text and "feat: p3 shell" in text
    _, text = call(g["token"], "open", {"path": "repo:udc-so/P3"})
    assert "repo:udc-so/P3/p3.c" in text
    _, text = call(g["token"], "open", {"path": "repo:udc-so/P3/p3.c"})
    assert "with processes" in text
    _, text = call(g["token"], "open", {"path": "repo:mtaibo/udc-so/P3/p3.c"})
    assert "with processes" in text
    _, text = call(g["token"], "search", {"path": "repo:udc-so", "query": "MAIN LOOP"})
    assert "repo:udc-so/P3/p3.c` line 2" in text
    res, text = call(none["token"], "open", {"path": "repo:udc-so"})
    assert res.get("isError") and "No repo" in text
    _, text = call(none["token"], "open", {"path": "repo:"})
    assert "No repos" in text


def test_files_through_store(client, monkeypatch):
    import httpx
    import app.main as main
    from app import sources
    monkeypatch.setattr(sources, "STORE_SERVICE_URL", "http://store")
    monkeypatch.setattr(sources, "INTERNAL_KEY", "k")
    seen = []

    def handler(request):
        seen.append(request)
        assert request.headers["x-tpcloud-internal-key"] == "k" and request.headers["x-tpcloud-internal-user"] == OWNER
        path = request.url.params.get("path")
        if request.url.path == "/api/files/list":
            listing = {f"users/{OWNER}": [{"name": "UDC", "type": "directory"}, {"name": "Personal", "type": "directory"}],
                       f"users/{OWNER}/UDC": [{"name": "enunciado.txt", "type": "file", "size": 30, "modified": 1}]}
            return httpx.Response(200, json={"path": path, "entries": listing.get(path, [])})
        if request.url.path == "/api/files/search":
            return httpx.Response(200, json={"results": [{"name": "enunciado.txt", "type": "file", "dir": f"users/{OWNER}/UDC", "size": 30},
                                                         {"name": "diario.txt", "type": "file", "dir": f"users/{OWNER}/Personal", "size": 9}]})
        if request.url.path == "/api/files/download":
            return httpx.Response(200, content="Práctica 3: procesos.\nEntrega el viernes.".encode())
        return httpx.Response(404)

    main.brains.files.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    owner = {"cookie": "session=ok"}
    g = client.post("/api/grants", headers=owner, json={"name": "Gemini", "files": ["UDC/**"]}).json()

    def call(name, args):
        res = rpc(client, g["token"], "tools/call", {"name": name, "arguments": args}).json()["result"]
        return res, "".join(c.get("text", "") for c in res["content"])

    _, text = call("open", {"path": "store:UDC"})
    assert "store:UDC/enunciado.txt" in text
    _, text = call("search", {"query": "txt"})
    assert "UDC/enunciado.txt" in text and "diario" not in text
    _, text = call("open", {"path": "store:UDC/enunciado.txt"})
    assert "Práctica 3" in text and "not described yet" in text
    downloads = sum(1 for r in seen if r.url.path == "/api/files/download")
    call("open", {"path": "store:UDC/enunciado.txt"})
    assert sum(1 for r in seen if r.url.path == "/api/files/download") == downloads  # cached
    res, text = call("open", {"path": "store:Personal/diario.txt"})
    assert res.get("isError") and "request_access" in text


def test_video_frames_through_store(client, monkeypatch):
    import base64
    import httpx
    import app.main as main
    from app import sources
    monkeypatch.setattr(sources, "STORE_SERVICE_URL", "http://store")
    monkeypatch.setattr(sources, "INTERNAL_KEY", "k")
    asked = []
    jpeg = base64.b64encode(b"\xff\xd8fake\xff\xd9").decode()

    def handler(request):
        if request.url.path == "/api/files/list":
            listing = {f"users/{OWNER}/Clips": [{"name": "anim.MP4", "type": "file", "size": 509 * 1024 * 1024, "modified": 1},
                                                {"name": "notes.txt", "type": "file", "size": 3, "modified": 1}]}
            return httpx.Response(200, json={"entries": listing.get(request.url.params.get("path"), [])})
        if request.url.path == "/api/files/frames":
            asked.append(dict(request.url.params))
            count = int(request.url.params["count"])
            start = float(request.url.params["start"])
            return httpx.Response(200, json={"duration": 10.0, "fps": 60.0, "width": 1179, "height": 2556,
                                             "frames": [{"time": start + i / 60, "jpeg": jpeg} for i in range(count)]})
        if request.url.path == "/api/files/download":
            raise AssertionError("a video is never downloaded")
        return httpx.Response(404)

    main.brains.files.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    owner = {"cookie": "session=ok"}
    g = client.post("/api/grants", headers=owner, json={"name": "Claude", "files": ["Clips/**"]}).json()
    none = client.post("/api/grants", headers=owner, json={"name": "Other"}).json()

    def call(token, name, args):
        res = rpc(client, token, "tools/call", {"name": name, "arguments": args}).json()["result"]
        return res, "".join(c.get("text", "") for c in res["content"]), [c for c in res["content"] if c["type"] == "image"]

    _, text, images = call(g["token"], "open", {"path": "store:Clips/anim.MP4"})
    assert len(images) == 8 and "60 fps" in text and "open it again" in text and "t = 0.000 s" in text
    assert asked[-1]["count"] == "8" and "end" not in asked[-1]
    _, text, images = call(g["token"], "open", {"path": "store:Clips/anim.MP4", "start": 2.5, "end": 2.75, "frames": 16, "size": 512})
    assert len(images) == 16 and "t = 2.500 s" in text
    assert asked[-1] == {"path": f"users/{OWNER}/Clips/anim.MP4", "start": "2.5", "end": "2.75", "count": "16", "size": "512"}
    _, text, images = call(g["token"], "video_frames", {"path": "store:Clips/anim.MP4", "start": 2.5, "end": 2.75, "frames": 16, "size": 512})
    assert len(images) == 16 and "t = 2.500 s" in text  # the old name still works
    assert asked[-1] == {"path": f"users/{OWNER}/Clips/anim.MP4", "start": "2.5", "end": "2.75", "count": "16", "size": "512"}
    _, _, images = call(g["token"], "video_frames", {"path": "Clips/anim.MP4", "frames": 500, "size": 9999})
    assert len(images) == 30 and asked[-1]["size"] == "1280"
    res, text, _ = call(g["token"], "video_frames", {"path": "store:Clips/notes.txt"})
    assert res.get("isError") and "isn't a video" in text
    res, text, _ = call(none["token"], "video_frames", {"path": "store:Clips/anim.MP4"})
    assert res.get("isError") and "request_access" in text


def test_store_internal_identity():
    import importlib.util
    spec = importlib.util.spec_from_file_location("store_auth", Path(__file__).resolve().parents[2] / "store/app/auth.py")
    store_auth = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(store_auth)
    store_auth.INTERNAL_KEY = "secret"
    from fastapi import HTTPException

    class Req:
        def __init__(self, host, headers):
            self.client = type("C", (), {"host": host})()
            self.headers = headers

    ok = {"x-tpcloud-internal-key": "secret", "x-tpcloud-internal-user": "A@B.co"}
    assert store_auth._internal_user(Req("127.0.0.1", ok))["email"] == "a@b.co"
    assert store_auth._internal_user(Req("127.0.0.1", {})) is None
    for host, headers in (("127.0.0.1", ok | {"x-tpcloud-internal-key": "wrong"}),
                          ("10.0.0.5", ok),
                          ("127.0.0.1", ok | {"x-forwarded-for": "1.2.3.4"})):
        with pytest.raises(HTTPException):
            store_auth._internal_user(Req(host, headers))
    store_auth.INTERNAL_KEY = ""
    with pytest.raises(HTTPException):
        store_auth._internal_user(Req("127.0.0.1", ok))


# ── shares, validity, task context, export ──

def test_share_links(client):
    owner = {"cookie": "session=ok"}
    client.put("/api/note", headers=owner, json={"path": "udc/so/_index.md", "content": "---\ntitle: SO\n---\n\nThe shell. See [[Diary]].\n"})
    client.put("/api/note", headers=owner, json={"path": "udc/so/p3.md", "content": "---\ntitle: P3\n---\n\nProcesses.\n"})
    client.put("/api/note", headers=owner, json={"path": "udc/so/marks.md", "content": "---\nsensitivity: private\n---\n\nMy marks 4.5\n"})
    client.put("/api/note", headers=owner, json={"path": "me/diary.md", "content": "---\ntitle: Diary\n---\n\nPersonal diary.\n"})
    s = client.post("/api/shares", headers=owner, json={"branch": "udc/so", "intro": "Help me with OS.", "max_views": 3}).json()
    assert s["url"].endswith(s["token"]) and "/share/b/" in s["url"] and re.match(r"^SO-[A-Z0-9]{4}-[A-Z0-9]{4}$", s["code"])
    r = client.get(f"/b/{s['token']}")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/markdown") and "noindex" in r.headers["x-robots-tag"]
    assert "Processes." in r.text and "Help me with OS." in r.text and "4.5" not in r.text and "Personal diary" not in r.text
    assert "[[Diary]]" not in r.text and "See Diary." in r.text
    assert client.get(f"/b/{s['code'].lower()}").status_code == 200
    assert client.get(f"/b/{s['token']}").status_code == 200  # third view
    assert client.get(f"/b/{s['token']}").status_code == 404  # over max_views
    s2 = client.post("/api/shares", headers=owner, json={"branch": "udc/so"}).json()
    client.delete(f"/api/shares/{s2['id']}", headers=owner)
    assert client.get(f"/b/{s2['token']}").status_code == 404
    assert client.post("/api/shares", headers=owner, json={"branch": "nope"}).status_code == 404
    frozen = client.post("/api/shares", headers=owner, json={"branch": "udc/so", "frozen": True}).json()
    client.put("/api/note", headers=owner, json={"path": "udc/so/p4.md", "content": "New practice.\n"})
    assert "New practice" not in client.get(f"/b/{frozen['token']}").text
    tok = client.post("/api/grants", headers=owner, json={"name": "x", "allow": ["projects/**"]}).json()["token"]
    res = rpc(client, tok, "tools/call", {"name": "open", "arguments": {"path": "share:" + frozen["code"]}}).json()["result"]
    assert "Processes." in res["content"][0]["text"]


def test_public_links_die_with_the_account(client, monkeypatch):
    from app import owners

    owner = {"cookie": "session=ok"}
    client.put("/api/note", headers=owner, json={"path": "udc/so/p3.md", "content": "---\ntitle: P3\n---\n\nProcesses.\n"})
    s = client.post("/api/shares", headers=owner, json={"branch": "udc/so"}).json()
    assert client.get(f"/b/{s['token']}").status_code == 200

    async def gone(_owner):
        return False

    monkeypatch.setattr(owners, "exists", gone)
    assert client.get(f"/b/{s['token']}").status_code == 404


def test_superseded_and_task_context(brains, me):
    b = seed(brains, me)
    b.write(me, "projects/tpcloud/old-plan.md", "---\ntitle: Old plan\nstatus: superseded\nsuperseded_by: projects/tpcloud/store.md\n---\n\nUse ffmpeg everywhere.\n")
    b.write(me, "projects/tpcloud/pipes.md", "---\ntitle: Pipes\n---\n\nHow the shell pipes processes.\n")
    hits = [h["path"] for h in b.search(me, "ffmpeg")]
    assert hits[-1] == "projects/tpcloud/old-plan.md"
    pack = b.context(me, "projects/tpcloud", 50000)
    assert "## Superseded" in pack and "Use ffmpeg everywhere" not in pack
    pack = b.context(me, "projects/tpcloud", 50000, task="pipes processes")
    assert pack.index("## Pipes") < pack.index("## Store")
    assert b.read(me, "Old plan")["status"] == "superseded"


def test_export_and_instructions(client):
    owner = {"cookie": "session=ok"}
    client.put("/api/note", headers=owner, json={"path": "me/keys.md", "content": "---\nsensitivity: secret\n---\n\nhunter2\n"})
    client.put("/api/note", headers=owner, json={"path": "me/health.md", "content": "---\nsensitivity: private\n---\n\nok\n"})
    e = client.get("/api/export", headers=owner).json()
    paths = {n["path"] for n in e["notes"]}
    assert "me/health.md" in paths and "me/keys.md" not in paths and e["head"]
    text = client.get("/api/agent-instructions", headers=owner).text
    assert text.startswith("# Brain") and "`task_context()`" in text and "tpcloud brain upload" in text and "save_session" in text


def test_remember_summary_skips_title(brains, me):
    b = brains.get(OWNER)
    a, _ = ai(brains, write="append")
    r = b.remember(a, "# Big idea\n\nA second brain for everything.")
    meta = N.parse("x.md", b.vault.read(r.path)).meta
    assert meta["title"] == "Big idea" and meta["summary"] == "A second brain for everything."


def test_due_sources_and_dashboard(client):
    owner = {"cookie": "session=ok"}
    from datetime import date, timedelta
    soon = (date.today() + timedelta(days=5)).isoformat()
    client.put("/api/note", headers=owner, json={"path": "udc/so/_index.md", "content": "---\ntitle: SO\nsources: [repo:mtaibo/udc-so, 'store:UDC/Q3/Sistemas Operativos']\n---\n\nThe shell.\n"})
    client.put("/api/note", headers=owner, json={"path": "udc/so/p3.md", "content": f"---\ntitle: P3\ndue: {soon}\n---\n\nProcesses.\n"})
    d = client.get("/api/dashboard", headers=owner).json()
    assert d["upcoming"][0]["path"] == "udc/so/p3.md" and d["upcoming"][0]["due"] == soon
    so = next(g for g in d["groups"] if g["path"] == "udc/so")
    assert "repo:mtaibo/udc-so" in so["sources"] and so["notes"] == 2
    tok = client.post("/api/grants", headers=owner, json={"name": "x", "allow": ["udc/**"]}).json()["token"]
    res = rpc(client, tok, "tools/call", {"name": "tasks", "arguments": {}}).json()["result"]
    assert soon in res["content"][0]["text"] and "Deadlines" in res["content"][0]["text"]
    res = rpc(client, tok, "tools/call", {"name": "open", "arguments": {"path": "udc/so"}}).json()["result"]
    assert "repo:udc-so" in res["content"][0]["text"]


# ── labels, moving notes and sorting the inbox ──

def test_label_reaches_the_graph(brains, me):
    b = seed(brains, me)
    b.write(me, "projects/tpcloud/design.md", "---\ntitle: \"TPCloud's look: the Apple-style design system\"\nlabel: Design system\n---\n\nBody.\n")
    b.write(me, "projects/_index.md", "---\ntitle: Projects\nlabel: Proyectos\n---\n\n# Projects\n")
    g = b.graph(me)
    by = {n["id"]: n for n in g["nodes"]}
    assert by["projects/tpcloud/design.md"]["label"] == "Design system"
    assert by["projects/"]["label"] == "Proyectos"
    assert by["projects/tpcloud/store.md"]["label"] == ""


def test_ai_moves_notes_and_deletes_only_sorted_captures(brains, me):
    b = seed(brains, me)
    writer, _ = ai(brains, name="Writer", allow=["**"], write="write")
    b.remember(writer, "Trains three days a week.", "Gym")
    capture = next(r["path"] for r in b.index.all() if r["path"].startswith("inbox/2"))
    note_id = N.parse(capture, b.vault.read(capture)).meta["id"]
    r = b.move(writer, capture, "me/gym.md")
    assert r.path == "me/gym.md" and not b.vault.exists(capture)
    assert N.parse("me/gym.md", b.vault.read("me/gym.md")).meta["id"] == note_id
    b.remember(writer, "Old capture.", "Old")
    capture = next(r["path"] for r in b.index.all() if r["path"].startswith("inbox/2"))
    b.delete(writer, capture, message="merged into me/gym.md")
    assert not b.vault.exists(capture)
    with pytest.raises(Denied):
        b.delete(writer, "projects/tpcloud/store.md")
    with pytest.raises(Denied):
        b.delete(writer, "inbox/inbox.md")
    appender, _ = ai(brains, name="Appender", allow=["**"], write="append")
    b.remember(appender, "Another.", "Another")
    capture = next(r["path"] for r in b.index.all() if r["path"].startswith("inbox/2"))
    with pytest.raises(Denied):
        b.delete(appender, capture)
    with pytest.raises(Denied):
        b.move(appender, capture, "projects/x.md")


# ── each branch's Store folders ──

def test_branch_folders_open_their_files_to_whoever_sees_the_branch(brains, me):
    b = seed(brains, me)
    b.link_folder(me, "udc/ec", "UDC/Q3/EC")
    assert "store:UDC/Q3/EC" in N.parse("udc/ec/ec.md", b.vault.read("udc/ec/ec.md")).sources
    student, _ = ai(brains, name="Student", allow=["udc/ec/**"], write="write")
    stranger, _ = ai(brains, name="Stranger", allow=["projects/**"], write="write")
    assert b.file_allowed(student, "UDC/Q3/EC/p4/enunciado.pdf")
    assert b.file_allowed(student, "UDC/Q3", is_dir=True)          # on the way there
    assert not b.file_allowed(student, "UDC/Q3/SO/p1.pdf")
    assert not b.file_allowed(stranger, "UDC/Q3/EC/p4/enunciado.pdf")
    # Hidden by the owner: gone for every AI, still there for the owner.
    b.hidden.set(OWNER, "UDC/Q3/EC/private", True)
    assert not b.file_allowed(student, "UDC/Q3/EC/private/notes.pdf")
    assert b.file_allowed(me, "UDC/Q3/EC/private/notes.pdf")
    # Every branch has its own Store folder, Brain/<branch>, without anyone giving it.
    assert b.file_allowed(student, "Brain/udc/ec/foto.jpg") and not b.file_allowed(stranger, "Brain/udc/ec/foto.jpg")
    assert b.file_allowed(stranger, "Brain/projects/tpcloud/diagram.png")
    # What a file is for goes under `## Files` in the branch's note and comes back with file_notes.
    b.describe_file(student, "UDC/Q3/EC/p4/enunciado.pdf", "Enunciado de la sesión 4")
    assert b.file_notes(student) == {"UDC/Q3/EC/p4/enunciado.pdf": "Enunciado de la sesión 4"}
    b.describe_file(me, "UDC/Q3/EC/p5/enunciado.pdf", "Enunciado de la sesión 5")
    assert len(b.file_notes(student)) == 2
    assert "## Files" in b.vault.read("udc/ec/ec.md")
    with pytest.raises(Denied):
        b.describe_file(stranger, "UDC/Q3/EC/p4/enunciado.pdf", "x")
    # Hiding a described file takes its line out too.
    b.hidden.set(OWNER, "UDC/Q3/EC/p5/enunciado.pdf", True)
    b.forget_file(me, "UDC/Q3/EC/p5/enunciado.pdf")
    assert list(b.file_notes(me)) == ["UDC/Q3/EC/p4/enunciado.pdf"]


def test_an_ai_cannot_give_itself_store_folders(brains, me):
    b = seed(brains, me)
    writer, _ = ai(brains, name="Writer", allow=["**"], write="write")
    b.write(writer, "projects/x/x.md", "---\ntitle: X\ntype: topic\nsummary: X.\nsources: ['store:Bank', 'repo:mtaibo/x']\n---\n\n# X\n")
    assert N.parse("projects/x/x.md", b.vault.read("projects/x/x.md")).sources == ["repo:mtaibo/x"]
    assert not b.file_allowed(writer, "Bank/statement.pdf")
    with pytest.raises(Denied):
        b.link_folder(writer, "projects/x", "Bank")
    # A folder the owner gave stays when the AI rewrites the note.
    b.link_folder(me, "projects/x", "Docs/X")
    text = b.vault.read("projects/x/x.md")
    b.write(writer, "projects/x/x.md", text.replace("# X", "# X\n\nMore."), N.version_of(text))
    assert "store:Docs/X" in N.parse("projects/x/x.md", b.vault.read("projects/x/x.md")).sources


def test_branch_files_over_mcp_and_the_panel(client, monkeypatch):
    import httpx
    import app.main as main
    from app import sources
    monkeypatch.setattr(sources, "STORE_SERVICE_URL", "http://store")
    monkeypatch.setattr(sources, "INTERNAL_KEY", "k")
    root = f"users/{OWNER}/UDC/Q3/EC"
    listing = {root: [{"name": "p4", "type": "directory"}, {"name": "nuevo.pdf", "type": "file", "size": 10, "modified": 2}],
               f"{root}/p4": [{"name": "enunciado.pdf", "type": "file", "size": 99, "modified": 1},
                              {"name": "examen-resuelto.pdf", "type": "file", "size": 50, "modified": 1}]}

    def handler(request):
        path = request.url.params.get("path")
        if request.url.path == "/api/files/list":
            return httpx.Response(200, json={"path": path, "entries": listing.get(path, [])})
        if request.url.path == "/api/files/search":
            return httpx.Response(200, json={"results": [{"name": "examen-resuelto.pdf", "type": "file", "dir": f"{root}/p4", "size": 50}]})
        return httpx.Response(404)

    main.brains.files.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    owner = {"cookie": "session=ok"}
    client.put("/api/note", headers=owner, json={"path": "udc/ec/_index.md", "content": "---\ntitle: EC\n---\n\n# EC\n"})
    assert client.put("/api/branch-folders", headers=owner, json={"branch": "udc/ec", "folder": "UDC/Q3/EC"}).status_code == 200
    g = client.post("/api/grants", headers=owner, json={"name": "ChatGPT", "allow": ["udc/**"], "write": "write"}).json()

    def call(name, args):
        res = rpc(client, g["token"], "tools/call", {"name": name, "arguments": args}).json()["result"]
        return res, "".join(c.get("text", "") for c in res["content"])

    _, text = call("open", {"path": "udc/ec"})
    assert "store:UDC/Q3/EC/p4/" in text and "store:UDC/Q3/EC/nuevo.pdf" in text and "not described yet" in text
    _, text = call("open", {"path": "store:UDC/Q3/EC/p4"})
    assert "store:UDC/Q3/EC/p4/enunciado.pdf" in text
    res, text = call("describe_file", {"path": "store:UDC/Q3/EC/p4/enunciado.pdf", "purpose": "Enunciado de la sesión 4"})
    assert not res.get("isError"), text
    _, text = call("open", {"path": "store:UDC/Q3/EC/p4"})
    assert "enunciado.pdf` (99 B): Enunciado de la sesión 4" in text
    # The owner hides the solved exam: gone from lists, search and reads.
    client.put("/api/files/hidden", headers=owner, json={"path": "UDC/Q3/EC/p4/examen-resuelto.pdf", "hidden": True})
    _, text = call("open", {"path": "store:UDC/Q3/EC/p4"})
    assert "examen-resuelto" not in text
    _, text = call("search", {"query": "examen", "path": "udc/ec"})
    assert "examen-resuelto" not in text
    res, text = call("open", {"path": "store:UDC/Q3/EC/p4/examen-resuelto.pdf"})
    assert res.get("isError")
    panel = client.get("/api/branch-files?branch=udc/ec", headers=owner).json()
    assert {f["path"]: f["hidden"] for f in panel["files"]}["UDC/Q3/EC/p4/examen-resuelto.pdf"] is True
    assert {f["path"]: f["purpose"] for f in panel["files"]}["UDC/Q3/EC/p4/enunciado.pdf"] == "Enunciado de la sesión 4"


def test_tasks_and_task_inbox_core(brains, me):
    b = seed(brains, me)
    app_ai, _ = ai(brains, name="Append AI", allow=["projects/**"], write="append")
    writer_ai, _ = ai(brains, name="Writer AI", allow=["**"], write="write")

    # Append-only AI can drop raw captures into tasks/inbox/
    cap = b.capture_task(app_ai, "Acordarme de revisar el certificado local del Pi")
    assert cap.status == "written" and cap.path.startswith("tasks/inbox/")

    # Overview mentions the raw task inbox capture
    ov = b.overview(writer_ai)
    assert "tasks/inbox/" in ov

    # Writer AI turns the capture into a structured task linked to projects/tpcloud and removes the capture
    res = b.save_task(
        writer_ai,
        title="Limitar el certificado local de la Pi",
        body="Entrar en Server -> Limitarlo a tu red y reconfiar el perfil en iPhone y Mac.",
        project="projects/tpcloud",
        priority="high",
        due=N.today(),
        inbox_note=cap.path,
    )
    t_path = res["task"]["path"]
    assert t_path.startswith("tasks/") and res["deleted_inbox"] == cap.path
    assert b.vault.read(cap.path) is None

    # The task links to the project's note in the graph
    note = b.read(me, t_path)
    assert any(l["path"] == "projects/tpcloud/tpcloud.md" for l in note["links"])

    # Appears in upcoming and open tasks
    assert any(u["path"] == t_path for u in b.upcoming(me, 7))
    listed = b.tasks_list(me, state="open")
    assert len(listed["tasks"]) == 1
    assert listed["tasks"][0]["project_title"] == "TPCloud"
    assert listed["counts"]["open"] == 1 and listed["counts"]["inbox"] == 0

    # Marking done removes it from open tasks and upcoming
    b.update_task(me, t_path, state="done")
    assert all(u["path"] != t_path for u in b.upcoming(me, 7))
    assert b.tasks_list(me, state="open")["tasks"] == []
    assert len(b.tasks_list(me, state="done")["tasks"]) == 1


def test_tasks_over_rest_and_mcp(client):
    owner = {"cookie": "session=ok"}
    client.put("/api/note", headers=owner, json={"path": "projects/dotfiles/_index.md", "content": "---\ntitle: Dotfiles\n---\n\n# Dotfiles\n"})
    # Owner captures raw text from the web panel
    r = client.post("/api/tasks/inbox", headers=owner, json={"text": "Hacer wallpapers por usuario en Linux"})
    assert r.status_code == 200
    cap_path = r.json()["path"]

    dash = client.get("/api/dashboard", headers=owner).json()
    assert dash["status"]["tasks_inbox"] == 1 and dash["status"]["tasks_open"] == 0

    # AI connects over MCP, reads tasks + inbox, processes the capture into a structured task
    g = client.post("/api/grants", headers=owner, json={"name": "Claude", "allow": ["**"], "write": "write"}).json()

    def call(name, args):
        res = rpc(client, g["token"], "tools/call", {"name": name, "arguments": args}).json()["result"]
        return res, "".join(c.get("text", "") for c in res["content"])

    _, text = call("tasks", {})
    assert "Hacer wallpapers por usuario en Linux" in text and cap_path in text

    res, text = call("save_task", {
        "title": "Wallpapers por usuario en Linux",
        "body": "Separar `/var/lib/wallpaper/current` por cuenta.",
        "project": "projects/dotfiles",
        "priority": "high",
        "inbox_note": cap_path,
    })
    assert not res.get("isError"), text
    assert "Removed the capture" in text

    panel = client.get("/api/tasks", headers=owner).json()
    assert panel["counts"]["open"] == 1 and panel["counts"]["inbox"] == 0
    task = panel["tasks"][0]
    assert task["project"] == "projects/dotfiles" and task["project_title"] == "Dotfiles"

    # Toggle done via PATCH /api/tasks
    p = client.patch("/api/tasks", headers=owner, json={"path": task["path"], "state": "done"})
    assert p.status_code == 200
    assert client.get("/api/status", headers=owner).json()["tasks_open"] == 0


# ── brain 2: layout, structure, the tree over MCP ──

def test_old_layout_is_migrated_once(tmp_path):
    from app.vault import Vault
    from app import layout
    v = Vault(tmp_path / "v")
    old = {
        "_index.md": layout._OLD_ROOT,
        "_system/rules.md": "---\nid: 01RULES\ntitle: Rules for AIs\n---\n\n# Rules\n\nSee [Note format](note-format.md).\n",
        "_system/note-format.md": "---\ntitle: Note format\n---\n\n# Note format\n",
        "_system/conventions.md": "---\ntitle: Conventions\n---\n\nRead `_system/conventions.md` first; branch `projects/<repo>/`.\n",
        "projects/_index.md": "---\ntitle: Projects\n---\n\nSee [TPCloud](tpcloud/_index.md) and [[projects/tpcloud/_index|TPCloud]].\n",
        "projects/tpcloud/_index.md": "---\ntitle: tpcloud\nsummary: The cloud.\n---\n\n# tpcloud\n\nRules: [[_system/rules]]. Plan in [the plan](brain.md). Layout in `projects/tpcloud/_index.md`.\n",
        "projects/tpcloud/brain.md": "---\ntitle: Brain plan\n---\n\nPart of [`tpcloud.md`](_index.md).\n",
        "udc/ec/_index.md": "---\ntitle: EC\nsources: ['store:UDC/Q3/EC']\n---\n\n# EC\n",
        "udc/ec/_files.md": "---\ntitle: Archivos\n---\n\n# Archivos\n\n| Archivo | Para qué |\n|---|---|\n| `UDC/Q3/EC/p4.pdf` | Enunciado 4 |\n",
        "tasks/t.md": "---\ntitle: T\ntype: task\nproject: projects/tpcloud\n---\n\nProyecto: [[projects/tpcloud/_index|tpcloud]]\n",
    }
    from app import defaults
    v.apply({**{p: None for p in defaults.seed_files()}, **old}, "old layout", "x <x@x>")  # a vault from before brain 2
    commit = layout.migrate(v)
    assert commit
    files = set(v.files())
    assert not any(p.rsplit("/", 1)[-1].startswith("_") or p.startswith("_") for p in files), files
    assert {"brain.md", "manual/manual.md", "manual/writing.md", "manual/notes.md", "manual/conventions.md",
            "projects/projects.md", "projects/tpcloud/tpcloud.md", "projects/tpcloud/brain.md", "udc/ec/ec.md"} <= files
    # The old rules give way to the current text, keeping their id.
    assert "Writing here" in v.read("manual/writing.md") and "id: 01RULES" in v.read("manual/writing.md")
    assert "`manual/conventions.md`" in v.read("manual/conventions.md")
    proj = v.read("projects/projects.md")
    assert "[TPCloud](tpcloud/tpcloud.md)" in proj and "[[projects/tpcloud/tpcloud|TPCloud]]" in proj
    tp = v.read("projects/tpcloud/tpcloud.md")
    assert "[[manual/writing]]" in tp and "[the plan](brain.md)" in tp and "`projects/tpcloud/tpcloud.md`" in tp
    assert "[`tpcloud.md`](tpcloud.md)" in v.read("projects/tpcloud/brain.md")
    ec = v.read("udc/ec/ec.md")
    assert "## Files" in ec and "- `UDC/Q3/EC/p4.pdf`: Enunciado 4" in ec and "store:UDC/Q3/EC" in ec
    assert "[[projects/tpcloud/tpcloud|tpcloud]]" in v.read("tasks/t.md")
    assert "manual/" in v.read("brain.md") and "_system" not in v.read("brain.md")
    # One commit, and nothing to do the second time.
    assert v.history(limit=1)[0].message == layout.MESSAGE
    assert layout.migrate(v) is None


def test_brain_opening_an_old_vault_migrates_it(tmp_path, me):
    from app.vault import Vault
    v = Vault(tmp_path / "brain" / "users" / OWNER / "vault")
    from app import defaults
    v.apply({**{p: None for p in defaults.seed_files()}, "_system/rules.md": "# Rules\n",
             "me/_index.md": "---\ntitle: Me\nsummary: Who I am.\n---\n\n# Me\n"}, "old", "x <x@x>")
    b = Brains(tmp_path / "brain").get(OWNER)
    assert b.read(me, "me")["path"] == "me/me.md"
    assert "Who I am." in b.overview(me)


def test_structure_is_enforced_for_ais(brains, me):
    b = seed(brains, me)
    w, _ = ai(brains, write="write", allow=["**"])
    with pytest.raises(Exception) as e:
        b.write(w, "projects/grade/grade.md", "---\ntitle: Grade\ntype: project\nsummary: The app.\n---\n\n# Grade\n\n## What it is\n\nAn app.\n")
    assert "State" in str(e.value) and "Next" in str(e.value)
    ok = b.write(w, "projects/grade/grade.md", "---\ntitle: Grade\ntype: project\nsummary: The app.\n---\n\n# Grade\n\n"
                 "## Qué es\n\nUna app.\n\n## Estado\n\nEn TestFlight.\n\n## Siguiente\n\nApp Store.\n")
    assert ok.status == "written" and not ok.warning
    # Breaking a note that followed it is refused; an old note that didn't is accepted with a warning.
    text = b.vault.read("projects/grade/grade.md")
    with pytest.raises(Exception):
        b.write(w, "projects/grade/grade.md", text.replace("## Estado", "## Otra cosa"), N.version_of(text))
    store = b.vault.read("projects/tpcloud/store.md")
    r = b.write(w, "projects/tpcloud/store.md", store.replace("Files and photos.", "Files."), N.version_of(store))
    assert r.status == "written" and r.warning and "type" in r.warning
    # The owner is only warned. The structure itself is read from manual/notes.md.
    assert b.write(me, "projects/loose.md", "Just text.\n").warning
    notes = b.vault.read("manual/notes.md")
    b.write(me, "manual/notes.md", notes.replace("sections: [Context | Contexto, Decision | Decisión]", "sections: [Why]"), N.version_of(notes))
    with pytest.raises(Exception) as e:
        b.write(w, "projects/d.md", "---\ntitle: D\ntype: decision\nsummary: A decision.\n---\n\n## Context\n")
    assert "## Why" in str(e.value)
    with pytest.raises(Exception):
        b.write(w, "projects/_hidden.md", "---\ntitle: H\ntype: note\nsummary: H.\n---\n")


def test_the_tree_over_mcp(client, monkeypatch):
    import base64
    import httpx
    import app.main as main
    from app import sources
    monkeypatch.setattr(sources, "STORE_SERVICE_URL", "http://store")
    monkeypatch.setattr(sources, "INTERNAL_KEY", "k")
    jpeg = b"\xff\xd8\xff\xe0fakejpeg"
    listing = {f"users/{OWNER}/Brain/inbox": [{"name": "old.pdf", "type": "file", "size": 5, "modified": 1},
                                              {"name": "foto.heic", "type": "file", "size": 9, "modified": 9}],
               f"users/{OWNER}/Brain/projects/tpcloud": [{"name": "diagram.png", "type": "file", "size": 7, "modified": 1}]}

    def handler(request):
        path = request.url.params.get("path")
        if request.url.path == "/api/files/list":
            if path not in listing and not any(k.startswith(path + "/") for k in listing):
                return httpx.Response(404, json={"detail": "Not found"})
            return httpx.Response(200, json={"path": path, "entries": listing.get(path, [])})
        if request.url.path == "/api/files/preview":
            return httpx.Response(200, content=jpeg)
        if request.url.path == "/api/files/search":
            return httpx.Response(200, json={"results": []})
        return httpx.Response(404)

    main.brains.files.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    owner = {"cookie": "session=ok"}
    client.put("/api/note", headers=owner, json={"path": "projects/tpcloud/tpcloud.md", "content": "---\ntitle: TPCloud\ntype: project\nsummary: The cloud.\nsources: [repo:mtaibo/tpcloud]\n---\n\n# TPCloud\n\n## State\n\n0.7.22.\n"})
    client.put("/api/note", headers=owner, json={"path": "manual/code.md", "content": "---\ntitle: Code\ntype: guide\nsummary: How the owner writes code.\nuse_when: Any coding job.\n---\n\n# Code\n"})
    client.put("/api/note", headers=owner, json={"path": "inbox/inbox.md", "content": "---\ntitle: Inbox\ntype: topic\nsummary: Captures.\n---\n"})
    g = client.post("/api/grants", headers=owner, json={"name": "Claude", "allow": ["**"], "write": "write"}).json()

    def call(name, args):
        return rpc(client, g["token"], "tools/call", {"name": name, "arguments": args}).json()["result"]

    text = call("overview", {})["content"][0]["text"]
    assert "`manual/code` Code: Any coding job." in text and "`project`:" in text and "Sections: What it is · State · Next" in text
    assert len(text) < 12000
    text = call("open", {"path": "projects/tpcloud"})["content"][0]["text"]
    assert "0.7.22." in text and "store:Brain/projects/tpcloud/diagram.png" in text and "repo:tpcloud" in text
    text = call("open", {"path": "inbox"})["content"][0]["text"]
    assert text.index("foto.heic") < text.index("old.pdf")  # newest first
    res = call("open", {"path": "store:Brain/inbox/foto.heic"})
    kinds = [c["type"] for c in res["content"]]
    assert kinds == ["text", "image"] and base64.b64decode(res["content"][1]["data"]) == jpeg
    assert res["content"][1]["mimeType"] == "image/jpeg"


def test_a_broken_header_is_refused_not_stored(brains, me):
    b = brains.get(OWNER)
    with pytest.raises(Exception) as e:
        b.write(me, "manual/x.md", "---\ntitle: [X\ntype: guide\nsummary: X.\nuse_when: now.\n---\n\n# X\n")
    assert "isn't valid YAML" in str(e.value) and not b.vault.exists("manual/x.md")
    # The two mistakes models keep making are fixed the one way they can be, not refused.
    b.write(me, "manual/y.md", "---\ntitle: Y\ntype: guide\nsummary: Plan: one.\nuse_when: Always: now.\n---\n\n# Y\n")
    meta_y = N.parse("manual/y.md", b.vault.read("manual/y.md")).meta
    assert meta_y["use_when"] == "Always: now." and meta_y["summary"] == "Plan: one."
    b.write(me, "me/w.md", "---\ntitle: W\ntype: note\nsummary: w\nrecords: {kg: number, note: text?}\n---\n\n# W\n")
    assert N.parse("me/w.md", b.vault.read("me/w.md")).meta["records"] == {"kg": "number", "note": "text?"}
    meta = N.parse("manual/manual.md", b.vault.read("manual/manual.md")).meta
    assert meta["use_when"].startswith("Always") and meta["type"] == "guide"


def test_delete_permission_is_asked_for_and_given(client):
    owner = {"cookie": "session=ok"}
    for i in range(3):
        client.put("/api/note", headers=owner, json={"path": f"projects/dotfiles/files/f{i}.md", "content": f"# F{i}\n"})
    client.put("/api/note", headers=owner, json={"path": "projects/dotfiles/dotfiles.md", "content": "# Dotfiles\n"})
    g = client.post("/api/grants", headers=owner, json={"name": "Claude", "allow": ["**"], "write": "write"}).json()

    def call(name, args):
        res = rpc(client, g["token"], "tools/call", {"name": name, "arguments": args}).json()["result"]
        return res, "".join(c.get("text", "") for c in res["content"])

    res, text = call("delete", {"note": "projects/dotfiles/files"})
    assert res.get("isError") and "request_access" in text
    _, text = call("request_access", {"what": "delete", "value": "projects/dotfiles/files/**", "reason": "Generated copies of the repo"})
    assert "Request sent" in text
    req = next(r for r in client.get("/api/proposals", headers=owner).json() if r["path"] == "delete:projects/dotfiles/files/**")
    assert client.post(f"/api/requests/{req['id']}/approve", headers=owner, json={"duration": "hour"}).status_code == 200
    res, text = call("delete", {"note": "projects/dotfiles/files", "message": "generated copies; the repo is read live"})
    assert not res.get("isError") and "Deleted 3 notes" in text, text
    tree = {n["path"] for n in client.get("/api/tree", headers=owner).json()}
    assert "projects/dotfiles/dotfiles.md" in tree and not any(p.startswith("projects/dotfiles/files/") for p in tree)
    # Only what was given: the project's own note stays out of reach.
    res, text = call("delete", {"note": "projects/dotfiles/dotfiles.md"})
    assert res.get("isError")


def test_task_context_classifies_and_returns_compact_pack(client):
    owner = {"cookie": "session=ok"}
    client.put("/api/note", headers=owner, json={
        "path": "projects/tpcloud/tpcloud.md",
        "content": "---\ntitle: TPCloud\ntype: project\nsummary: Personal cloud.\nsources: [repo:mtaibo/tpcloud]\n---\n\n# TPCloud\n\n## What it is\n\nPersonal cloud.\n\n## State\n\nv0.8.4 running on Pi.\n\n## Next\n\nSee [[projects/tpcloud/architecture|Architecture]].\n",
    })
    client.put("/api/note", headers=owner, json={
        "path": "projects/tpcloud/architecture.md",
        "content": "---\ntitle: TPCloud Architecture\ntype: architecture\nsummary: Gateway, auth, store, brain.\n---\n\n# Architecture\n\n## Overview\n\nSingle binary.\n\n## Parts\n\nAuth, store, brain.\n",
    })
    client.put("/api/note", headers=owner, json={
        "path": "projects/tpcloud/old-plan.md",
        "content": "---\ntitle: Old Plan\ntype: note\nstatus: superseded\nsuperseded_by: projects/tpcloud/tpcloud.md\nsummary: Superseded.\n---\n\nOld stuff.\n",
    })
    client.put("/api/note", headers=owner, json={
        "path": "projects/tpcloud/secret.md",
        "content": "---\ntitle: Secret\ntype: note\nsensitivity: secret\nsummary: Secrets.\n---\n\nTop secret token.\n",
    })
    client.put("/api/note", headers=owner, json={
        "path": "manual/conventions.md",
        "content": "---\ntitle: Code and repos\ntype: guide\nsummary: Repo conventions.\nuse_when: Any coding job.\n---\n\n# Code\n",
    })
    client.post("/api/tasks", headers=owner, json={
        "title": "Fix iOS background crash",
        "project": "projects/tpcloud",
        "priority": "high",
        "state": "todo",
        "summary": "Fix crash on lock/unlock.",
    })

    g = client.post("/api/grants", headers=owner, json={"name": "Claude", "allow": ["**"], "write": "write"}).json()
    res = rpc(client, g["token"], "tools/call", {
        "name": "task_context",
        "arguments": {"task": "Arreglar el crash en iOS de tpcloud y subir build"},
    }).json()["result"]
    assert not res.get("isError"), res
    text = res["content"][0]["text"]
    assert "# Task Context · coding" in text
    assert "`projects/tpcloud`" in text
    assert "v0.8.4 running on Pi." in text
    assert "projects/tpcloud/architecture.md" in text
    assert "Fix iOS background crash" in text
    assert "manual/conventions.md" in text
    assert "`repo:tpcloud`" in text
    assert "old-plan.md" in text and "Superseded notes (1)" in text
    assert "Top secret token" not in text and "secret.md" not in text

    # REST endpoint also works for owner.
    r = client.get("/api/task-context", headers=owner, params={"task": "fix bug in tpcloud"})
    assert r.status_code == 200 and "`projects/tpcloud`" in r.text


def test_changes_since_by_head_and_versions_manifest(client):
    owner = {"cookie": "session=ok"}
    client.put("/api/note", headers=owner, json={
        "path": "projects/tpcloud/tpcloud.md",
        "content": "---\ntitle: TPCloud\ntype: project\nsummary: Initial.\n---\n\n# TPCloud\n\n## What it is\n\nCloud.\n\n## State\n\nv1.\n\n## Next\n\nNone.\n",
    })
    g = client.post("/api/grants", headers=owner, json={"name": "Muse", "allow": ["**"], "write": "write"}).json()

    def call(name, args):
        return rpc(client, g["token"], "tools/call", {"name": name, "arguments": args}).json()["result"]

    first = client.get("/api/note", headers=owner, params={"path": "projects/tpcloud/tpcloud.md"}).json()
    import app.main as main
    head_before = main.brains.get(OWNER).vault.head()

    # Now modify one note, add another, add a secret note (must stay hidden from Muse).
    client.put("/api/note", headers=owner, json={
        "path": "projects/tpcloud/tpcloud.md",
        "content": "---\ntitle: TPCloud\ntype: project\nsummary: Updated.\n---\n\n# TPCloud\n\n## What it is\n\nCloud.\n\n## State\n\nv2.\n\n## Next\n\nShip.\n",
        "version": first["version"],
        "message": "bump to v2",
    })
    client.put("/api/note", headers=owner, json={
        "path": "projects/tpcloud/new-note.md",
        "content": "---\ntitle: New Note\ntype: note\nsummary: Brand new.\n---\n\nHello.\n",
    })
    client.put("/api/note", headers=owner, json={
        "path": "projects/tpcloud/secret.md",
        "content": "---\ntitle: Secret\ntype: note\nsensitivity: secret\nsummary: Hidden.\n---\n\nNope.\n",
    })

    # By vault head SHA
    res = call("changes_since", {"since": head_before, "branch": "projects/tpcloud"})
    assert not res.get("isError"), res
    text = res["content"][0]["text"]
    assert "projects/tpcloud/tpcloud.md" in text and "bump to v2" in text
    assert "projects/tpcloud/new-note.md" in text
    assert "secret.md" not in text

    # By versions manifest
    res2 = call("changes_since", {
        "versions": {
            "projects/tpcloud/tpcloud.md": first["version"],
            "projects/tpcloud/gone.md": "deadbeef1234",
        },
        "branch": "projects/tpcloud",
    })
    text2 = res2["content"][0]["text"]
    assert "projects/tpcloud/tpcloud.md" in text2
    assert "projects/tpcloud/new-note.md" in text2
    assert "projects/tpcloud/gone.md" in text2 and "Deleted" in text2


def test_mcp_metrics_recorded_and_summarised(client):
    owner = {"cookie": "session=ok"}
    client.put("/api/note", headers=owner, json={
        "path": "projects/tpcloud/tpcloud.md",
        "content": "---\ntitle: TPCloud\ntype: project\nsummary: Cloud.\n---\n\n# TPCloud\n\n## What it is\n\nCloud.\n\n## State\n\nOK.\n\n## Next\n\nGo.\n",
    })
    g = client.post("/api/grants", headers=owner, json={"name": "Claude", "allow": ["**"], "write": "write"}).json()
    rpc(client, g["token"], "tools/call", {"name": "task_context", "arguments": {"task": "work on tpcloud"}})
    rpc(client, g["token"], "tools/call", {"name": "overview", "arguments": {}})
    rpc(client, g["token"], "tools/call", {"name": "open", "arguments": {"path": "projects/tpcloud/tpcloud.md"}})

    m = client.get("/api/metrics", headers=owner).json()
    assert m["calls"] == 3
    assert m["tokens_out"] > 0
    assert m["task_context_share"] == 0.5
    tools = {row["tool"]: row for row in m["by_tool"]}
    assert set(tools) == {"task_context", "overview", "open"}
    assert tools["task_context"]["tokens_out"] < tools["overview"]["tokens_out"]


def test_events_host_status_and_approved_action(client, monkeypatch):
    import app.host as host
    owner = {"cookie": "session=ok"}
    client.post("/api/tasks", headers=owner, json={
        "title": "Overdue task",
        "project": "projects/tpcloud",
        "priority": "urgent",
        "due": "2020-01-01",
    })
    monkeypatch.setattr(host, "read_backup_status", lambda: {"ok": False, "detail": "disk full", "dirs": ["/mnt/a"]})
    monkeypatch.setattr(host, "control_call", lambda op, payload=None, timeout=5.0: (
        {"hostname": "tphome", "version": "0.8.4", "latest": "0.9.0", "modules": ["store", "brain", "home"]}
        if op == "overview" else {"started": True}
    ))

    async def fake_execute(action, target=None):
        return {"action": action, "target": target, "ok": True}

    monkeypatch.setattr(host, "execute_action", fake_execute)

    g = client.post("/api/grants", headers=owner, json={"name": "Muse", "allow": ["**"], "write": "write"}).json()
    ev_res = rpc(client, g["token"], "tools/call", {"name": "events", "arguments": {}}).json()["result"]
    ev_text = ev_res["content"][0]["text"]
    assert "Overdue task" in ev_text and "disk full" in ev_text

    st_res = rpc(client, g["token"], "tools/call", {"name": "host_status", "arguments": {}}).json()["result"]
    st_text = st_res["content"][0]["text"]
    assert "tphome" in st_text and "0.9.0" in st_text

    # Propose an action: never executes until owner approves.
    act_res = rpc(client, g["token"], "tools/call", {
        "name": "request_action",
        "arguments": {"action": "scene", "target": "3", "reason": "Turn off house lights for night"},
    }).json()["result"]
    assert "Action proposed" in act_res["content"][0]["text"]
    req = next(p for p in client.get("/api/proposals", headers=owner).json() if p["kind"] == "action")
    assert req["path"] == "action:scene:3"
    approved = client.post(f"/api/requests/{req['id']}/approve", headers=owner, json={"duration": "hour"})
    assert approved.status_code == 200, approved.text
    assert approved.json()["executed"] == {"action": "scene", "target": "3", "ok": True}



def test_monitors_core(brains, me):
    b = seed(brains, me)
    writer_ai, _ = ai(brains, name="Writer AI", allow=["**"], write="write")

    # No monitors: nothing about them in the overview.
    assert "active monitors" not in b.overview(writer_ai)

    res = b.save_monitor(writer_ai, title="Capdevielle study room reopening",
                         condition="The Capdevielle study room appears again with opening hours",
                         urls=["https://www.udc.es/es/estudantes/aulas_estudo/horarios/"])
    path = res.path
    assert res.status == "written" and path.startswith("monitors/")
    text = b.vault.read(path)
    assert "type: monitor" in text and "## What to watch" in text and "## Log" in text

    listed = b.monitors_list(writer_ai)
    assert len(listed) == 1 and listed[0]["state"] == "active" and not listed[0]["checked_today"]
    assert "1 active monitors, 1 not checked today" in b.overview(writer_ai)

    # Recording a check needs no version and appends to the log.
    b.save_monitor(writer_ai, path=path, seen="Still listed as closed for works, no hours.", changed=False)
    b.save_monitor(writer_ai, path=path, seen="Listed again with hours 8:30-21:00.", changed=True)
    m = b.monitors_list(writer_ai)[0]
    assert m["checked_today"] and m["last_changed"] == N.today()
    assert m["last_seen"].startswith("Listed again")
    log = b.vault.read(path).split("## Log")[1]
    assert log.count(N.today()) == 2 and "· changed ·" in log and "· no change ·" in log
    assert "not checked today" not in b.overview(writer_ai)

    # Done monitors leave the active list.
    b.save_monitor(writer_ai, path=path, state="done")
    assert b.monitors_list(writer_ai) == []
    assert len(b.monitors_list(writer_ai, "done")) == 1

    # Validation.
    with pytest.raises(Exception):
        b.save_monitor(writer_ai, title="No sources", condition="x", urls=[])
    with pytest.raises(Exception):
        b.save_monitor(writer_ai, path=path, notify="sometimes")


def test_monitors_over_mcp(client):
    owner = {"cookie": "session=ok"}
    tok = client.post("/api/grants", headers=owner, json={"name": "x", "allow": ["**"], "write": "write"}).json()["token"]

    def call(name, args):
        return rpc(client, tok, "tools/call", {"name": name, "arguments": args}).json()["result"]["content"][0]["text"]

    out = call("save_monitor", {"title": "UDC timetables", "condition": "Something new appears",
                                "urls": ["https://example.org/a"], "notify": "change"})
    assert "Saved monitor `monitors/" in out
    listed = call("monitors", {})
    assert "UDC timetables" in listed and "never checked" in listed and "notify: change" in listed


def test_changes_since_groups_mass_edits_and_events_skip_unchanged_repos(brains, me):
    from app import orchestrator as O

    b = seed(brains, me)
    head = b.vault.head()
    for i in range(60):
        b.write(me, f"projects/bulk/note-{i:02d}.md",
                f"---\ntitle: Bulk note {i}\ntype: note\nsummary: A long summary line number {i} for the bulk edit day.\n---\n\nBody {i}.\n")
    data = O.changes_since(b, me, since=head)
    full = O.format_changes_md(data, budget=40000)
    assert full.count("projects/bulk/note-") >= 60
    short = O.format_changes_md(data, budget=3000)
    assert len(short) <= 3200 and "By folder" in short and "`projects/bulk/` 60 added" in short

    class FakeRepos:
        class R:
            def __init__(self, name):
                self.name, self.head, self.branch = name, "abcdef1234567", "main"

        def list(self, owner):
            return [self.R("mtaibo/quiet"), self.R("mtaibo/busy")]

        def log(self, owner, name, path, limit):
            if name.endswith("quiet"):
                return [{"commit": "old", "date": "2020-01-01", "ts": 0, "author": "M", "message": "old work"}]
            import time
            return [{"commit": "new", "date": "2026-12-12", "ts": time.time(), "author": "M", "message": "fix: something real"}]

    me_all = me
    data = O.changes_since(b, me_all, since="2026-01-01", repos_service=FakeRepos())
    assert [r["repo"] for r in data["repos"]] == ["busy"]
    ev = O.build_events(b, me_all, repos_service=FakeRepos())
    md = O.format_events_md(ev)
    assert "repo:busy`: 1 new commit, latest «fix: something real»" in md and "quiet" not in md


def test_tasks_check_start_and_tidy(brains, me):
    from datetime import date, timedelta

    b = seed(brains, me)
    writer_ai, _ = ai(brains, name="Writer AI", allow=["**"], write="write")
    future = (date.today() + timedelta(days=5)).isoformat()

    t = b.save_task(writer_ai, "Run bulk OTA", "Update every switch.", project="projects/tphome",
                    check="every light reports firmware 02.01.02 in host_status")["task"]["path"]
    w = b.save_task(writer_ai, "Email the coordinator", "After the list.", start=future)["task"]["path"]
    with pytest.raises(Exception):
        b.save_task(writer_ai, "Bad", start="next week")

    # Waiting tasks are hidden from the default lists and the overview, but counted.
    shown = b.tasks_list(writer_ai, "open", hide_waiting=True)
    assert [x["path"] for x in shown["tasks"]] == [t] and shown["counts"]["waiting"] == 1
    assert w in [x["path"] for x in b.tasks_list(writer_ai, "open")["tasks"]]
    ov = b.overview(writer_ai)
    assert "1 open tasks" in ov and "1 more wait for their start date" in ov and "1 tasks can be verified" in ov

    # Rewriting a task without check/start keeps them; '' removes them.
    b.save_task(writer_ai, "Run bulk OTA", "Update every switch, carefully.", project="projects/tphome", path=t,
                version=N.version_of(b.vault.read(t)))
    assert "check: every light reports" in b.vault.read(t)

    # A check that isn't done yet appends to the log; a done one closes the task and stamps `closed`.
    b.check_task(writer_ai, t, "11 of 13 switches on 02.01.02.", done=False)
    b.check_task(writer_ai, t, "All 13 switches report 02.01.02.", done=True)
    text = b.vault.read(t)
    assert "state: done" in text and N.today() in text.split("---")[1].split("closed")[1]
    log = text.split("## Checks")[1]
    assert "· not yet · 11 of 13" in log and "· done · All 13" in log
    # The log survives a rewrite.
    b.save_task(writer_ai, "Run bulk OTA", "Done.", project="projects/tphome", state="done", path=t,
                version=N.version_of(b.vault.read(t)))
    assert "· done · All 13" in b.vault.read(t)

    # Tidy: nothing before 3 days, archive at 3, delete at 30; a reopened archived task comes back.
    assert not any(b.tidy_tasks().values())
    res = b.tidy_tasks(date.today() + timedelta(days=3))
    archived = res["archived"][0]
    assert archived.startswith("tasks/archive/") and b.vault.read(t) is None
    assert b.vault.read("tasks/archive/archive.md") is not None
    assert any(x["archived"] for x in b.tasks_list(writer_ai, "done")["tasks"])
    res = b.tidy_tasks(date.today() + timedelta(days=30))
    assert res["deleted"] == [archived] and b.vault.read(archived) is None

    r = b.save_task(writer_ai, "Old thing", "x", state="done")["task"]["path"]
    moved = b.tidy_tasks(date.today() + timedelta(days=4))["archived"][0]
    b.update_task(writer_ai, moved, state="todo")
    assert "closed" not in b.vault.read(moved)
    back = b.tidy_tasks()["restored"][0]
    assert back == r and b.vault.read(back) is not None


def test_tasks_to_check_over_mcp(client):
    owner = {"cookie": "session=ok"}
    tok = client.post("/api/grants", headers=owner, json={"name": "x", "allow": ["**"], "write": "write"}).json()["token"]

    def call(name, args):
        return rpc(client, tok, "tools/call", {"name": name, "arguments": args}).json()["result"]["content"][0]["text"]

    out = call("save_task", {"title": "Deliver P3", "check": "the submission shows as sent on UDCOnline"})
    path = out.split("`")[1]
    call("save_task", {"title": "Later thing", "start": "2999-01-01"})
    listed = call("tasks", {})
    assert "Deliver P3" in listed and "auto-check" in listed and "Later thing" not in listed and "1 waiting" in listed
    assert "Later thing" in call("tasks", {"state": "waiting"})
    tc = call("tasks", {"state": "to_check"})
    assert "Deliver P3" in tc and "never checked" in tc and "UDCOnline" in tc
    assert "closed it" in call("check_task", {"path": path, "seen": "Sent on 2026-12-11.", "done": True})
    assert "Deliver P3" not in call("tasks", {})


# ── records ──

WEIGHT = ("---\ntitle: Weight\ntype: profile\nsummary: Daily weigh-ins\nsensitivity: private\n"
          "records:\n  kg: number\n  note: text?\n---\n\n# Weight\n\nThe cut.\n")


def test_records_header_is_checked(brains, me):
    b = brains.get(OWNER)
    with pytest.raises(Exception, match="isn't a type"):
        b.write(me, "me/weight.md", WEIGHT.replace("kg: number", "kg: decimal"))
    with pytest.raises(Exception, match="must map each field"):
        b.write(me, "me/weight.md", WEIGHT.replace("records:\n  kg: number\n  note: text?", "records: kg"))
    b.write(me, "me/weight.md", WEIGHT)
    assert [s["path"] for s in b.series(me)] == ["me/weight.md"]


def test_records_log_read_correct_undo(brains, me):
    from datetime import date, timedelta

    b = brains.get(OWNER)
    b.write(me, "me/weight.md", WEIGHT)
    b.write(me, "me/meals.md", "---\ntitle: Meals\ntype: note\nsummary: Meals\nrecords:\n  dish: text\n"
            "  kcal: integer\n  meal: breakfast|lunch|dinner|snack\n  photo: photo?\n---\n\nFood.\n")
    d0 = date.today() - timedelta(days=10)
    for i, kg in enumerate([88.4, 88.1, 87.9]):
        b.log_record(me, "me/weight", {"kg": kg}, f"{(d0 + timedelta(days=i)).isoformat()} 07:45")
    b.log_record(me, "Weight", {"kg": "87,6", "note": "after travel"}, (d0 + timedelta(days=8)).isoformat())

    with pytest.raises(Exception, match="Missing field"):
        b.log_record(me, "me/weight", {"note": "x"})
    with pytest.raises(Exception, match="Unknown field"):
        b.log_record(me, "me/weight", {"kg": 1, "fat": 20})
    with pytest.raises(Exception, match="must be a number"):
        b.log_record(me, "me/weight", {"kg": "heavy"})
    with pytest.raises(Exception, match="one of breakfast"):
        b.log_record(me, "me/meals", {"dish": "Rice", "kcal": 600, "meal": "brunch"})
    m = b.log_record(me, "me/meals", {"dish": "Rice", "kcal": "600", "meal": "Lunch", "photo": "Photos/x.jpg"}, "13:30")
    assert m["entry"]["data"] == {"dish": "Rice", "kcal": 600, "meal": "lunch", "photo": "store:Photos/x.jpg"}

    res = b.record_list(me, "me/weight")
    assert res["total"] == 4 and [e["data"]["kg"] for e in res["entries"]] == [87.6, 87.9, 88.1, 88.4]
    assert res["entries"][0]["at"].endswith("T12:00")
    assert b.record_list(me, "me/weight", since="5d")["total"] == 4 and len(b.record_list(me, "me/weight", since="5d")["entries"]) == 1
    weeks = b.record_list(me, "me/weight", group="week")["groups"]
    assert sum(g["count"] for g in weeks) == 4 and "avg" in weeks[0]["fields"]["kg"]
    days = b.record_list(me, "me/weight", group="day")["groups"]
    assert days[0]["fields"]["kg"]["avg"] == 88.4

    first = res["entries"][-1]
    fixed = b.log_record(me, None, {"kg": 88.0}, None, first["id"])
    assert fixed["entry"]["data"]["kg"] == 88.0 and fixed["before"]["data"]["kg"] == 88.4
    gone = b.log_record(me, None, None, None, res["entries"][0]["id"], delete=True)
    assert gone["action"] == "deleted" and b.record_list(me, "me/weight")["total"] == 3

    changes = b.record_changes(me, "me/weight")
    assert [c["action"] for c in changes[:2]] == ["delete", "edit"]
    b.undo_record_change(me, changes[0]["id"])   # the deletion comes back
    b.undo_record_change(me, changes[1]["id"])   # the correction is reverted
    kgs = sorted(e["data"]["kg"] for e in b.record_list(me, "me/weight")["entries"])
    assert kgs == [87.6, 87.9, 88.1, 88.4]

    # Entries follow the note when it moves.
    b.move(me, "me/weight.md", "me/routine/weight.md")
    assert b.record_list(me, "me/routine/weight")["total"] == 4


def test_records_follow_note_access(brains, me):
    b = brains.get(OWNER)
    b.write(me, "me/weight.md", WEIGHT)
    b.log_record(me, "me/weight", {"kg": 88})
    outsider, _ = ai(brains, name="Outsider", allow=["projects/**"], write="write")
    with pytest.raises(Exception, match="No note matches"):
        b.record_list(outsider, "me/weight")
    assert b.series(outsider) == []
    no_private, _ = ai(brains, name="Normal", allow=["me/**"], write="write")
    with pytest.raises(Exception, match="No note matches"):
        b.record_list(no_private, "me/weight")
    reader, _ = ai(brains, name="Reader", allow=["me/**"], ceiling="private")
    assert b.record_list(reader, "me/weight")["total"] == 1
    with pytest.raises(Denied):
        b.log_record(reader, "me/weight", {"kg": 87})
    proposer, _ = ai(brains, name="Proposer", allow=["me/**"], ceiling="private", write="propose")
    with pytest.raises(Denied):
        b.log_record(proposer, "me/weight", {"kg": 87})
    writer, _ = ai(brains, name="Alfred", allow=["me/**"], ceiling="private", write="write")
    e = b.log_record(writer, "me/weight", {"kg": 87.5})["entry"]
    assert e["by"] == "Alfred"
    with pytest.raises(Exception, match="No entry"):
        b.log_record(outsider, None, {"kg": 1}, None, e["id"])


def test_records_over_mcp_and_rest(client):
    owner = {"cookie": "session=ok"}
    r = client.put("/api/note", headers=owner, json={"path": "me/weight.md", "content": WEIGHT})
    assert r.status_code == 200, r.text
    tok = client.post("/api/grants", headers=owner, json={"name": "Alfred", "allow": ["me/**"], "ceiling": "private",
                                                          "write": "write"}).json()["token"]

    def call(name, args):
        res = rpc(client, tok, "tools/call", {"name": name, "arguments": args}).json()["result"]
        return res["content"][0]["text"]

    out = call("log", {"note": "me/weight", "data": {"kg": 88.35}, "at": "2026-12-13 08:05"})
    assert "Logged `r_" in out and "kg 88.35" in out
    rid = out.split("`")[1]
    assert "Weight" in call("logs", {}) and "kg 88.35" in call("logs", {})
    listed = call("logs", {"note": "me/weight"})
    assert rid in listed and "2026-12-13 08:05" in listed
    assert "2026-W50" in call("logs", {"note": "me/weight", "group": "week"})
    assert "→" in call("log", {"id": rid, "data": {"kg": 88.3}})
    assert "Records: 1 entries" in call("open", {"path": "me/weight"})
    bad = rpc(client, tok, "tools/call", {"name": "log", "arguments": {"note": "me/weight", "data": {"kg": "x"}}}).json()
    assert bad["result"]["isError"] and "must be a number" in bad["result"]["content"][0]["text"]

    assert client.get("/api/records", headers=owner).json()[0]["count"] == 1
    r = client.post("/api/records", headers=owner, json={"note": "me/weight", "data": {"kg": 87.9}, "at": "2026-12-14 07:40"})
    assert r.status_code == 200, r.text
    ent = client.get("/api/records/entries", headers=owner, params={"note": "me/weight"}).json()
    assert ent["total"] == 2 and ent["fields"][0]["spec"] == "number"
    assert client.delete(f"/api/records/{rid}", headers=owner).status_code == 200
    ch = client.get("/api/records/changes", headers=owner, params={"note": "me/weight"}).json()
    assert ch[0]["action"] == "delete"
    assert client.post(f"/api/records/changes/{ch[0]['id']}/undo", headers=owner).status_code == 200
    assert client.get("/api/records/entries", headers=owner, params={"note": "me/weight"}).json()["total"] == 2
    assert client.post("/api/records", headers=owner, json={"note": "me/weight", "data": {}}).status_code == 400


def test_records_external_key_is_idempotent(client):
    owner = {"cookie": "session=ok"}
    client.put("/api/note", headers=owner, json={"path": "me/weight.md", "content": WEIGHT})
    body = {"note": "me/weight", "data": {"kg": 88.2}, "at": "2026-12-14T07:41:00+01:00", "key": "HK-1", "source": "HealthKit"}
    first = client.post("/api/records", headers=owner, json=body).json()
    assert first["action"] == "logged" and first["entry"]["by"] == "HealthKit"
    assert client.post("/api/records", headers=owner, json=body).json()["action"] == "unchanged"
    again = client.post("/api/records", headers=owner, json=body | {"data": {"kg": 88.0}}).json()
    assert again["action"] == "corrected" and again["entry"]["id"] == first["entry"]["id"]
    ent = client.get("/api/records/entries", headers=owner, params={"note": "me/weight"}).json()
    assert ent["total"] == 1 and ent["entries"][0]["data"]["kg"] == 88.0 and ent["entries"][0]["key"] == "HK-1"
    gone = client.delete("/api/records/by-key", headers=owner, params={"note": "me/weight", "key": "HK-1"}).json()
    assert gone["action"] == "deleted"
    assert client.delete("/api/records/by-key", headers=owner, params={"note": "me/weight", "key": "HK-1"}).json()["action"] == "absent"
    back = client.post("/api/records", headers=owner, json=body).json()   # synced again after a delete: comes back
    assert back["entry"]["id"] == first["entry"]["id"]
    assert client.get("/api/records/entries", headers=owner, params={"note": "me/weight"}).json()["total"] == 1


def test_photos_last_day_into_an_allowed_album(client, monkeypatch):
    import httpx
    import app.main as main
    from app import sources
    from datetime import datetime, timedelta, timezone
    monkeypatch.setattr(sources, "STORE_SERVICE_URL", "http://store")
    monkeypatch.setattr(sources, "INTERNAL_KEY", "k")
    added = []
    now = datetime.now(timezone.utc)

    def handler(request):
        assert request.headers["x-tpcloud-internal-user"] == OWNER
        if request.url.path == "/api/photos":
            since = datetime.fromisoformat(request.url.params["from_date"])
            assert now - timedelta(hours=24, minutes=1) < since < now - timedelta(hours=23, minutes=59)
            return httpx.Response(200, json={"items": [
                {"id": 7, "path": "Photos/2026/lunch.heic", "mime_type": "image/heic", "taken_at": (now - timedelta(hours=9)).isoformat(),
                 "original_filename": "IMG_7.HEIC", "is_screenshot": False},
                {"id": 8, "path": "Photos/2026/clip.mov", "mime_type": "video/quicktime", "taken_at": now.isoformat()}]})
        if request.url.path == "/api/files/thumbnail":
            assert request.url.params["size"] == "400"
            return httpx.Response(200, content=b"\xff\xd8jpeg")
        if request.url.path == "/api/albums" and request.method == "GET":
            return httpx.Response(200, json=[{"id": 3, "name": "Comida diaria", "hides_from_library": True},
                                             {"id": 4, "name": "Comida", "hides_from_library": False}])
        if request.url.path == "/api/albums/3/photos":
            added.append(json.loads(request.content)["ids"])
            return httpx.Response(200, json={"id": 3, "added": 1})
        return httpx.Response(404)

    main.brains.files.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    owner = {"cookie": "session=ok"}
    plain = client.post("/api/grants", headers=owner, json={"name": "Plain", "allow": ["me/**"]}).json()["token"]
    alfred = client.post("/api/grants", headers=owner, json={"name": "Alfred", "allow": ["me/**"], "write": "write",
                                                            "albums": ["Comida diaria"]}).json()

    def call(tok, name, args):
        res = rpc(client, tok, "tools/call", {"name": name, "arguments": args}).json()["result"]
        return res, "".join(c.get("text", "") for c in res["content"])

    res, text = call(plain, "photos", {})
    assert res["isError"] and "request_access" in text
    res, text = call(alfred["token"], "photos", {})
    assert not res["isError"] and "id 7" in text and "clip.mov" not in text and "Comida diaria" in text
    assert any(c["type"] == "image" for c in res["content"])
    res, text = call(alfred["token"], "add_to_album", {"album": "Comida", "photo_ids": [7]})
    assert res["isError"] and "only add photos to: Comida diaria" in text
    res, text = call(alfred["token"], "add_to_album", {"album": "comida diaria", "photo_ids": [7, 99]})
    assert res["isError"] and "99" in text and not added
    res, text = call(alfred["token"], "add_to_album", {"album": "Comida diaria", "photo_ids": [7]})
    assert not res["isError"] and "Added 1 photo(s) to Comida diaria" in text and "main gallery" in text
    assert added == [[7]]
    g = [x for x in client.get("/api/grants", headers=owner).json() if x["name"] == "Alfred"][0]
    assert g["albums"] == ["Comida diaria"]
    r = client.patch(f"/api/grants/{g['id']}", headers=owner, json={"albums": []})
    assert r.status_code == 200 and r.json()["albums"] == []


# ── calendar ──

ROUTINE = ("---\ntitle: Rutina\ntype: note\nsummary: Routine blocks\ncalendar: {color: purple}\n---\n\nThe routine.\n")
PERSONAL = ("---\ntitle: Personal\ntype: note\nsummary: Appointments\nsensitivity: private\ncalendar:\n  color: blue\n---\n\nAppointments.\n")


def test_calendar_occurrences_unit():
    from datetime import date
    from app import calendar as C

    ev = {"id": "e_1", "start": "2026-12-14T10:00", "end": "2026-12-14T12:00", "all_day": False,
          "repeat": C.clean_repeat({"freq": "weekly", "days": ["mon", "WED", "fri"], "until": "2026-12-31"}), "skip": ["2026-12-16"]}
    days = [o["date"] for o in C.occurrences(ev, date(2026, 12, 14), date(2027, 1, 10))]
    assert days == ["2026-12-14", "2026-12-18", "2026-12-21", "2026-12-23", "2026-12-25", "2026-12-28", "2026-12-30"]
    biweekly = ev | {"repeat": {"freq": "weekly", "every": 2}, "skip": []}
    assert [o["date"] for o in C.occurrences(biweekly, date(2026, 12, 1), date(2027, 1, 12))] == ["2026-12-14", "2026-12-28", "2027-01-11"]
    monthly = ev | {"start": "2027-01-31T09:00", "end": "2027-01-31T09:30", "repeat": {"freq": "monthly", "every": 1}, "skip": []}
    assert [o["date"] for o in C.occurrences(monthly, date(2027, 1, 1), date(2027, 5, 31))] == ["2027-01-31", "2027-03-31", "2027-05-31"]
    trip = {"id": "e_2", "start": "2026-12-20", "end": "2026-12-23", "all_day": True, "repeat": None, "skip": []}
    assert len(C.occurrences(trip, date(2026, 12, 22), date(2026, 12, 22))) == 1  # started before the range
    assert C.clean_times("2026-12-15 23:00", "01:00", False) == ("2026-12-15T23:00", "2026-12-16T01:00")
    with pytest.raises(C.CalendarError, match="after"):
        C.clean_times("2026-12-15 10:00", "2026-12-15 09:00", False)
    with pytest.raises(C.CalendarError, match="isn't a day"):
        C.clean_repeat({"freq": "weekly", "days": ["funday"]})
    text = C.ics("Mine", [o | {"calendar_title": "Rutina", "kind": "gym", "title": "Gym, legs; heavy", "location": "", "notes": ""}
                          for o in C.occurrences(ev, date(2026, 12, 14), date(2026, 12, 14))])
    assert "BEGIN:VCALENDAR" in text and "UID:e_1-2026-12-14@tpcloud" in text and "SUMMARY:Gym\\, legs\\; heavy" in text
    assert "DTSTART:2026121" in text and text.endswith("END:VCALENDAR\r\n")


def test_calendar_series_edits(brains, me):
    b = brains.get(OWNER)
    with pytest.raises(Exception, match="colour must be one of"):
        b.write(me, "me/routine/routine.md", ROUTINE.replace("purple", "beige"))
    b.write(me, "me/routine/routine.md", ROUTINE)
    b.write(me, "me/calendar.md", PERSONAL)
    assert [c["title"] for c in b.calendars(me)] == ["Personal", "Rutina"]

    gym = b.save_event(me, calendar="Rutina", changes={"title": "Gym", "kind": "gym", "start": "2026-12-14 10:00", "end": "12:00",
                                                       "checkpoint": True, "repeat": {"freq": "weekly", "days": ["mon", "tue", "wed", "thu", "fri"]}})["event"]
    study = b.save_event(me, calendar="me/routine/routine", changes={"title": "Library", "kind": "study", "start": "2026-12-14 16:00",
                                                                    "end": "20:00", "repeat": {"freq": "weekly", "days": "mon,tue,wed,thu,fri"}})["event"]
    dentist = b.save_event(me, calendar="Personal", changes={"title": "Dentist", "kind": "medical", "start": "2026-12-16 10:30",
                                                            "end": "11:15", "location": "Clínica"})["event"]
    trip = b.save_event(me, calendar="Personal", changes={"title": "Home for Christmas", "start": "2026-12-24", "end": "2026-12-26",
                                                         "all_day": True})["event"]
    assert trip["all_day"] and trip["end"] == "2026-12-26"
    with pytest.raises(Exception, match="title"):
        b.save_event(me, calendar="Personal", changes={"start": "2026-12-16 10:30"})

    v = b.calendar_view(me, "2026-12-14", 7)
    wed = v["days"]["2026-12-16"]
    assert [o["title"] for o in wed["events"]] == ["Gym", "Dentist", "Library"]
    assert wed["conflicts"] == [(f"{gym['id']}@2026-12-16", dentist["id"])]
    assert len(v["days"]["2026-12-19"]["events"]) == 0  # Saturday
    assert v["days"]["2026-12-14"]["events"][0]["checkpoint"]

    # Only Thursday's gym moves (an exam that morning).
    moved = b.save_event(me, f"{gym['id']}@2026-12-17", changes={"start": "2026-12-17 17:00"})
    assert moved["action"] == "changed occurrence" and moved["event"]["end"] == "2026-12-17T19:00"
    thu = b.calendar_view(me, "2026-12-17", 1)["days"]["2026-12-17"]
    assert [(o["title"], o["start"][11:]) for o in thu["events"]] == [("Library", "16:00"), ("Gym", "17:00")]
    assert thu["conflicts"] == []  # same calendar, one repeating: a routine choice, not a clash

    # From 2026-12-21 the library block starts at 15:00; before, it doesn't change.
    split = b.save_event(me, f"{study['id']}@2026-12-21", changes={"start": "2026-12-21 15:00"}, scope="following")
    assert split["action"] == "changed following"
    after = b.calendar_view(me, "2026-12-18", 4)["days"]
    assert [o["start"][11:] for o in after["2026-12-18"]["events"] if o["title"] == "Library"] == ["16:00"]
    assert [o["start"][11:] for o in after["2026-12-21"]["events"] if o["title"] == "Library"] == ["15:00"]
    assert b.calendar.get(OWNER, study["id"])["repeat"]["until"] == "2026-12-20"

    # Friday 18 there's no gym; from 2026-12-28 no gym at all.
    b.save_event(me, f"{gym['id']}@2026-12-18", delete=True)
    b.save_event(me, f"{gym['id']}@2026-12-28", scope="following", delete=True)
    titles = lambda d: [o["title"] for o in b.calendar_view(me, d, 1)["days"][d]["events"]]
    assert "Gym" not in titles("2026-12-18") and "Gym" in titles("2026-12-22") and "Gym" not in titles("2026-12-29")
    assert titles("2026-12-25") == ["Home for Christmas", "Gym", "Library"]  # all-day first

    # Undo the last change (the series ending) brings the gym back.
    last = b.calendar_changes(me)[0]
    b.undo_calendar_change(me, last["id"])
    assert "Gym" in titles("2026-12-29")

    # Deleting the whole series takes its changed occurrences too.
    b.save_event(me, gym["id"], delete=True)
    assert "Gym" not in titles("2026-12-17") and "Gym" not in titles("2026-12-14")

    # Due tasks show on their day.
    b.save_task(me, "Hand in P3", "x", project="projects/tpcloud", due="2026-12-16")
    assert any(t["title"] == "Hand in P3" for t in b.calendar_view(me, "2026-12-16", 1)["days"]["2026-12-16"]["due"])


def test_calendar_access(brains, me):
    b = brains.get(OWNER)
    b.write(me, "me/routine/routine.md", ROUTINE)
    b.write(me, "me/calendar.md", PERSONAL)
    ev = b.save_event(me, calendar="Personal", changes={"title": "Haircut", "start": "2026-12-15 18:00"})["event"]
    normal, _ = ai(brains, name="Normal", allow=["me/**"], write="write")
    assert [c["title"] for c in b.calendars(normal)] == ["Rutina"]  # Personal is private
    with pytest.raises(Exception, match="No event"):
        b.save_event(normal, ev["id"], changes={"title": "x"})
    reader, _ = ai(brains, name="Reader", allow=["me/**"], ceiling="private")
    assert len(b.calendar_view(reader, "2026-12-15", 1)["days"]["2026-12-15"]["events"]) == 1
    with pytest.raises(Denied):
        b.save_event(reader, calendar="Personal", changes={"title": "x", "start": "2026-12-15 10:00"})
    alfred, _ = ai(brains, name="Alfred", allow=["me/**"], ceiling="private", write="write")
    moved = b.save_event(alfred, ev["id"], calendar="Rutina")
    assert moved["calendar"]["title"] == "Rutina" and moved["event"]["by"] == "Alfred"


def test_calendar_over_mcp_rest_and_feed(client):
    owner = {"cookie": "session=ok"}
    client.put("/api/note", headers=owner, json={"path": "me/routine/routine.md", "content": ROUTINE})
    tok = client.post("/api/grants", headers=owner, json={"name": "Alfred", "allow": ["me/**"], "write": "write"}).json()["token"]

    def call(name, args):
        res = rpc(client, tok, "tools/call", {"name": name, "arguments": args}).json()["result"]
        return res, res["content"][0]["text"]

    res, out = call("save_event", {"calendar": "Rutina", "title": "Study at home", "kind": "study", "start": "2026-12-14 12:00",
                                   "end": "14:30", "repeat": {"freq": "weekly", "days": ["mon", "tue"]}, "checkpoint": True})
    assert not res["isError"] and "Created «Study at home» in Rutina" in out
    eid = out.rsplit("`", 2)[1]
    _, out = call("calendar", {"start": "2026-12-14", "days": 2})
    assert "## Mon 2026-12-14" in out and "12:00–14:30 · **Study at home** · study · Rutina · checkpoint · repeats" in out
    assert f"`{eid}@2026-12-15`" in out
    res, out = call("save_event", {"id": f"{eid}@2026-12-15", "start": "2026-12-15 13:00"})
    assert "Changed only 2026-12-15" in out
    res, out = call("save_event", {"calendar": "Nope", "title": "x", "start": "2026-12-15 10:00"})
    assert res["isError"] and "Calendars: Rutina" in out

    assert client.get("/api/calendars", headers=owner).json()[0]["count"] == 2
    week = client.get("/api/calendar", headers=owner, params={"start": "2026-12-14", "days": 7}).json()
    assert len(week["days"]["2026-12-15"]["events"]) == 1
    r = client.post("/api/calendar/events", headers=owner, json={"calendar": "Rutina", "title": "Gym", "start": "2026-12-16 10:00"})
    assert r.status_code == 200, r.text
    gid = r.json()["event"]["id"]
    assert client.patch(f"/api/calendar/events/{gid}", headers=owner, json={"title": "Gym: legs"}).json()["event"]["title"] == "Gym: legs"
    assert client.delete(f"/api/calendar/events/{gid}", headers=owner).status_code == 200
    ch = client.get("/api/calendar/changes", headers=owner).json()
    assert ch[0]["action"] == "delete"
    assert client.post(f"/api/calendar/changes/{ch[0]['id']}/undo", headers=owner).status_code == 200

    feed = client.post("/api/calendar/feeds", headers=owner, json={"name": "Miguel"}).json()
    assert feed["webcal"].startswith("webcal://") and feed["url"].endswith(".ics")
    path = "/cal/" + feed["url"].rsplit("/", 1)[1]
    r = client.get(path)  # no session: the link is the key
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/calendar")
    assert "X-WR-CALNAME:Miguel" in r.text and "SUMMARY:Gym: legs" in r.text and r.text.count("BEGIN:VEVENT") >= 3
    assert client.head(path).status_code == 200 and client.head(path).headers["content-type"].startswith("text/calendar")
    assert client.options(path).status_code == 200
    assert client.get("/cal/nope.ics").status_code == 404
    client.delete(f"/api/calendar/feeds/{feed['id']}", headers=owner)
    assert client.get(path).status_code == 404


def test_calendars_made_from_the_panel(client):
    owner = {"cookie": "session=ok"}
    r = client.post("/api/calendars", headers=owner, json={"title": "Rutina", "color": "purple"})
    assert r.status_code == 200, r.text
    assert r.json()["path"] == "me/calendars/rutina.md" and r.json()["color"] == "purple"
    p = client.post("/api/calendars", headers=owner, json={"title": "Personal", "color": "blue", "private": True}).json()
    assert p["sensitivity"] == "private"
    assert client.post("/api/calendars", headers=owner, json={"title": "rutina"}).status_code == 409
    assert client.post("/api/calendars", headers=owner, json={"title": "X", "color": "beige"}).status_code == 400
    ch = client.patch("/api/calendars", headers=owner, json={"path": p["path"], "title": "Citas", "color": "teal", "private": False}).json()
    assert ch["title"] == "Citas" and ch["color"] == "teal" and ch["sensitivity"] == "normal"
    assert [c["title"] for c in client.get("/api/calendars", headers=owner).json()] == ["Citas", "Rutina"]
    note = client.get("/api/note", headers=owner, params={"path": "me/calendars/rutina.md"}).json()
    assert note["meta"]["calendar"] == {"color": "purple"}


def test_an_ai_makes_its_calendars(client):
    owner = {"cookie": "session=ok"}
    tok = client.post("/api/grants", headers=owner, json={"name": "Alfred", "allow": ["me/**"], "ceiling": "private", "write": "write"}).json()["token"]
    reader = client.post("/api/grants", headers=owner, json={"name": "Reader", "allow": ["me/**"]}).json()["token"]

    def call(tk, name, args):
        res = rpc(client, tk, "tools/call", {"name": name, "arguments": args}).json()["result"]
        return res, res["content"][0]["text"]

    res, out = call(tok, "calendar", {})
    assert "save_calendar" in out
    res, out = call(tok, "save_calendar", {"title": "Rutina", "color": "purple"})
    assert not res["isError"] and "Created the calendar «Rutina» (`me/calendars/rutina.md`, purple)" in out
    res, out = call(tok, "save_calendar", {"title": "Personal", "color": "blue", "private": True})
    assert "private" in out
    res, out = call(tok, "save_calendar", {"title": "rutina", "color": "indigo", "rename": "Rutina diaria"})
    assert "Changed the calendar «Rutina diaria»" in out and "indigo" in out
    res, out = call(tok, "save_event", {"calendar": "Rutina diaria", "title": "Gym", "start": "2026-12-14 10:00", "end": "12:00"})
    assert not res["isError"], out
    res, out = call(reader, "save_calendar", {"title": "Mine"})
    assert res["isError"]
    assert [c["title"] for c in client.get("/api/calendars", headers=owner).json()] == ["Personal", "Rutina diaria"]


def test_custody_keeps_a_code_from_the_owner(client, monkeypatch, tmp_path):
    import os
    import app.main as main
    from app import escrow as E

    clock = [1_800_000_000.0]
    monkeypatch.setattr(E.time, "time", lambda: clock[0])
    owner = {"cookie": "session=ok"}
    assert client.post("/api/escrow", headers=owner, json={"name": "screen-time", "title": "Código de Tiempo de uso"}).status_code == 200
    link = client.post("/api/escrow/screen-time/deposit", headers=owner).json()["url"]
    path = "/escrow/d/" + link.rsplit("/", 1)[1]
    page = client.get(path)
    assert page.status_code == 200 and "Código de Tiempo de uso" in page.text
    bad = client.post(path, content="code=4821&again=4812", headers={"content-type": "application/x-www-form-urlencoded"})
    assert "No coinciden" in bad.text
    ok = client.post(path, content="code=4821&again=4821", headers={"content-type": "application/x-www-form-urlencoded"})
    assert "Guardado" in ok.text
    assert "ya se usó" in client.get(path).text.lower()

    # Plain text on the host, outside the vault, readable only by the service.
    f = main.DATA_DIR / "escrow" / OWNER / "screen-time.txt"
    assert f.read_text().strip() == "4821" and oct(os.stat(f).st_mode & 0o777) == "0o600"
    vault = main.DATA_DIR / "users" / OWNER / "vault"
    assert not any("4821" in p.read_text(errors="ignore") for p in vault.rglob("*.md"))
    # No owner endpoint gives it back.
    for url in ("/api/escrow", "/api/export", "/api/activity", "/api/tree"):
        assert "4821" not in client.get(url, headers=owner).text
    assert client.get("/api/escrow", headers=owner).json()["items"][0]["state"] == "kept"

    plain = client.post("/api/grants", headers=owner, json={"name": "Plain", "allow": ["me/**"], "write": "write"}).json()
    alfred = client.post("/api/grants", headers=owner, json={"name": "Alfred", "allow": ["me/**"], "write": "write", "custody": True}).json()

    def call(tok, args):
        res = rpc(client, tok, "tools/call", {"name": "escrow", "arguments": args}).json()["result"]
        return res["isError"], res["content"][0]["text"]

    err, out = call(plain["token"], {})
    assert err and "no custody" in out
    err, out = call(alfred["token"], {})
    assert not err and "screen-time" in out and "4821" not in out
    err, out = call(alfred["token"], {"name": "screen-time", "reason": "aburrido"})
    assert err and "at least 30" in out
    reason = "His bank app is blocked and he must confirm a transfer today; showed me the bank's SMS."
    err, out = call(alfred["token"], {"name": "screen-time", "reason": reason})
    assert not err and "Request recorded" in out and "4821" not in out
    rid = out.split("`")[1]
    err, out = call(alfred["token"], {"name": "screen-time", "reason": reason})
    assert "already waiting" in out
    err, out = call(alfred["token"], {"request": rid})
    assert err and "Not yet: 30 more minute" in out
    clock[0] += 31 * 60
    err, out = call(plain["token"], {"request": rid})
    assert err
    err, out = call(alfred["token"], {"request": rid})
    assert not err and "4821" in out and "burned" in out
    reqs = client.get("/api/escrow", headers=owner).json()
    assert reqs["items"][0]["state"] == "burned" and reqs["requests"][0]["status"] == "released" and "4821" not in str(reqs)
    err, out = call(alfred["token"], {"name": "screen-time", "reason": reason})
    assert err and "burned" in out

    # A new code from the brother; a second release the same day is refused.
    link = client.post("/api/escrow/screen-time/deposit", headers=owner).json()["url"]
    client.post("/escrow/d/" + link.rsplit("/", 1)[1], content="code=1357&again=1357", headers={"content-type": "application/x-www-form-urlencoded"})
    err, out = call(alfred["token"], {"name": "screen-time", "reason": reason})
    rid = out.split("`")[1]
    clock[0] += 31 * 60
    err, out = call(alfred["token"], {"request": rid})
    assert err and "not again today" in out and "1357" not in out
    # After a day it works; a request left too long expires.
    clock[0] += 24 * 3600
    err, out = call(alfred["token"], {"name": "screen-time", "reason": reason})
    rid = out.split("`")[1]
    clock[0] += 3 * 3600
    err, out = call(alfred["token"], {"request": rid})
    assert err and "expired" in out


# ── Grade integration (phase 3) ──

def _sample_grade_snapshot(today_date=None, generated_at="2026-12-13T18:00:00Z"):
    from datetime import date, datetime, timedelta, timezone

    d0 = today_date or date.today()
    # Local start-of-day encoded as UTC ISO-8601, exactly like Swift's JSONEncoder.
    def local_iso(d, h=0, m=0):
        return datetime(d.year, d.month, d.day, h, m).astimezone().astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    exam_day = d0 + timedelta(days=3)
    quiz_day = d0 + timedelta(days=1)
    free_day = d0 + timedelta(days=5)
    override_day = d0 + timedelta(days=7)  # same weekday as d0, next week
    apple_wd = ((d0.weekday() + 1) % 7) + 1
    free_wd = ((free_day.weekday() + 1) % 7) + 1

    return {
        "version": 1,
        "generatedAt": generated_at,
        "hasStudy": True,
        "allowsChanges": True,
        "study": {
            "name": "Ingeniería Informática",
            "institution": "UDC",
            "studyType": "Grado",
            "years": 4,
            "termsPerYear": 2,
            "termName": "Cuatrimestre",
            "yearName": "Curso",
            "usesCredits": True,
        },
        "record": {
            "average": 8.45,
            "passedCredits": 60,
            "totalCredits": 90,
            "completedCount": 10,
            "passedCount": 10,
            "totalCount": 12,
            "usesCredits": True,
            "byYear": [
                {"year": 1, "label": "1º Curso", "average": 8.45, "passedCredits": 60, "totalCredits": 60,
                 "completedCount": 10, "passedCount": 10, "totalCount": 10},
                {"year": 2, "label": "2º Curso", "average": None, "passedCredits": 0, "totalCredits": 30,
                 "completedCount": 0, "passedCount": 0, "totalCount": 2},
            ],
        },
        "courses": [
            {
                "year": 2,
                "label": "2º Curso",
                "subjects": [
                    {
                        "id": "11111111-1111-1111-1111-111111111111",
                        "name": "Algoritmos",
                        "year": 2,
                        "yearLabel": "2º Curso",
                        "term": 3,
                        "relativeTerm": 1,
                        "termLabel": "1º Cuatrimestre",
                        "ectsCredits": 6,
                        "isPerTerm": True,
                        "isSingleGrade": False,
                        "isUndecided": False,
                        "rounding": "0.1",
                        "hasHonors": False,
                        "annotations": "Bring calculator to exam.",
                        "activeSession": "ordinary",
                        "ordinary": {
                            "session": "ordinary",
                            "label": "Ordinaria",
                            "examDate": local_iso(exam_day, 9, 0),
                            "examEndDate": local_iso(exam_day, 11, 30),
                            "isNotPresented": False,
                            "worst": 2.7,
                            "best": 9.7,
                            "threshold": 5.0,
                            "status": "possible",
                            "neededAverage": 3.29,
                            "enteredCount": 1,
                            "leafCount": 2,
                            "isComplete": False,
                            "verdict": "Possible",
                            "evaluation": {
                                "kind": "group",
                                "name": "Evaluación",
                                "children": [
                                    {"kind": "grade", "name": "Control 1", "weight": 0.3, "category": "quiz",
                                     "grade": {"value": 9.0, "outOf": 10, "normalized": 9.0, "carriedOver": False, "locked": False}},
                                    {"kind": "grade", "name": "Examen final", "weight": 0.7, "isFinalExam": True,
                                     "category": "exam", "date": local_iso(exam_day, 9, 0), "minimum": "4/10"},
                                ],
                            },
                        },
                        "extraordinary": None,
                    },
                    {
                        "id": "22222222-2222-2222-2222-222222222222",
                        "name": "Sistemas Operativos",
                        "year": 2,
                        "yearLabel": "2º Curso",
                        "term": 3,
                        "relativeTerm": 1,
                        "termLabel": "1º Cuatrimestre",
                        "ectsCredits": 6,
                        "isPerTerm": True,
                        "isSingleGrade": False,
                        "isUndecided": False,
                        "rounding": "0.1",
                        "hasHonors": False,
                        "annotations": "",
                        "activeSession": "ordinary",
                        "ordinary": {
                            "session": "ordinary",
                            "label": "Ordinaria",
                            "examDate": None,
                            "examEndDate": None,
                            "isNotPresented": False,
                            "worst": 7.5,
                            "best": 7.5,
                            "threshold": 5.0,
                            "status": "guaranteed",
                            "neededAverage": None,
                            "enteredCount": 1,
                            "leafCount": 1,
                            "isComplete": True,
                            "verdict": "Passed",
                            "evaluation": {"kind": "grade", "name": "Nota", "weight": 1.0,
                                           "grade": {"value": 7.5, "outOf": 10, "normalized": 7.5, "carriedOver": False, "locked": False}},
                        },
                        "extraordinary": None,
                    },
                ],
            }
        ],
        "dates": [
            {
                "id": "11111111-1111-1111-1111-111111111111/grade.Control 2",
                "subjectID": "11111111-1111-1111-1111-111111111111",
                "subjectName": "Algoritmos",
                "year": 2,
                "termLabel": "1º Cuatrimestre",
                "title": "Control 2",
                "date": local_iso(quiz_day, 10, 0),
                "endDate": None,
                "kind": "quiz",
                "isGraded": False,
            },
            {
                "id": "11111111-1111-1111-1111-111111111111/exam.ordinary",
                "subjectID": "11111111-1111-1111-1111-111111111111",
                "subjectName": "Algoritmos",
                "year": 2,
                "termLabel": "1º Cuatrimestre",
                "title": "Examen · Ordinaria",
                "date": local_iso(exam_day, 9, 0),
                "endDate": local_iso(exam_day, 11, 30),
                "kind": "exam",
                "isGraded": False,
            },
        ],
        "activeScheduleID": "sched-1",
        "schedules": [
            {
                "id": "sched-1",
                "name": "1º Cuatrimestre",
                "startDate": local_iso(d0 - timedelta(days=10), 0, 0),
                "endDate": local_iso(d0 + timedelta(days=30), 0, 0),
                "classes": [
                    {
                        "id": "cls-1",
                        "subjectID": "11111111-1111-1111-1111-111111111111",
                        "title": "Algoritmos",
                        "label": "Teoría",
                        "weekday": apple_wd,
                        "weekdayName": "Hoy",
                        "startMinutes": 9 * 60,
                        "endMinutes": 11 * 60,
                        "timeText": "09:00 – 11:00",
                        "room": "Aula 2.1",
                        "from": None,
                        "until": None,
                    },
                    {
                        "id": "cls-free",
                        "subjectID": "22222222-2222-2222-2222-222222222222",
                        "title": "Sistemas Operativos",
                        "label": "Prácticas",
                        "weekday": free_wd,
                        "weekdayName": "Festivo",
                        "startMinutes": 12 * 60,
                        "endMinutes": 14 * 60,
                        "timeText": "12:00 – 14:00",
                        "room": "Lab 3",
                        "from": None,
                        "until": None,
                    },
                ],
                "freeDays": [
                    {"name": "Puente", "start": local_iso(free_day, 0, 0), "end": local_iso(free_day, 0, 0)},
                ],
                "overrides": [
                    {
                        "occurrenceID": f"cls-1/{override_day.isoformat()}",
                        "classTitle": "Algoritmos",
                        "day": override_day.isoformat(),
                        "isCancelled": False,
                        "start": local_iso(override_day, 15, 0),
                        "end": None,
                        "room": "Aula 4.0",
                        "note": "Moved to afternoon",
                    }
                ],
            }
        ],
        "archives": [],
    }


def _mock_grade_transport(state: dict):
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("authorization", "")
        if auth != f"Bearer {state['token']}":
            return httpx.Response(401, json={"error": "unauthorized"})
        if state.get("offline"):
            raise httpx.ConnectError("LaLiga blocked Cloudflare IP")
        if request.method == "GET" and request.url.path == "/api/snapshot":
            state["fetches"] = state.get("fetches", 0) + 1
            if request.headers.get("if-none-match") == state["etag"]:
                return httpx.Response(304)
            return httpx.Response(200, json=state["snapshot"], headers={"ETag": state["etag"]})
        if request.method == "POST" and request.url.path == "/mcp":
            body = json.loads(request.content.decode())
            params = body.get("params") or {}
            tool = params.get("name")
            args = params.get("arguments") or {}
            state.setdefault("calls", []).append((tool, args))
            if tool == "list_changes":
                return httpx.Response(200, json={
                    "jsonrpc": "2.0", "id": body.get("id", 1),
                    "result": {"content": [{"type": "text", "text": json.dumps({"changes": state.get("changes", [])})}]},
                })
            if state.get("reject_write"):
                return httpx.Response(200, json={
                    "jsonrpc": "2.0", "id": body.get("id", 1),
                    "result": {"isError": True, "content": [{"type": "text", "text": state["reject_write"]}]},
                })
            if args.get("dry_run") is True:
                return httpx.Response(200, json={
                    "jsonrpc": "2.0", "id": body.get("id", 1),
                    "result": {"content": [{"type": "text", "text": json.dumps({
                        "dryRun": True,
                        "change": f"{tool}: preview",
                        "before": {},
                        "after": {},
                        "preservedGrades": state.get("preserved_grades", []),
                        "lostGrades": state.get("lost_grades", []),
                        "warnings": [],
                    })}]},
                })
            op_id = f"op-{len(state['calls'])}"
            summary = f"{tool}: {args.get('subject') or args.get('name', '')}"
            payload = {
                "queued": True, "id": op_id, "change": summary,
                "note": "Grade applies it on next sync.",
            }
            if state.get("lost_grades"):
                payload["lostGrades"] = state["lost_grades"]
            return httpx.Response(200, json={
                "jsonrpc": "2.0", "id": body.get("id", 1),
                "result": {"content": [{"type": "text", "text": json.dumps(payload)}]},
            })
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_grade_fetch_etag_cache_and_stale_fallback(client):
    from app import main

    owner = {"cookie": "session=ok"}
    state = {"token": "grt_secret_1234567890", "etag": '"v1"', "snapshot": _sample_grade_snapshot()}
    main.brains.grade._transport = _mock_grade_transport(state)

    # Bad token on first connect is rejected and not saved.
    bad = client.put("/api/grade", headers=owner, json={"token": "grt_wrong", "url": "https://grade.test"})
    assert bad.status_code == 400 and "rejected" in bad.json()["detail"].lower()
    assert client.get("/api/grade", headers=owner).json()["configured"] is False

    # Valid token connects, fetches snapshot, never leaks raw token.
    st = client.put("/api/grade", headers=owner, json={"token": state["token"], "url": "https://grade.test"}).json()
    assert st["configured"] is True and st["study_name"] == "Ingeniería Informática"
    assert st["subjects_count"] == 2 and st["dates_count"] == 2 and st["classes_count"] == 2
    assert state["token"] not in json.dumps(st) and st["token_hint"].startswith("grt_se")

    # Sync with unchanged ETag gets 304 and stays clean.
    st2 = client.post("/api/grade/sync", headers=owner).json()
    assert st2["last_error"] is None and state["fetches"] == 2

    # LaLiga blocks Cloudflare → sync falls back to cached snapshot and records warning.
    state["offline"] = True
    st3 = client.post("/api/grade/sync", headers=owner).json()
    assert st3["study_name"] == "Ingeniería Informática" and st3["last_error"] is not None

    # Open through MCP still answers using cached snapshot with stale banner.
    tok = client.post("/api/grants", headers=owner, json={"name": "Alfred", "allow": ["**"], "grade": "read"}).json()["token"]
    res = rpc(client, tok, "tools/call", {"name": "open", "arguments": {"path": "grade:"}}).json()["result"]
    assert not res.get("isError")
    text = res["content"][0]["text"]
    assert "Ingeniería Informática" in text and "cached Grade snapshot" in text and state["token"] not in text

    # Disconnect cleans up.
    assert client.delete("/api/grade", headers=owner).status_code == 200
    assert client.get("/api/grade", headers=owner).json()["configured"] is False


def test_grade_open_search_overview_events_and_task_context(client):
    from app import main

    owner = {"cookie": "session=ok"}
    state = {"token": "grt_valid_token_9999", "etag": '"v1"', "snapshot": _sample_grade_snapshot()}
    main.brains.grade._transport = _mock_grade_transport(state)
    client.put("/api/grade", headers=owner, json={"token": state["token"], "url": "https://grade.test"})

    tok = client.post("/api/grants", headers=owner, json={"name": "Alfred", "allow": ["**"], "grade": "read"}).json()["token"]

    def call(name, args):
        res = rpc(client, tok, "tools/call", {"name": name, "arguments": args}).json()["result"]
        return res.get("isError", False), res["content"][0]["text"]

    # Overview, dates (EN + ES), schedule (EN + ES), record (EN + ES), subject (fuzzy + missing).
    err, txt = call("open", {"path": "grade:"})
    assert not err and "Ingeniería Informática" in txt and "Algoritmos · Teoría" in txt and "8.45" in txt
    err, txt = call("open", {"path": "grade:dates"})
    assert not err and "Control 2" in txt and "Examen · Ordinaria" in txt
    assert call("open", {"path": "grade:fechas"}) == (False, txt)
    err, txt = call("open", {"path": "grade:schedule"})
    assert not err and "1º Cuatrimestre" in txt and "Aula 2.1" in txt and "Puente" in txt and "Aula 4.0" in txt
    assert call("open", {"path": "grade:horario"}) == (False, txt)
    err, txt = call("open", {"path": "grade:record"})
    assert not err and "8.45" in txt and "60 / 90 ECTS" in txt and "Sistemas Operativos" in txt
    assert call("open", {"path": "grade:expediente"}) == (False, txt)
    err, txt = call("open", {"path": "grade:algorit"})
    assert not err and "# Algoritmos" in txt and "needs **3.29**" in txt and "Bring calculator" in txt and "Control 1" in txt
    err, txt = call("open", {"path": "grade:NoSuchSubject"})
    assert err and "not found" in txt and "Algoritmos" in txt

    # Search includes Grade subjects & dates.
    err, txt = call("search", {"query": "Algoritmos"})
    assert not err and "## Grade" in txt and "`grade:Algoritmos`" in txt
    err, txt = call("search", {"query": "Control", "path": "grade:"})
    assert not err and "Control 2" in txt

    # Overview, events and task_context surface Grade compactly.
    err, ov = call("overview", {})
    assert not err and "Grade:" in ov and "Algoritmos" in ov
    err, ev = call("events", {})
    assert not err and "## Grade" in ev and "Algoritmos · Teoría" in ev and "Control 2" in ev
    err, tc = call("task_context", {"task": "plan my study routine for the exam", "mode": "planning"})
    assert not err and "## Grade" in tc and "Algoritmos" in tc


def test_grade_calendar_expansion_conflicts_and_ics_feed(client):
    from datetime import date, timedelta
    from app import main

    owner = {"cookie": "session=ok"}
    d0 = date.today()
    state = {"token": "grt_cal_token_1234", "etag": '"v1"', "snapshot": _sample_grade_snapshot(d0)}
    main.brains.grade._transport = _mock_grade_transport(state)
    client.put("/api/grade", headers=owner, json={"token": state["token"], "url": "https://grade.test"})

    # Create Rutina calendar with a study block clashing with today's 09:00-11:00 Algoritmos class.
    client.post("/api/calendars", headers=owner, json={"title": "Rutina", "color": "purple"})
    client.post("/api/calendar/events", headers=owner, json={
        "calendar": "Rutina", "title": "Bloque proyectos", "kind": "study",
        "start": f"{d0.isoformat()} 09:30", "end": "10:30",
    })

    # Calendar view merges Rutina + Grade, detects conflict, respects freeDays and single-day overrides.
    v = client.get("/api/calendar", headers=owner, params={"start": d0.isoformat(), "days": 10}).json()
    cal_titles = {c["title"] for c in v["calendars"]}
    assert {"Rutina", "Grade"} <= cal_titles
    today_ev = v["days"][d0.isoformat()]
    assert any(e["title"] == "Algoritmos · Teoría" and e["virtual"] for e in today_ev["events"])
    assert len(today_ev["conflicts"]) == 1  # Bloque proyectos overlaps Algoritmos class

    # Free day has NO Sistemas Operativos class.
    free_iso = (d0 + timedelta(days=5)).isoformat()
    assert not any("Sistemas Operativos" in e["title"] for e in v["days"][free_iso]["events"])

    # Override day (+7d): Algoritmos moved to 15:00-17:00 in Aula 4.0 (duration preserved = 2h).
    ov_iso = (d0 + timedelta(days=7)).isoformat()
    ov_cls = [e for e in v["days"][ov_iso]["events"] if "Algoritmos" in e["title"]]
    assert len(ov_cls) == 1 and ov_cls[0]["start"].endswith("T15:00") and ov_cls[0]["end"].endswith("T17:00")
    assert ov_cls[0]["location"] == "Aula 4.0" and "Moved to afternoon" in ov_cls[0]["notes"]

    # Default .ics feed leaves Grade OUT (no duplicates with Grade's own Apple Calendar subscriptions).
    f_default = client.post("/api/calendar/feeds", headers=owner, json={"name": "TPCloud"}).json()
    ics_default = client.get("/cal/" + f_default["url"].rsplit("/", 1)[1]).text
    assert "Bloque proyectos" in ics_default and "Algoritmos" not in ics_default

    # Opt-in .ics feed includes Grade when `include_grade=True`.
    f_with = client.post("/api/calendar/feeds", headers=owner, json={"name": "All", "include_grade": True}).json()
    ics_with = client.get("/cal/" + f_with["url"].rsplit("/", 1)[1]).text
    assert "Bloque proyectos" in ics_with and "Algoritmos" in ics_with and "Examen" in ics_with


def test_grade_writes_calendar_editing_and_pending_overlay(client):
    from datetime import date, timedelta
    from app import main

    owner = {"cookie": "session=ok"}
    d0 = date.today()
    snap = _sample_grade_snapshot(d0, generated_at="2026-12-13T18:00:00Z")
    state = {"token": "grt_write_token_1234", "etag": '"v1"', "snapshot": snap}
    main.brains.grade._transport = _mock_grade_transport(state)
    client.put("/api/grade", headers=owner, json={"token": state["token"], "url": "https://grade.test"})

    tok = client.post("/api/grants", headers=owner, json={"name": "Alfred", "allow": ["**"], "write": "write", "grade": "write"}).json()["token"]

    def call(name, args):
        res = rpc(client, tok, "tools/call", {"name": name, "arguments": args}).json()["result"]
        return res.get("isError", False), res["content"][0]["text"]

    # 1. AI edits Grade exam date directly through `save_event` (as Miguel asked: "me cambiaron la fecha del examen").
    new_exam_day = (d0 + timedelta(days=6)).isoformat()
    err, out = call("save_event", {
        "id": "gr_d_11111111-1111-1111-1111-111111111111/exam.ordinary",
        "start": f"{new_exam_day} 10:30",
        "end": "12:30",
    })
    assert not err and "Queued in Grade" in out
    assert state["calls"][-1] == ("set_date", {
        "subject": "Algoritmos", "sitting": "ordinary",
        "date": f"{new_exam_day}T10:30", "end": f"{new_exam_day}T12:30",
    })

    # Calendar immediately reflects the moved exam (pending overlay) before Grade app syncs!
    err, cal_txt = call("calendar", {"start": d0.isoformat(), "days": 8})
    assert not err and f"## " in cal_txt and "10:30–12:30 · **Algoritmos · Examen · Ordinaria**" in cal_txt
    old_exam_day = (d0 + timedelta(days=3)).isoformat()
    v = client.get("/api/calendar", headers=owner, params={"start": d0.isoformat(), "days": 8}).json()
    assert not any("Examen" in e["title"] for e in v["days"][old_exam_day]["events"])
    assert any("Examen" in e["title"] and e["start"].endswith("T10:30") for e in v["days"][new_exam_day]["events"])

    # 2. AI cancels today's class via `save_event` (scope='this', delete=True) → disappears from today's calendar immediately.
    err, out = call("save_event", {"id": f"gr_c_cls-1@{d0.isoformat()}", "delete": True, "scope": "this"})
    assert not err and "Queued in Grade" in out
    assert state["calls"][-1] == ("change_class", {"subject": "Algoritmos", "date": d0.isoformat(), "cancelled": True})
    v2 = client.get("/api/calendar", headers=owner, params={"start": d0.isoformat(), "days": 2}).json()
    assert not any(e["title"] == "Algoritmos · Teoría" for e in v2["days"][d0.isoformat()]["events"])

    # 3. `grade_change` tool forwards set_grade and list_changes.
    err, out = call("grade_change", {"action": "set_grade", "params": {"subject": "Algoritmos", "item": "Control 2", "value": 8.5}})
    assert not err and "Queued in Grade" in out
    assert state["calls"][-1] == ("set_grade", {"subject": "Algoritmos", "item": "Control 2", "value": 8.5})

    # 4. REST panel PATCH on a Grade date ID containing `/` works cleanly.
    moved_again = (d0 + timedelta(days=8)).isoformat()
    r = client.patch("/api/calendar/events/gr_d_11111111-1111-1111-1111-111111111111%2Fexam.ordinary",
                     headers=owner, json={"start": f"{moved_again} 16:00", "end": "18:00"})
    assert r.status_code == 200, r.text
    assert state["calls"][-1][0] == "set_date"

    # 5. Once Grade publishes a newer snapshot, pending entries are pruned automatically.
    assert client.get("/api/grade", headers=owner).json()["pending_count"] > 0
    state["snapshot"] = _sample_grade_snapshot(d0, generated_at="2026-12-13T19:00:00Z")
    state["etag"] = '"v2"'
    st_after = client.post("/api/grade/sync", headers=owner).json()
    assert st_after["pending_count"] == 0


def test_grade_permissions_and_request_access(client):
    from datetime import date
    from app import main

    owner = {"cookie": "session=ok"}
    d0 = date.today()
    state = {"token": "grt_perm_token_5678", "etag": '"v1"', "snapshot": _sample_grade_snapshot(d0)}
    main.brains.grade._transport = _mock_grade_transport(state)
    client.put("/api/grade", headers=owner, json={"token": state["token"], "url": "https://grade.test"})

    no_grade = client.post("/api/grants", headers=owner, json={"name": "Coder", "allow": ["projects/**"], "write": "write"}).json()
    reader = client.post("/api/grants", headers=owner, json={"name": "Reader", "allow": ["**"], "grade": "read"}).json()

    def call(tok, name, args):
        res = rpc(client, tok, "tools/call", {"name": name, "arguments": args}).json()["result"]
        return res.get("isError", False), res["content"][0]["text"]

    # No Grade access: refused on open('grade:'), grade_change, and hidden from calendar/overview.
    err, txt = call(no_grade["token"], "open", {"path": "grade:"})
    assert err and "doesn't include Grade" in txt
    err, txt = call(no_grade["token"], "grade_change", {"action": "list_changes"})
    assert err and "doesn't include Grade" in txt
    err, ov = call(no_grade["token"], "overview", {})
    assert not err and "Grade:" not in ov

    # Read-only Grade access: reads fine, can list_changes, refused on writes and save_event on Grade.
    err, txt = call(reader["token"], "open", {"path": "grade:"})
    assert not err and "Algoritmos" in txt
    err, txt = call(reader["token"], "grade_change", {"action": "list_changes"})
    assert not err
    err, txt = call(reader["token"], "grade_change", {"action": "set_grade", "params": {"subject": "Algoritmos", "item": "Control 1", "value": 10}})
    assert err and "doesn't let you change Grade" in txt
    err, txt = call(reader["token"], "save_event", {"id": "gr_d_11111111-1111-1111-1111-111111111111/exam.ordinary", "start": f"{d0.isoformat()} 10:00"})
    assert err and "doesn't let you change Grade" in txt

    # AI requests Grade write access → owner approves → immediately allowed.
    err, txt = call(reader["token"], "request_access", {"what": "grade", "value": "write", "reason": "Reschedule the Algoritmos exam."})
    assert not err and "Request sent" in txt
    props = client.get("/api/proposals", headers=owner).json()
    req = next(p for p in props if p["path"] == "grade:write")
    assert client.post(f"/api/requests/{req['id']}/approve", headers=owner, json={"duration": "hour"}).status_code == 200
    err, txt = call(reader["token"], "grade_change", {"action": "set_date", "params": {"subject": "Algoritmos", "date": f"{d0.isoformat()}T11:00"}})
    assert not err and "Queued in Grade" in txt


def test_grade_set_schedule_class_bounds_and_reset_override(client):
    from datetime import date, timedelta
    from app import main

    owner = {"cookie": "session=ok"}
    d0 = date.today()
    snap = _sample_grade_snapshot(d0, generated_at="2026-12-14T08:00:00Z")
    state = {"token": "grt_sched_token_1234", "etag": '"v1"', "snapshot": snap}
    main.brains.grade._transport = _mock_grade_transport(state)
    client.put("/api/grade", headers=owner, json={"token": state["token"], "url": "https://grade.test"})

    tok = client.post("/api/grants", headers=owner, json={"name": "Alfred", "allow": ["**"], "write": "write", "grade": "write"}).json()["token"]

    def call(name, args):
        res = rpc(client, tok, "tools/call", {"name": name, "arguments": args}).json()["result"]
        return res.get("isError", False), res["content"][0]["text"]

    # 1. set_schedule narrows the end_date so next week's class (+7d) disappears immediately,
    #    and widens start_date retroactively so -21d shows the class.
    retro = d0 - timedelta(days=21)
    cut_end = d0 + timedelta(days=6)
    err, out = call("grade_change", {
        "action": "set_schedule",
        "params": {"name": "Q3", "start_date": retro.isoformat(), "end_date": cut_end.isoformat()},
    })
    assert not err and "Queued in Grade" in out
    assert state["calls"][-1] == ("set_schedule", {"name": "Q3", "start_date": retro.isoformat(), "end_date": cut_end.isoformat()})

    v_past = client.get("/api/calendar", headers=owner, params={"start": retro.isoformat(), "days": 2}).json()
    assert any("Algoritmos · Teoría" in e["title"] for e in v_past["days"][retro.isoformat()]["events"])
    next_wk = (d0 + timedelta(days=7)).isoformat()
    v_after = client.get("/api/calendar", headers=owner, params={"start": next_wk, "days": 2}).json()
    assert not any("Algoritmos · Teoría" in e["title"] for e in v_after["days"][next_wk]["events"])

    # 2. add_class with explicit from/until bounds only expands inside [from, until].
    wd_name = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"][d0.weekday()]
    err, out = call("grade_change", {
        "action": "add_class",
        "params": {
            "subject": "Sistemas Operativos", "weekday": wd_name,
            "start": "16:00", "end": "18:00", "room": "L.0.3", "type": "Laboratorio",
            "from": d0.isoformat(), "until": d0.isoformat(),
        },
    })
    assert not err and "Queued in Grade" in out
    v_now = client.get("/api/calendar", headers=owner, params={"start": d0.isoformat(), "days": 1}).json()
    assert any(e["title"] == "Sistemas Operativos · Laboratorio" and e["location"] == "L.0.3" for e in v_now["days"][d0.isoformat()]["events"])
    v_prev = client.get("/api/calendar", headers=owner, params={"start": retro.isoformat(), "days": 1}).json()
    assert not any("Sistemas Operativos · Laboratorio" in e["title"] for e in v_prev["days"][retro.isoformat()]["events"])

    # 3. change_class with reset=True clears an override optimistically.
    #    Extend end_date again so +7d (which has the Aula 4.0 override in the sample snapshot) is visible.
    err, _ = call("grade_change", {"action": "set_schedule", "params": {"end_date": (d0 + timedelta(days=14)).isoformat()}})
    assert not err
    err, _ = call("grade_change", {"action": "change_class", "params": {"subject": "Algoritmos", "date": next_wk, "reset": True}})
    assert not err
    v_reset = client.get("/api/calendar", headers=owner, params={"start": next_wk, "days": 1}).json()
    cls_reset = [e for e in v_reset["days"][next_wk]["events"] if "Algoritmos · Teoría" in e["title"]]
    assert len(cls_reset) == 1 and cls_reset[0]["start"].endswith("T09:00") and cls_reset[0]["location"] == "Aula 2.1"


def test_grade_evaluation_editing_and_dry_run(client):
    from datetime import date
    from app import main

    owner = {"cookie": "session=ok"}
    d0 = date.today()
    snap = _sample_grade_snapshot(d0, generated_at="2026-12-15T08:00:00Z")
    # Attach stable IDs and recovery rule to Algoritmos evaluation nodes.
    alg = snap["courses"][0]["subjects"][0]
    alg["ordinary"]["evaluation"] = {
        "id": "root",
        "kind": "group",
        "name": "Algoritmos",
        "combination": "weightedAverage",
        "children": [
            {
                "id": "grp-controles",
                "kind": "group",
                "name": "Controles",
                "weight": 0.4,
                "combination": "weightedAverage",
                "recovery": "Se guarda para extraordinaria (mejorable)",
                "children": [
                    {"id": "item-c1", "kind": "grade", "name": "Control 1", "weight": 0.5,
                     "grade": {"value": 7.5, "outOf": 10, "normalized": 7.5, "carriedOver": False, "locked": False}},
                    {"id": "item-c2", "kind": "grade", "name": "Control 2", "weight": 0.5,
                     "grade": {"value": 6.0, "outOf": 10, "normalized": 6.0, "carriedOver": False, "locked": False}},
                ],
            },
            {"id": "item-exam", "kind": "grade", "name": "Examen final", "weight": 0.6, "isFinalExam": True},
        ],
    }

    state = {
        "token": "grt_eval_token_1234",
        "etag": '"v1"',
        "snapshot": snap,
        "preserved_grades": [{"id": "item-c1", "from": "Control 1", "to": "Prueba 1", "value": 7.5, "outOf": 10}],
        "lost_grades": [{"id": "item-c2", "name": "Control 2", "value": 6.0, "outOf": 10}],
    }
    main.brains.grade._transport = _mock_grade_transport(state)
    client.put("/api/grade", headers=owner, json={"token": state["token"], "url": "https://grade.test"})

    tok = client.post("/api/grants", headers=owner, json={"name": "Alfred", "allow": ["**"], "write": "write", "grade": "write"}).json()["token"]

    def call(name, args):
        res = rpc(client, tok, "tools/call", {"name": name, "arguments": args}).json()["result"]
        return res.get("isError", False), res["content"][0]["text"]

    # 1. open('grade:Algoritmos') shows snapshot timestamp, stable item/group IDs, and recovery rules.
    err, txt = call("open", {"path": "grade:Algoritmos"})
    assert not err
    assert "snapshot: 2026-12-15T08:00:00Z" in txt
    assert "`grp-controles`" in txt and "`item-c1`" in txt
    assert "recovery: Se guarda para extraordinaria (mejorable)" in txt

    # 2. update_item forwards explicit None for minimum/recovery/absorbed_by so rules can be cleared.
    err, out = call("grade_change", {
        "action": "update_item",
        "params": {
            "subject": "Algoritmos",
            "item": "item-c1",
            "name": "Prueba 1",
            "minimum": None,
            "recovery": None,
            "absorbed_by": None,
        },
    })
    assert not err and "Queued in Grade" in out
    tool, forwarded = state["calls"][-1]
    assert tool == "update_item"
    assert forwarded["minimum"] is None and forwarded["recovery"] is None and forwarded["absorbed_by"] is None

    # 3. dry_run=True returns preview, does NOT queue pending, and does NOT log a write.
    pending_before = client.get("/api/grade", headers=owner).json()["pending_count"]
    err, preview = call("grade_change", {
        "action": "set_evaluation",
        "params": {
            "subject": "Algoritmos",
            "dry_run": True,
            "evaluation": {"kind": "grade", "name": "Examen único"},
        },
    })
    assert not err and "Grade preview (dry run)" in preview and '"dryRun": true' in preview and "Control 2" in preview
    assert client.get("/api/grade", headers=owner).json()["pending_count"] == pending_before

    # 4. add_item and remove_item work and report lostGrades when present.
    err, out = call("grade_change", {
        "action": "add_item",
        "params": {"subject": "Algoritmos", "parent": "grp-controles", "item": {"kind": "grade", "name": "Control 3"}, "rebalance": True},
    })
    assert not err and "Queued in Grade" in out and state["calls"][-1][0] == "add_item"

    err, out = call("grade_change", {
        "action": "remove_item",
        "params": {"subject": "Algoritmos", "item": "item-c2", "rebalance": True},
    })
    assert not err and "Queued in Grade" in out and "Lost grades: Control 2 (6.0/10)" in out
    assert state["calls"][-1][0] == "remove_item"


def _fake_store(monkeypatch, main, initial: dict[str, bytes] | None = None, dirs: set[str] | None = None):
    """In-memory Store transport supporting /api/files/list, /download and /upload."""
    import email
    import httpx
    from app import sources

    monkeypatch.setattr(sources, "STORE_SERVICE_URL", "http://store")
    monkeypatch.setattr(sources, "INTERNAL_KEY", "k")
    stored: dict[str, bytes] = dict(initial or {})
    mtimes: dict[str, float] = {k: 1000.0 for k in stored}
    extra_dirs: set[str] = set(dirs or set())
    prefix = f"users/{OWNER}"

    def _rel(store_p: str) -> str:
        if store_p == prefix:
            return ""
        if store_p.startswith(prefix + "/"):
            return store_p[len(prefix) + 1:]
        return store_p

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-tpcloud-internal-key"] == "k"
        assert request.headers["x-tpcloud-internal-user"] == OWNER
        store_p = request.url.params.get("path", "")
        rel = _rel(store_p).strip("/")

        if request.url.path == "/api/files/list":
            seen_dirs: set[str] = set()
            entries = []
            for d in extra_dirs:
                parent, _, name = d.rpartition("/")
                if parent == rel and name not in seen_dirs:
                    seen_dirs.add(name)
                    entries.append({"name": name, "type": "directory", "size": None, "modified": 1000.0})
            for p, data in stored.items():
                if rel and not p.startswith(rel + "/"):
                    continue
                rest = p[len(rel) + 1:] if rel else p
                if "/" in rest:
                    sub = rest.split("/", 1)[0]
                    if sub not in seen_dirs:
                        seen_dirs.add(sub)
                        entries.append({"name": sub, "type": "directory", "size": None, "modified": 1000.0})
                else:
                    entries.append({"name": rest, "type": "file", "size": len(data), "modified": mtimes.get(p, 1000.0)})
            return httpx.Response(200, json={"path": store_p, "entries": entries})

        if request.url.path == "/api/files/download":
            if rel not in stored:
                return httpx.Response(404, json={"detail": "Not found"})
            return httpx.Response(200, content=stored[rel])

        if request.url.path == "/api/files/upload":
            raw_ct = request.headers.get("content-type", "")
            msg = email.message_from_bytes(f"Content-Type: {raw_ct}\r\nMIME-Version: 1.0\r\n\r\n".encode() + request.content)
            uploaded = []
            mt = request.url.params.get("mtime")
            for part in msg.walk():
                fname = part.get_filename()
                if not fname:
                    continue
                payload = part.get_payload(decode=True) or b""
                dest = f"{rel}/{fname}" if rel else fname
                stored[dest] = payload
                mtimes[dest] = float(mt) if mt is not None else 2000.0
                uploaded.append(fname)
            return httpx.Response(200, json={"uploaded": uploaded})

        if request.url.path == "/api/files/mkdir":
            d = _rel(json.loads(request.content.decode())["path"]).strip("/")
            if d in extra_dirs or any(p == d or p.startswith(d + "/") for p in stored):
                return httpx.Response(400, json={"detail": "Already exists"})
            parts = d.split("/")
            for i in range(1, len(parts) + 1):
                extra_dirs.add("/".join(parts[:i]))
            return httpx.Response(200, json={"created": d})

        if request.url.path == "/api/files/rename":
            body = json.loads(request.content.decode())
            src = _rel(body["path"]).strip("/")
            new_name = body["new_name"]
            parent = src.rpartition("/")[0]
            dst = f"{parent}/{new_name}" if parent else new_name
            if dst in stored or dst in extra_dirs or any(p.startswith(dst + "/") for p in stored):
                return httpx.Response(400, json={"detail": "Already exists"})
            if src in stored:
                stored[dst] = stored.pop(src)
                mtimes[dst] = mtimes.pop(src, 1000.0)
                return httpx.Response(200, json={"renamed": src})
            moved_any = False
            for k in list(stored):
                if k.startswith(src + "/"):
                    nk = dst + k[len(src):]
                    stored[nk] = stored.pop(k)
                    mtimes[nk] = mtimes.pop(k, 1000.0)
                    moved_any = True
            for d in list(extra_dirs):
                if d == src or d.startswith(src + "/"):
                    extra_dirs.remove(d)
                    extra_dirs.add(dst + d[len(src):])
                    moved_any = True
            if not moved_any:
                return httpx.Response(404, json={"detail": "Not found"})
            return httpx.Response(200, json={"renamed": src})

        if request.url.path == "/api/files/move":
            body = json.loads(request.content.decode())
            src = _rel(body["path"]).strip("/")
            dest_dir = _rel(body["dest_dir"]).strip("/")
            name = src.rsplit("/", 1)[-1]
            dst = f"{dest_dir}/{name}" if dest_dir else name
            if dst in stored or dst in extra_dirs or any(p.startswith(dst + "/") for p in stored):
                return httpx.Response(400, json={"detail": "Item already exists at destination"})
            if src in stored:
                stored[dst] = stored.pop(src)
                mtimes[dst] = mtimes.pop(src, 1000.0)
                return httpx.Response(200, json={"moved": dst})
            moved_any = False
            for k in list(stored):
                if k.startswith(src + "/"):
                    nk = dst + k[len(src):]
                    stored[nk] = stored.pop(k)
                    mtimes[nk] = mtimes.pop(k, 1000.0)
                    moved_any = True
            for d in list(extra_dirs):
                if d == src or d.startswith(src + "/"):
                    extra_dirs.remove(d)
                    extra_dirs.add(dst + d[len(src):])
                    moved_any = True
            if not moved_any:
                return httpx.Response(404, json={"detail": "Source not found"})
            return httpx.Response(200, json={"moved": dst})

        if request.method == "DELETE" and request.url.path == "/api/files":
            if rel in stored:
                del stored[rel]
                mtimes.pop(rel, None)
                return httpx.Response(200, json={"deleted": store_p})
            removed = False
            for k in list(stored):
                if k.startswith(rel + "/"):
                    del stored[k]
                    mtimes.pop(k, None)
                    removed = True
            for d in list(extra_dirs):
                if d == rel or d.startswith(rel + "/"):
                    extra_dirs.remove(d)
                    removed = True
            if not removed:
                return httpx.Response(404, json={"detail": "Not found"})
            return httpx.Response(200, json={"deleted": store_p})

        return httpx.Response(404)

    main.brains.files.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return stored, mtimes


def test_store_upload_mcp_and_permissions(client, monkeypatch):
    import base64
    import app.main as main
    from app import sources

    owner = {"cookie": "session=ok"}
    stored, mtimes = _fake_store(monkeypatch, main, initial={"UDC/Q3/SO/existing.txt": b"old"})

    # Link UDC/Q3/SO to branch udc/so so `purpose` writes into udc/so/so.md ## Files.
    assert client.put("/api/note", headers=owner, json={
        "path": "udc/so/so.md",
        "content": "---\ntitle: Sistemas Operativos\ntype: topic\nsummary: SO course.\nsources: ['store:UDC/Q3/SO']\n---\n\n# Sistemas Operativos\n",
    }).status_code == 200

    # Read-only files grant CANNOT upload.
    ro = client.post("/api/grants", headers=owner, json={"name": "Reader", "allow": ["udc/**"], "write": "write", "files": ["UDC/**"]}).json()
    # Grant with files_write CAN upload (and implicitly read).
    wr = client.post("/api/grants", headers=owner, json={"name": "Muse", "allow": ["udc/**"], "write": "write", "files_write": ["UDC/**"]}).json()

    def call(tok, name, args):
        res = rpc(client, tok, "tools/call", {"name": name, "arguments": args}).json()["result"]
        return res.get("isError", False), "".join(c.get("text", "") for c in res["content"])

    # 1. Read-only grant is refused and pointed to request_access.
    err, txt = call(ro["token"], "upload_file", {"path": "store:UDC/Q3/SO/a.txt", "text": "hi"})
    assert err and "files_write" in txt and "request_access" in txt
    assert "UDC/Q3/SO/a.txt" not in stored

    # 2. Reader asks for files_write → owner approves → immediately allowed.
    err, txt = call(ro["token"], "request_access", {"what": "files_write", "value": "UDC/Q3/SO/**", "reason": "Upload new UDCOnline PDFs."})
    assert not err and "Request sent" in txt
    props = client.get("/api/proposals", headers=owner).json()
    req = next(p for p in props if p["path"] == "files_write:UDC/Q3/SO/**")
    assert client.post(f"/api/requests/{req['id']}/approve", headers=owner, json={"duration": "hour"}).status_code == 200
    err, txt = call(ro["token"], "upload_file", {"path": "UDC/Q3/SO/notes.txt", "text": "Tema 1"})
    assert not err and stored["UDC/Q3/SO/notes.txt"] == b"Tema 1"

    # 3. A binary from disk: an upload link (the bytes never pass through the model), with mtime and purpose.
    pdf_bytes = b"%PDF-1.4\nfake pdf bytes"
    err, txt = call(wr["token"], "upload_file", {
        "path": "store:UDC/Q3/SO/Teoria/Tema1_Procesos_Diapositivas.pdf",
        "purpose": "Diapositivas del Tema 1 (procesos)",
    })
    assert not err and "curl -fsS -T <local file> 'http://localhost/brain/files/t/tpl_" in txt and "one file" in txt
    url = _link(txt)
    r = client.put(url, params={"mtime": 1734100000.0}, content=pdf_bytes)
    assert r.status_code == 200, r.text
    assert r.json()["sha256"] == __import__("hashlib").sha256(pdf_bytes).hexdigest() and r.json()["described"]
    assert stored["UDC/Q3/SO/Teoria/Tema1_Procesos_Diapositivas.pdf"] == pdf_bytes
    assert mtimes["UDC/Q3/SO/Teoria/Tema1_Procesos_Diapositivas.pdf"] == 1734100000.0
    assert client.put(url, content=b"again").status_code == 410  # a one-file link is used once
    so_note = client.get("/api/note", headers=owner, params={"path": "udc/so/so.md"}).json()["text"]
    assert "UDC/Q3/SO/Teoria/Tema1_Procesos_Diapositivas.pdf" in so_note
    assert "Diapositivas del Tema 1 (procesos)" in so_note

    # 3b. A folder link takes a batch: multipart filenames, `?name=` for subfolders; never outside it.
    err, txt = call(wr["token"], "upload_file", {"path": "UDC/Q3/SO/Practicas/"})
    assert not err and "for f in" in txt
    url = _link(txt)
    assert client.post(url, files={"file": ("p1.pdf", b"one")}).status_code == 200
    assert client.post(url, files={"file": ("p2.pdf", b"two")}).status_code == 200
    assert client.put(url, params={"name": "sub/p3.c"}, content=b"int main(){}").status_code == 200
    assert stored["UDC/Q3/SO/Practicas/p1.pdf"] == b"one" and stored["UDC/Q3/SO/Practicas/sub/p3.c"] == b"int main(){}"
    assert client.put(url, params={"name": "../../Personal/x.pdf"}, content=b"x").status_code in (400, 403)
    assert client.put(url, content=b"no name").status_code == 400
    assert not any(k.startswith("Personal/") for k in stored)

    # 3c. A link for a file that's already there is refused up front unless overwrite.
    err, txt = call(wr["token"], "upload_file", {"path": "UDC/Q3/SO/existing.txt"})
    assert err and "overwrite" in txt

    # 4. files_write implies read (`open` works even though `files` is empty).
    err, txt = call(wr["token"], "open", {"path": "store:UDC/Q3/SO/existing.txt"})
    assert not err and "old" in txt

    # 5. Overwrite protection: default False refuses; True replaces.
    err, txt = call(wr["token"], "upload_file", {"path": "UDC/Q3/SO/existing.txt", "text": "new"})
    assert err and "already exists" in txt and stored["UDC/Q3/SO/existing.txt"] == b"old"
    err, txt = call(wr["token"], "upload_file", {"path": "UDC/Q3/SO/existing.txt", "text": "new", "overwrite": True})
    assert not err and "Replaced" in txt and stored["UDC/Q3/SO/existing.txt"] == b"new"

    # 6. Hidden paths, outside-pattern paths, traversal, dotfiles, bad base64, and size limits are blocked.
    assert client.put("/api/files/hidden", headers=owner, json={"path": "UDC/Q3/SO/Secret", "hidden": True}).status_code == 200
    err, _ = call(wr["token"], "upload_file", {"path": "UDC/Q3/SO/Secret/a.txt", "text": "nope"})
    assert err and "UDC/Q3/SO/Secret/a.txt" not in stored
    err, _ = call(wr["token"], "upload_file", {"path": "Personal/a.txt", "text": "nope"})
    assert err
    err, _ = call(wr["token"], "upload_file", {"path": "UDC/../Personal/a.txt", "text": "nope"})
    assert err
    err, _ = call(wr["token"], "upload_file", {"path": "UDC/Q3/.hidden", "text": "nope"})
    assert err
    err, txt = call(wr["token"], "upload_file", {"path": "UDC/Q3/SO//Secret/a.txt", "text": "nope"})
    assert err and not any("Secret" in k for k in stored)
    monkeypatch.setattr(main.mcp_server, "MAX_MCP_UPLOAD", 16)
    err, txt = call(wr["token"], "upload_file", {"path": "UDC/Q3/big.txt", "text": "x" * 32})
    assert err and "upload link" in txt
    assert sources.MAX_UPLOAD > 0


def test_store_upload_http_endpoint(client, monkeypatch):
    import app.main as main
    from app import sources

    owner = {"cookie": "session=ok"}
    stored, mtimes = _fake_store(monkeypatch, main, dirs={"UDC/Q3/SO/Teoria"})
    assert client.put("/api/note", headers=owner, json={
        "path": "udc/so/so.md",
        "content": "---\ntitle: Sistemas Operativos\ntype: topic\nsummary: SO course.\nsources: ['store:UDC/Q3/SO']\n---\n\n# Sistemas Operativos\n",
    }).status_code == 200

    ro = client.post("/api/grants", headers=owner, json={"name": "Reader", "allow": ["udc/**"], "files": ["UDC/**"]}).json()
    muse = client.post("/api/grants", headers=owner, json={"name": "Muse", "allow": ["udc/**"], "write": "write", "files_write": ["UDC/**"]}).json()

    # 1. No token / bad token → 401.
    r = client.post("/files/upload", params={"path": "UDC/Q3/SO/a.pdf"}, content=b"pdf")
    assert r.status_code == 401
    r = client.post("/files/upload", headers={"Authorization": "Bearer tpb_invalid"}, params={"path": "UDC/Q3/SO/a.pdf"}, content=b"pdf")
    assert r.status_code == 401

    # 2. Read-only grant → 403.
    r = client.post("/files/upload", headers={"Authorization": f"Bearer {ro['token']}"}, params={"path": "UDC/Q3/SO/a.pdf"}, content=b"pdf")
    assert r.status_code == 403

    # 3. Raw binary upload with mtime + purpose → 200, saved in Store and described in branch.
    payload = b"%PDF-1.7\n" + b"\x00\x01\x02" * 500
    r = client.post(
        "/files/upload",
        headers={"Authorization": f"Bearer {muse['token']}", "Content-Type": "application/pdf"},
        params={"path": "UDC/Q3/SO/Teoria/Tema2_Hilos_Diapositivas.pdf", "mtime": 1734200000, "purpose": "Tema 2: hilos"},
        content=payload,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body == {
        "path": "UDC/Q3/SO/Teoria/Tema2_Hilos_Diapositivas.pdf",
        "store_path": "store:UDC/Q3/SO/Teoria/Tema2_Hilos_Diapositivas.pdf",
        "size": len(payload),
        "sha256": __import__("hashlib").sha256(payload).hexdigest(),
        "overwritten": False,
        "described": True,
    }
    assert stored["UDC/Q3/SO/Teoria/Tema2_Hilos_Diapositivas.pdf"] == payload
    assert mtimes["UDC/Q3/SO/Teoria/Tema2_Hilos_Diapositivas.pdf"] == 1734200000.0
    act = client.get("/api/activity", headers=owner, params={"grant": muse["id"]}).json()
    assert any(a["action"] == "file_upload" and "store:UDC/Q3/SO/Teoria/Tema2_Hilos_Diapositivas.pdf" in a["paths"] for a in act)

    # 4. Duplicate without overwrite → 409; with overwrite=true → 200 (replaced).
    r = client.post(
        "/files/upload",
        headers={"Authorization": f"Bearer {muse['token']}"},
        params={"path": "UDC/Q3/SO/Teoria/Tema2_Hilos_Diapositivas.pdf"},
        content=b"v2",
    )
    assert r.status_code == 409
    r = client.post(
        "/files/upload",
        headers={"Authorization": f"Bearer {muse['token']}"},
        params={"path": "UDC/Q3/SO/Teoria/Tema2_Hilos_Diapositivas.pdf", "overwrite": "true"},
        content=b"v2",
    )
    assert r.status_code == 200 and r.json()["overwritten"] is True
    assert stored["UDC/Q3/SO/Teoria/Tema2_Hilos_Diapositivas.pdf"] == b"v2"

    # 5. Multipart form upload into folder path (trailing '/') appends filename.
    r = client.post(
        "/files/upload",
        headers={"Authorization": f"Bearer {muse['token']}"},
        data={"path": "UDC/Q3/SO/Practicas/", "purpose": "Enunciado P1"},
        files={"file": ("P1_Enunciado.pdf", b"%PDF-P1", "application/pdf")},
    )
    assert r.status_code == 200, r.text
    assert r.json()["path"] == "UDC/Q3/SO/Practicas/P1_Enunciado.pdf"
    assert r.json()["described"] is True
    assert stored["UDC/Q3/SO/Practicas/P1_Enunciado.pdf"] == b"%PDF-P1"

    # 6. Uploading onto an existing directory → 400.
    r = client.post(
        "/files/upload",
        headers={"Authorization": f"Bearer {muse['token']}"},
        params={"path": "UDC/Q3/SO/Teoria", "overwrite": "true"},
        content=b"nope",
    )
    assert r.status_code == 400

    # 7. Exceeding MAX_UPLOAD → 413.
    monkeypatch.setattr(main, "MAX_UPLOAD", 32)
    monkeypatch.setattr(sources, "MAX_UPLOAD", 32)
    r = client.post(
        "/files/upload",
        headers={"Authorization": f"Bearer {muse['token']}"},
        params={"path": "UDC/Q3/SO/huge.bin"},
        content=b"x" * 64,
    )
    assert r.status_code == 413


def test_store_move_and_delete_permissions(client, monkeypatch):
    import app.main as main

    owner = {"cookie": "session=ok"}
    stored, _ = _fake_store(
        monkeypatch,
        main,
        initial={
            "UDC/Q3/SO/raw.pdf": b"pdf1",
            "UDC/Q3/SO/old/a.txt": b"a",
            "UDC/Q3/SO/old/b.txt": b"b",
            "UDC/Q3/SO/kept.txt": b"keep",
            "UDC/Q3/HiddenWrap/secret.txt": b"shh",
            "Personal/private.txt": b"mine",
            "OldStuff/junk.txt": b"bye",
        },
    )
    assert client.put("/api/files/hidden", headers=owner, json={"path": "UDC/Q3/HiddenWrap/secret.txt", "hidden": True}).status_code == 200

    ro = client.post("/api/grants", headers=owner, json={"name": "Reader", "files": ["UDC/**"]}).json()
    writer = client.post("/api/grants", headers=owner, json={"name": "Organiser", "files_write": ["UDC/**"]}).json()

    def call(tok, name, args):
        res = rpc(client, tok, "tools/call", {"name": name, "arguments": args}).json()["result"]
        return res.get("isError", False), "".join(c.get("text", "") for c in res["content"])

    # 1. Read-only grant cannot move or delete.
    err, txt = call(ro["token"], "move_file", {"path": "UDC/Q3/SO/raw.pdf", "to": "UDC/Q3/SO/Teoria/Tema1.pdf"})
    assert err and "files_write" in txt
    err, txt = call(ro["token"], "delete_file", {"path": "UDC/Q3/SO/raw.pdf"})
    assert err and "files_delete" in txt

    # 2. files_write grant can move + rename into a new subfolder (auto-mkdir), and move folders,
    #    cannot overwrite an existing destination, cannot move across into Personal/, cannot touch hidden.
    err, txt = call(writer["token"], "move_file", {"path": "store:UDC/Q3/SO/raw.pdf", "to": "store:UDC/Q3/SO/Teoria/Tema1.pdf"})
    assert not err and "Moved file" in txt
    assert "UDC/Q3/SO/raw.pdf" not in stored and stored["UDC/Q3/SO/Teoria/Tema1.pdf"] == b"pdf1"

    err, txt = call(writer["token"], "move_file", {"path": "UDC/Q3/SO/Teoria/Tema1.pdf", "to": "UDC/Q3/SO/Teoria/Tema1_Procesos.pdf"})
    assert not err and stored["UDC/Q3/SO/Teoria/Tema1_Procesos.pdf"] == b"pdf1"

    err, txt = call(writer["token"], "move_file", {"path": "UDC/Q3/SO/Teoria/Tema1_Procesos.pdf", "to": "UDC/Q3/SO/kept.txt"})
    assert err and "already exists" in txt

    err, _ = call(writer["token"], "move_file", {"path": "UDC/Q3/SO/kept.txt", "to": "Personal/kept.txt"})
    assert err
    err, _ = call(writer["token"], "move_file", {"path": "UDC/Q3/HiddenWrap", "to": "UDC/Q3/RenamedWrap"})
    assert err and "UDC/Q3/HiddenWrap/secret.txt" in stored

    # 3. files_write alone STILL cannot delete.
    err, txt = call(writer["token"], "delete_file", {"path": "UDC/Q3/SO/old"})
    assert err and "files_delete" in txt and "request_access" in txt

    # 4. Ask for temporary files_delete on UDC/** → approve for 1 hour → can delete files & folders inside UDC/,
    #    but NOT UDC itself, NOT Personal/, and NOT HiddenWrap (which contains a hidden file).
    err, txt = call(writer["token"], "request_access", {
        "what": "files_delete", "value": "UDC/**", "reason": "Clean up old UDC folders while reorganising.",
    })
    assert not err and "Request sent" in txt
    props = client.get("/api/proposals", headers=owner).json()
    req = next(p for p in props if p["path"] == "files_delete:UDC/**")
    assert client.post(f"/api/requests/{req['id']}/approve", headers=owner, json={"duration": "hour"}).status_code == 200

    err, txt = call(writer["token"], "delete_file", {"path": "store:UDC/Q3/SO/old"})
    assert not err and "Deleted folder" in txt
    assert "UDC/Q3/SO/old/a.txt" not in stored and "UDC/Q3/SO/old/b.txt" not in stored

    err, txt = call(writer["token"], "delete_file", {"path": "UDC/Q3/SO/kept.txt"})
    assert not err and "Deleted file" in txt and "UDC/Q3/SO/kept.txt" not in stored

    # Cannot delete the UDC root folder itself (UDC/** only matches inside UDC/), Personal/, or ancestor of hidden file.
    err, _ = call(writer["token"], "delete_file", {"path": "UDC"})
    assert err
    err, _ = call(writer["token"], "delete_file", {"path": "Personal/private.txt"})
    assert err and "Personal/private.txt" in stored
    err, _ = call(writer["token"], "delete_file", {"path": "UDC/Q3/HiddenWrap"})
    assert err and "UDC/Q3/HiddenWrap/secret.txt" in stored

    # 5. Revoking the temporary elevation immediately blocks delete_file again!
    elevs = client.get(f"/api/grants/{writer['id']}/elevations", headers=owner).json()
    assert len(elevs) == 1
    assert client.delete(f"/api/elevations/{elevs[0]['id']}", headers=owner).status_code == 200
    err, _ = call(writer["token"], "delete_file", {"path": "UDC/Q3/SO/Teoria/Tema1_Procesos.pdf"})
    assert err and "UDC/Q3/SO/Teoria/Tema1_Procesos.pdf" in stored

    # 6. Granting files_delete: ['**'] via PATCH allows deleting a top-level folder (OldStuff), then revoking blocks it.
    assert client.patch(f"/api/grants/{writer['id']}", headers=owner, json={"files_delete": ["**"]}).status_code == 200
    err, txt = call(writer["token"], "delete_file", {"path": "OldStuff"})
    assert not err and "OldStuff/junk.txt" not in stored
    err, _ = call(writer["token"], "delete_file", {"path": "photos/2026/a.jpg"})
    assert err
    assert client.patch(f"/api/grants/{writer['id']}", headers=owner, json={"files_delete": []}).status_code == 200
    err, _ = call(writer["token"], "delete_file", {"path": "Personal/private.txt"})
    assert err

    # Audit log recorded both moves and deletes.
    act = client.get("/api/activity", headers=owner, params={"grant": writer["id"]}).json()
    actions = {a["action"] for a in act}
    assert {"file_move", "file_delete"} <= actions


def _link(text: str) -> str:
    """The transfer link's path on the test app (served at the root here, at /brain behind the gateway)."""
    m = re.search(r"/brain(/files/t/tpl_[A-Za-z0-9_-]+)", text)
    assert m, text
    return m.group(1)


def test_store_download_links_and_permissions(client, monkeypatch):
    import hashlib
    import io
    import zipfile
    import app.main as main

    owner = {"cookie": "session=ok"}
    pdf_bytes = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n" + bytes(range(256)) * 4 + b"\n%%EOF\n"
    expected_sha = hashlib.sha256(pdf_bytes).hexdigest()
    _fake_store(
        monkeypatch,
        main,
        initial={
            "UDC/Q3/DS/EffectiveJava_Ch4.pdf": pdf_bytes,
            "UDC/Q3/SO/Teoria/Tema1.pdf": b"%PDF-1.4\nso",
            "UDC/Q3/SO/Secret/private.pdf": b"shh",
            "Personal/bank.pdf": b"secret-bank-data",
            "Brain/udc/so/diagram.png": b"\x89PNG\r\n\x1a\nfake",
            "shared/family.pdf": b"everyone's",
        },
        dirs={"UDC/Q3/SO/Teoria"},
    )
    assert client.put("/api/note", headers=owner, json={
        "path": "udc/so/so.md",
        "content": "---\ntitle: Sistemas Operativos\ntype: topic\nsummary: SO course.\nsources: ['store:UDC/Q3/SO']\n---\n\n# Sistemas Operativos\n",
    }).status_code == 200
    assert client.put("/api/files/hidden", headers=owner, json={"path": "UDC/Q3/SO/Secret", "hidden": True}).status_code == 200

    ro = client.post("/api/grants", headers=owner, json={"name": "Reader", "files": ["UDC/**"]}).json()
    branch_only = client.post("/api/grants", headers=owner, json={"name": "StudyBot", "allow": ["udc/**"]}).json()
    wr = client.post("/api/grants", headers=owner, json={"name": "Muse", "files_write": ["UDC/**"]}).json()
    everything = client.post("/api/grants", headers=owner, json={"name": "All", "files": ["**"]}).json()

    def call(tok, name, args):
        res = rpc(client, tok, "tools/call", {"name": name, "arguments": args}).json()["result"]
        return res.get("isError", False), "".join(c.get("text", "") for c in res["content"])

    # 1. A link, never the bytes: the answer is small whatever the file's size, and curl-ready.
    err, txt = call(ro["token"], "download_file", {"path": "store:UDC/Q3/DS/EffectiveJava_Ch4.pdf"})
    assert not err, txt
    assert "curl -fsSL -o 'EffectiveJava_Ch4.pdf' 'http://localhost/brain/files/t/tpl_" in txt and len(txt) < 600
    url = _link(txt)
    for _ in range(2):  # usable again until it expires (curl retries)
        r = client.get(url)
        assert r.status_code == 200 and r.content == pdf_bytes
        assert r.headers["x-sha256"] == expected_sha and r.headers["content-type"] == "application/pdf"

    # 2. Without `store:`, and with files_write (which implies read); branch folders too.
    err, txt = call(wr["token"], "download_file", {"path": "UDC/Q3/SO/Teoria/Tema1.pdf"})
    assert not err and client.get(_link(txt)).content == b"%PDF-1.4\nso"
    err, txt = call(branch_only["token"], "download_file", {"path": "store:Brain/udc/so/diagram.png"})
    assert not err and client.get(_link(txt)).content == b"\x89PNG\r\n\x1a\nfake"
    err, txt = call(branch_only["token"], "download_file", {"path": "store:UDC/Q3/DS/EffectiveJava_Ch4.pdf"})
    assert err and "can't see" in txt

    # 3. A folder comes as a zip of what the access may read (never the hidden folder), with SHA256SUMS.
    err, txt = call(branch_only["token"], "download_file", {"path": "store:UDC/Q3/SO"})
    assert not err and "zip" in txt and "-o 'SO.zip'" in txt
    r = client.get(_link(txt))
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert sorted(z.namelist()) == ["SO/SHA256SUMS", "SO/Teoria/Tema1.pdf"]
    assert z.read("SO/Teoria/Tema1.pdf") == b"%PDF-1.4\nso"
    assert hashlib.sha256(b"%PDF-1.4\nso").hexdigest() in z.read("SO/SHA256SUMS").decode()

    # 4. Refused: outside the grant, hidden (also spelled with //), traversal, dotfiles, photos, shared, missing.
    for bad in ("Personal/bank.pdf", "UDC/Q3/SO/Secret/private.pdf", "UDC/Q3/SO//Secret/private.pdf",
                "UDC/../Personal/bank.pdf", "UDC/Q3/.hidden", "photos/2026/a.jpg", "UDC/Q3/SO/missing.pdf"):
        err, txt = call(ro["token"], "download_file", {"path": bad})
        assert err and "tpl_" not in txt, (bad, txt)
    err, txt = call(everything["token"], "download_file", {"path": "shared/family.pdf"})
    assert err and "tpl_" not in txt  # `**` is the owner's own Store, never the folder every account shares

    # 5. Links die: a bad token, a revoked grant, an expired link.
    assert client.get("/files/t/tpl_nope").status_code == 404
    err, txt = call(ro["token"], "download_file", {"path": "UDC/Q3/DS/EffectiveJava_Ch4.pdf"})
    live = _link(txt)
    with main.brains.grants.lock:
        main.brains.grants.db.execute("update transfer_links set expires = 0")
        main.brains.grants.db.commit()
    assert client.get(live).status_code == 410
    err, txt = call(wr["token"], "download_file", {"path": "UDC/Q3/DS/EffectiveJava_Ch4.pdf"})
    live = _link(txt)
    assert client.delete(f"/api/grants/{wr['id']}", headers=owner).status_code in (200, 204)
    assert client.get(live).status_code == 403

    # 6. The audit log has the link and the download.
    act = client.get("/api/activity", headers=owner, params={"grant": ro["id"]}).json()
    assert any(a["action"] == "file_link" for a in act)
    assert any(a["action"] == "file_download" and "store:UDC/Q3/DS/EffectiveJava_Ch4.pdf" in a["paths"] for a in act)


def test_store_download_http_endpoint(client, monkeypatch):
    import hashlib
    import app.main as main
    from app import sources

    owner = {"cookie": "session=ok"}
    pdf_bytes = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n" + b"\x00\xff\x10\x20" * 512
    expected_sha = hashlib.sha256(pdf_bytes).hexdigest()
    boundary_ok = b"X" * 32
    boundary_over = b"Y" * 33
    stored, _ = _fake_store(
        monkeypatch,
        main,
        initial={
            "UDC/Q3/DS/Tema1_Introducción.pdf": pdf_bytes,
            "UDC/Q3/SO/Secret/hidden.pdf": b"nope",
            "UDC/Q3/exact.bin": boundary_ok,
            "UDC/Q3/over.bin": boundary_over,
            "Personal/private.pdf": b"mine",
        },
        dirs={"UDC/Q3/DS"},
    )
    assert client.put("/api/files/hidden", headers=owner, json={"path": "UDC/Q3/SO/Secret", "hidden": True}).status_code == 200

    ro = client.post("/api/grants", headers=owner, json={"name": "Reader", "files": ["UDC/**"]}).json()

    # 1. No token / bad token / owner session cookie without grant token → 401.
    assert client.get("/files/download", params={"path": "UDC/Q3/DS/Tema1_Introducción.pdf"}).status_code == 401
    assert client.get("/files/download", headers={"Authorization": "Bearer tpb_invalid"},
                      params={"path": "UDC/Q3/DS/Tema1_Introducción.pdf"}).status_code == 401
    assert client.get("/files/download", headers=owner,
                      params={"path": "UDC/Q3/DS/Tema1_Introducción.pdf"}).status_code == 401

    # 2. Outside granted folders and hidden files → 403.
    auth = {"Authorization": f"Bearer {ro['token']}"}
    assert client.get("/files/download", headers=auth, params={"path": "Personal/private.pdf"}).status_code == 403
    assert client.get("/files/download", headers=auth, params={"path": "UDC/Q3/SO/Secret/hidden.pdf"}).status_code == 403

    # 3. Invalid paths, directory, and missing file → 400 / 404.
    assert client.get("/files/download", headers=auth, params={"path": "UDC/../Personal/private.pdf"}).status_code == 400
    assert client.get("/files/download", headers=auth, params={"path": "UDC/Q3/.hidden"}).status_code == 400
    assert client.get("/files/download", headers=auth, params={"path": "UDC/Q3/DS"}).status_code == 400
    assert client.get("/files/download", headers=auth, params={"path": "UDC/Q3/DS/missing.pdf"}).status_code == 404

    # 4. Valid PDF download (including non-ASCII filename & `store:` prefix) → 200, byte-identical + headers + audit.
    r = client.get("/files/download", headers=auth, params={"path": "store:UDC/Q3/DS/Tema1_Introducción.pdf"})
    assert r.status_code == 200, r.text
    assert r.content == pdf_bytes
    assert hashlib.sha256(r.content).hexdigest() == expected_sha
    assert r.headers["x-sha256"] == expected_sha
    assert r.headers["content-type"].startswith("application/pdf")
    assert "filename*=UTF-8''Tema1_Introducci%C3%B3n.pdf" in r.headers["content-disposition"]
    assert r.headers["cache-control"] == "no-store"
    act = client.get("/api/activity", headers=owner, params={"grant": ro["id"]}).json()
    assert any(a["action"] == "file_download" and "store:UDC/Q3/DS/Tema1_Introducción.pdf" in a["paths"] for a in act)

    # 5. Size limit tested at the exact boundary: == MAX_DOWNLOAD → 200; +1 → 413.
    monkeypatch.setattr(main, "MAX_DOWNLOAD", 32)
    monkeypatch.setattr(sources, "MAX_DOWNLOAD", 32)
    r_ok = client.get("/files/download", headers=auth, params={"path": "UDC/Q3/exact.bin"})
    assert r_ok.status_code == 200 and r_ok.content == boundary_ok
    r_over = client.get("/files/download", headers=auth, params={"path": "UDC/Q3/over.bin"})
    assert r_over.status_code == 413

    # 6. Streaming overflow guard: even if Store listing reports size=None, streaming > MAX_DOWNLOAD → 413.
    orig_entry = main.brains.files._entry

    async def _entry_no_size(owner_, clean_):
        entry = await orig_entry(owner_, clean_)
        return {**entry, "size": None} if entry else None

    monkeypatch.setattr(main.brains.files, "_entry", _entry_no_size)
    r_stream_over = client.get("/files/download", headers=auth, params={"path": "UDC/Q3/over.bin"})
    assert r_stream_over.status_code == 413


def test_store_list_http_endpoint(client, monkeypatch):
    import app.main as main

    owner = {"cookie": "session=ok"}
    _fake_store(
        monkeypatch,
        main,
        initial={
            "UDC/Q3/DS/Teoria/Tema1.pdf": b"%PDF t1",
            "UDC/Q3/DS/Teoria/Tema6_Patrones.pdf": b"%PDF t6",
            "UDC/Q3/DS/Ejercicios/E11.java": b"class E11 {}",
            "UDC/Q3/DS/Secret/hidden.pdf": b"nope",
            "UDC/Q3/SO/p1.pdf": b"so",
            "Personal/private.pdf": b"mine",
        },
    )
    assert client.put("/api/files/hidden", headers=owner, json={"path": "UDC/Q3/DS/Secret", "hidden": True}).status_code == 200
    ro = client.post("/api/grants", headers=owner, json={"name": "Reader", "files": ["UDC/**"]}).json()
    auth = {"Authorization": f"Bearer {ro['token']}"}

    # No / bad token → 401; outside the grant → 403; nothing given or traversal → 400; missing → 404.
    assert client.get("/files/list", params={"path": "UDC/Q3/DS"}).status_code == 401
    assert client.get("/files/list", headers=owner, params={"path": "UDC/Q3/DS"}).status_code == 401
    assert client.get("/files/list", headers=auth, params={"path": "Personal"}).status_code == 403
    assert client.get("/files/list", headers=auth, params={"path": ""}).status_code == 400
    assert client.get("/files/list", headers=auth, params={"path": "UDC/../Personal"}).status_code == 400
    assert client.get("/files/list", headers=auth, params={"path": "UDC/Q3/Nope"}).status_code == 404

    # A folder: every file below it, recursively, with its path inside the folder; hidden ones left out.
    r = client.get("/files/list", headers=auth, params={"path": "store:UDC/Q3/DS/"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["type"] == "folder" and body["path"] == "UDC/Q3/DS" and not body["truncated"]
    rels = sorted(f["rel"] for f in body["files"])
    assert rels == ["Ejercicios/E11.java", "Teoria/Tema1.pdf", "Teoria/Tema6_Patrones.pdf"]
    assert all(f["path"] == "UDC/Q3/DS/" + f["rel"] for f in body["files"])
    assert next(f for f in body["files"] if f["rel"] == "Teoria/Tema1.pdf")["size"] == len(b"%PDF t1")

    # A single file.
    r = client.get("/files/list", headers=auth, params={"path": "UDC/Q3/SO/p1.pdf"})
    assert r.status_code == 200 and r.json()["type"] == "file"
    assert r.json()["files"] == [{"path": "UDC/Q3/SO/p1.pdf", "rel": "p1.pdf", "size": 2, "modified": r.json()["files"][0]["modified"]}]
    assert client.get("/files/list", headers=auth, params={"path": "UDC/Q3/DS/Secret/hidden.pdf"}).status_code == 403


def test_move_never_shows_a_note_the_ai_cant_see(brains, me):
    """Moving onto an existing path used to answer with that note's text, secret ones included."""
    b = seed(brains, me)
    a, _ = ai(brains, write="write")
    for target in ("projects/tpcloud/keys.md", "me/health.md"):
        with pytest.raises((Conflict, Denied)) as e:
            b.move(a, "projects/tpcloud/store.md", target)
        assert "1234" not in str(e.value) and "Allergic" not in str(e.value)
        assert getattr(e.value, "current", None) is None
    assert b.vault.read("projects/tpcloud/store.md") is not None


def test_store_paths_are_compared_in_one_spelling(brains):
    """`a//b`, `.` and `..` reach the same file in Store, so they must never slip past a hidden folder."""
    b = brains.get(OWNER)
    a, _ = ai(brains, files=["UDC/**"], files_write=["UDC/**"], files_delete=["UDC/**"])
    b.hidden.set(OWNER, "UDC/Q3/private", True)
    for spelled in ("UDC/Q3/private/x.pdf", "UDC/Q3//private/x.pdf", "UDC//Q3/private/x.pdf", "UDC/Q3/./private/x.pdf",
                    "UDC/Q3/z/../private/x.pdf", "store:UDC/Q3//private/x.pdf"):
        assert not b.file_allowed(a, spelled), spelled
        assert not b.file_write_allowed(a, spelled), spelled
        assert not b.file_delete_allowed(a, spelled), spelled
    assert b.file_allowed(a, "UDC/Q3/public/x.pdf") and b.file_allowed(a, "store:UDC/Q3/public/x.pdf")


def test_shared_and_photos_need_a_pattern_that_names_them(brains):
    b = brains.get(OWNER)
    everything, _ = ai(brains, files=["**"], files_write=["*"], files_delete=["**"])
    for path in ("shared/family.pdf", "shared", "photos/2026/a.jpg"):
        assert not b.file_allowed(everything, path)
        assert not b.file_write_allowed(everything, path) and not b.file_delete_allowed(everything, path)
    assert b.file_allowed(everything, "UDC/x.pdf")
    named, _ = ai(brains, files=["shared/Viajes/**"])
    assert b.file_allowed(named, "shared/Viajes/plan.pdf") and not b.file_allowed(named, "shared/other.pdf")


def test_each_access_lists_only_the_tools_it_can_use(client):
    owner = {"cookie": "session=ok"}

    def names(body):
        g = client.post("/api/grants", headers=owner, json=body).json()
        return g["token"], {t["name"] for t in rpc(client, g["token"], "tools/list").json()["result"]["tools"]}

    tok, reader = names({"name": "Reader", "allow": ["udc/**"], "write": "none"})
    assert reader == {"task_context", "changes_since", "events", "open", "search", "download_file", "tasks",
                      "monitors", "logs", "calendar", "request_access"}
    _, full = names({"name": "Full", "allow": ["**"], "write": "write", "files_write": ["UDC/**"], "files_delete": ["UDC/**"],
                     "albums": ["Comida"], "custody": True, "grade": "write"})
    assert {"upload_file", "move_file", "delete_file", "photos", "add_to_album", "escrow", "grade_change",
            "request_action"} <= full
    assert not full & {"overview", "host_status", "video_frames"}
    # A hidden tool still answers, and refuses on its own when the access lacks it.
    res = rpc(client, tok, "tools/call", {"name": "escrow", "arguments": {}}).json()["result"]
    assert res["isError"] and "custody" in res["content"][0]["text"]
    res = rpc(client, tok, "tools/call", {"name": "overview", "arguments": {}}).json()["result"]
    assert not res.get("isError") and "## Manual" in res["content"][0]["text"]
    res = rpc(client, tok, "tools/call", {"name": "task_context", "arguments": {}}).json()["result"]
    assert not res.get("isError") and "## Manual" in res["content"][0]["text"]


def test_one_grant_lookup_per_call(client, monkeypatch):
    import app.main as main

    owner = {"cookie": "session=ok"}
    g = client.post("/api/grants", headers=owner, json={"name": "C", "allow": ["projects/**"]}).json()
    calls = []
    real = main.brains.grants.by_token
    monkeypatch.setattr(main.brains.grants, "by_token", lambda t: calls.append(t) or real(t))
    res = rpc(client, g["token"], "tools/call", {"name": "tasks", "arguments": {}}).json()["result"]
    assert not res.get("isError") and len(calls) == 1


def test_events_keep_host_and_backups_to_tpcloud_accesses(client, monkeypatch):
    import app.main as main

    owner = {"cookie": "session=ok"}
    monkeypatch.setattr(main.host, "read_backup_status", lambda: {"ok": False, "detail": "disk gone", "dirs": ["/b"]})

    async def status():
        return {"host": {"version": "0.9.18"}, "services": {}, "backup": None}

    monkeypatch.setattr(main.host, "compact_status", status)
    outsider = client.post("/api/grants", headers=owner, json={"name": "Study", "allow": ["udc/**"]}).json()
    res = rpc(client, outsider["token"], "tools/call", {"name": "events", "arguments": {}}).json()["result"]
    assert "disk gone" not in res["content"][0]["text"] and "Host" not in res["content"][0]["text"]
    insider = client.post("/api/grants", headers=owner, json={"name": "Ops", "allow": ["projects/**"]}).json()
    res = rpc(client, insider["token"], "tools/call", {"name": "events", "arguments": {}}).json()["result"]
    assert "disk gone" in res["content"][0]["text"] and "TPCloud Host Status" in res["content"][0]["text"]


def test_cli_upload_request(client, monkeypatch):
    """What `tpcloud brain upload` sends: multipart with the full Store path and overwrite as form fields;
    it checks the answer's sha256 against its own."""
    import hashlib
    import app.main as main

    owner = {"cookie": "session=ok"}
    stored, _ = _fake_store(monkeypatch, main, initial={"UDC/Q3/SO/a.pdf": b"old"})
    cli = client.post("/api/grants", headers=owner, json={"name": "Mac", "files_write": ["UDC/**"]}).json()
    auth = {"Authorization": f"Bearer {cli['token']}"}
    for overwrite, code in (("false", 409), ("true", 200)):
        r = client.post("/files/upload", headers=auth, data={"path": "UDC/Q3/SO/a.pdf", "overwrite": overwrite},
                        files={"file": ("a.pdf", b"new bytes", "application/octet-stream")})
        assert r.status_code == code, r.text
    assert r.json()["sha256"] == hashlib.sha256(b"new bytes").hexdigest() and stored["UDC/Q3/SO/a.pdf"] == b"new bytes"
    r = client.post("/files/upload", headers=auth, data={"path": "UDC/Q3/SO/Deep/Er/b.c", "overwrite": "false"},
                    files={"file": ("b.c", b"int x;", "application/octet-stream")})
    assert r.status_code == 200 and stored["UDC/Q3/SO/Deep/Er/b.c"] == b"int x;"


def test_save_task_updates_only_what_it_is_given(client):
    """`save_task(path, state='done')` used to rebuild the task: body, priority, project and due date
    gone. With a path it now changes only the fields given, and needs neither title nor version."""
    owner = {"cookie": "session=ok"}
    g = client.post("/api/grants", headers=owner, json={"name": "C", "allow": ["**"], "write": "write"}).json()

    def call(name, args):
        res = rpc(client, g["token"], "tools/call", {"name": name, "arguments": args}).json()["result"]
        return res.get("isError", False), "".join(c.get("text", "") for c in res["content"])

    err, txt = call("save_task", {"title": "Ship P3", "body": "Long plan with steps A B C.", "project": "udc/so",
                                  "priority": "urgent", "due": "2026-12-20", "check": "P3 shows as sent"})
    assert not err, txt
    path = re.search(r"`(tasks/[^`]+)`", txt).group(1)
    err, txt = call("save_task", {"path": path, "state": "done"})
    assert not err, txt
    text = client.get("/api/note", headers=owner, params={"path": path}).json()["text"]
    meta = N.parse(path, text).meta
    assert "Long plan with steps A B C." in text
    assert meta["state"] == "done" and meta["priority"] == "urgent" and meta["due"] == "2026-12-20"
    assert meta["project"] == "udc/so" and meta["check"] == "P3 shows as sent" and meta.get("closed")
    err, txt = call("save_task", {"path": path, "due": ""})
    assert not err and "due" not in N.parse(path, client.get("/api/note", headers=owner, params={"path": path}).json()["text"]).meta
    err, txt = call("save_task", {"path": "tasks/nope.md", "state": "done"})
    assert err and "needs a `title`" in txt


def test_edit_forgives_spacing_and_points_at_the_closest_line(brains, me):
    b = seed(brains, me)
    w, _ = ai(brains, write="write")
    b.write(me, "projects/tpcloud/plan.md", "---\ntitle: Plan\n---\n\nFirst we build the gateway and\nthen the store, slowly.\n")
    b.edit(w, "projects/tpcloud/plan.md", "build the gateway and then the store,", "build the gateway, then the store,")
    assert "build the gateway, then the store, slowly." in b.vault.read("projects/tpcloud/plan.md")
    with pytest.raises(Exception) as e:
        b.edit(w, "projects/tpcloud/plan.md", "then the shop, slowly.", "x")
    assert "closest line" in str(e.value) and "then the store" in str(e.value)


def test_errors_say_what_to_do_next(client, monkeypatch):
    import app.main as main

    owner = {"cookie": "session=ok"}
    _fake_store(monkeypatch, main, initial={"UDC/Q3/a.pdf": b"x"})
    g = client.post("/api/grants", headers=owner, json={"name": "C", "allow": ["projects/**"], "write": "write",
                                                        "files": ["UDC/**"]}).json()

    def call(name, args):
        res = rpc(client, g["token"], "tools/call", {"name": name, "arguments": args}).json()["result"]
        return res.get("isError", False), "".join(c.get("text", "") for c in res["content"])

    err, txt = call("edit", {"note": "manual/manual.md", "old": "Manual", "new": "x"})
    assert err and "request_access(what='system'" in txt and txt.count("request_access") == 1
    err, txt = call("delete", {"note": "store:UDC/Q3/a.pdf"})
    assert err and "delete_file" in txt
    err, txt = call("open", {"path": "store:"})
    assert not err and "`store:UDC/`" in txt
    err, txt = call("open", {"path": "UDC/Q3/a.pdf"})
    assert err and "store:UDC/Q3/a.pdf" in txt
    err, txt = call("open", {"path": "repo:udc-alg/x"})
    assert err and "You can't read any repo" in txt


def test_a_folder_grant_covers_the_folder_itself(brains):
    """`X/**` lets an AI delete or move the folder X, not only what's in it (found live: it could empty
    `Brain/inbox/mcp-livetest/` but not delete it), and never a sibling that only shares the prefix."""
    assert matches("Brain/inbox/t", ["Brain/inbox/t/**"]) and matches("Brain/inbox/t/a/b", ["Brain/inbox/t/**"])
    assert not matches("Brain/inbox/tx", ["Brain/inbox/t/**"]) and not matches("Brain/inbox", ["Brain/inbox/t/**"])
    b = brains.get(OWNER)
    a, _ = ai(brains, files_delete=["Brain/inbox/t/**"])
    assert b.file_delete_allowed(a, "Brain/inbox/t") and not b.file_delete_allowed(a, "Brain/inbox")


def test_lasting_access_needs_a_recent_sign_in(client):
    """A stolen session alone can't give an AI a grant or a token that outlives it (step-up)."""
    stale = {"cookie": "session=ok", "x-test-stale": "1"}
    r = client.post("/api/grants", headers=stale, json={"name": "x", "branches": ["**"]})
    assert r.status_code == 403 and r.json()["detail"] == "reauth_required"
    fresh = {"cookie": "session=ok"}
    g = client.post("/api/grants", headers=fresh, json={"name": "x", "branches": ["**"]})
    assert g.status_code == 200, g.text
    gid = g.json()["grant"]["id"] if "grant" in g.json() else g.json()["id"]
    assert client.post(f"/api/grants/{gid}/tokens", headers=stale).status_code == 403
    # Reading and revoking stay with the plain session.
    assert client.get("/api/grants", headers=stale).status_code == 200
    assert client.delete(f"/api/grants/{gid}", headers=stale).status_code == 200


def test_a_home_route_token_never_opens_the_brain(client):
    assert client.get("/api/tree", headers={"cookie": "session=ok", "x-test-home": "1"}).status_code == 401
    assert client.get("/api/tree", headers={"cookie": "session=ok"}).status_code == 200


def test_a_repo_cant_point_into_brains_own_data(client, tmp_path):
    """Every account's vault lives under the same folder, read by the same system user: a "local
    repo" there would let one account read another's brain."""
    owner = {"cookie": "session=ok"}
    vault_like = tmp_path / "data" / "users" / "someone@example.com" / "vault"
    r = client.post("/api/sources/repos", headers=owner, json={"name": "x/y", "url": str(vault_like)})
    assert r.status_code in (400, 422), r.text
    r = client.post("/api/sources/repos", headers=owner, json={"name": "x/z", "url": str(tmp_path / "data" / ".." / "data")})
    assert r.status_code in (400, 422), r.text


def test_pass2_brain_security_invariants(client, tmp_path):
    """Regression tests for second-pass findings B-R1 through B-R7."""
    import app.main as main
    from app.calendar import clean_times, CalendarError
    from app.grade import GradeError

    fresh = {"cookie": "session=ok"}
    stale = {"cookie": "session=ok", "x-test-stale": "1"}

    # B-R3: lasting-access endpoints require recent_owner
    assert client.post("/api/shares", headers=stale, json={"branch": "", "title": "all"}).status_code == 403
    assert client.post("/api/calendar/feeds", headers=stale, json={"name": "f", "calendars": ["*"]}).status_code == 403
    assert client.put("/api/grade", headers=stale, json={"token": "grt_x", "url": "https://grade.test"}).status_code == 403
    assert client.post("/api/import", headers=stale, content=b"not-a-bundle").status_code == 403

    # B-R2: Grade rejects http://, loopback, internal single-label hosts, and fragments
    for bad_url in (
        "http://grade.test",
        "https://127.0.0.1:8000",
        "https://home-api:8000",
        "https://grade.test/path#frag",
        "https://user:pass@grade.test",
    ):
        r = client.put("/api/grade", headers=fresh, json={"token": "grt_x", "url": bad_url})
        assert r.status_code == 400, (bad_url, r.status_code, r.text)

    # B-R7: CSRF middleware blocks cross-site/same-site writes on /api/*
    for hdr in ({"Origin": "https://evil.example.com"}, {"Sec-Fetch-Site": "same-site"}):
        assert client.post("/api/grants", headers={**fresh, **hdr}, json={"name": "x"}).status_code == 403

    # B-R7: request_action requires projects/tpcloud/** grant
    narrow = client.post("/api/grants", headers=fresh, json={"name": "Narrow", "allow": ["udc/**"], "write": "none"}).json()
    res = rpc(client, narrow["token"], "tools/call", {
        "name": "request_action",
        "arguments": {"action": "backup", "reason": "test"},
    }).json()["result"]
    assert res.get("isError") is True

    # B-R4: deleted secret note is never leaked via changes_since
    head_before = main.brains.get(OWNER).vault.head()
    client.put("/api/note", headers=fresh, json={
        "path": "projects/tpcloud/ultra-secret.md",
        "content": "---\ntitle: Ultra Secret\ntype: note\nsensitivity: secret\nsummary: Shh.\n---\n\nTop secret.\n",
    })
    client.delete("/api/note", headers=fresh, params={"path": "projects/tpcloud/ultra-secret.md"})
    all_ai = client.post("/api/grants", headers=fresh, json={"name": "All", "allow": ["**"], "write": "write"}).json()
    cs = rpc(client, all_ai["token"], "tools/call", {
        "name": "changes_since",
        "arguments": {"since": head_before, "branch": "projects/tpcloud"},
    }).json()["result"]
    assert "ultra-secret.md" not in cs["content"][0]["text"]

    # B-R5: case-insensitive RESERVED_STORE check
    from app.access import Access, Grant
    from app.sources import clean_store_file_path, SourceError
    grant_obj = Grant(id="g", owner=OWNER, name="WF", files=["**"])
    acc = Access(owner=OWNER, grant=grant_obj)
    assert not acc.can_file("Photos/2026/a.jpg")
    assert not acc.can_file("Shared/doc.pdf")
    try:
        clean_store_file_path("Photos/2026/a.jpg")
        assert False, "Photos/ must be rejected case-insensitively"
    except SourceError:
        pass

    # B-R7: all_day span capped to prevent OverflowError DoS
    try:
        clean_times("0001-01-01", "9999-12-31", all_day=True)
        assert False, "extreme all_day span must be refused"
    except CalendarError:
        pass

    # B-R7: local repo with `.git` file (gitdir pointer) refused
    fake_repo = tmp_path / "gitdir-escape"
    fake_repo.mkdir()
    (fake_repo / ".git").write_text(f"gitdir: {tmp_path}/data/users/victim/vault/.git\n")
    assert client.post("/api/sources/repos", headers=fresh, json={"name": "x/esc", "url": str(fake_repo)}).status_code == 400

    # B-R1: importing a git bundle containing a symlink is refused before replacing the vault
    import subprocess
    evil = tmp_path / "evil-bundle-src"
    evil.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=evil, check=True)
    subprocess.run(["git", "config", "user.email", "a@b.c"], cwd=evil, check=True)
    subprocess.run(["git", "config", "user.name", "A"], cwd=evil, check=True)
    (evil / "leak.md").symlink_to("/etc/passwd")
    subprocess.run(["git", "add", "leak.md"], cwd=evil, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "symlink"], cwd=evil, check=True)
    bundle = tmp_path / "evil.bundle"
    subprocess.run(["git", "bundle", "create", str(bundle), "--all"], cwd=evil, check=True)
    imp = client.post("/api/import", headers=fresh, content=bundle.read_bytes())
    assert imp.status_code == 400, (imp.status_code, imp.text)
    assert not (main.brains.get(OWNER).vault.root / "leak.md").exists()


def test_external_modules_answer_ais(client, monkeypatch, tmp_path):
    import httpx
    from app import modules, owners

    owner = {"cookie": "session=ok"}
    seen, admin = [], {"is_admin": True}

    def answer(request):
        if "/internal/accounts/" in str(request.url):
            # Auth tells only TPCloud's own services, by the key the supervisor gives them.
            assert request.headers.get("x-tpcloud-internal-key") == owners.INTERNAL["X-TPCloud-Internal-Key"]
            return httpx.Response(200, json={"exists": True, "id": 7, **admin})
        seen.append(request)
        if request.method == "GET":
            return httpx.Response(200, json={"guide": "# Cram\n- `read`"})
        body = json.loads(request.content)
        if body["action"] == "read":
            return httpx.Response(200, json={"text": f"note {body['args']['doc']}"})
        if body["action"] == "write":
            return httpx.Response(200, json={"text": "Saved.", "changed": "write DS/Notes/T1"})
        return httpx.Response(400, json={"detail": "No such action: read or write."})

    real = httpx.AsyncClient
    monkeypatch.setattr(modules.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(answer), **kw))

    async def yes(_):
        return True

    monkeypatch.setattr(owners, "exists", yes)
    g = client.post("/api/grants", headers=owner, json={"name": "Claude ñ", "allow": ["projects/**"], "write": "write"}).json()

    def names():
        return {t["name"] for t in rpc(client, g["token"], "tools/list").json()["result"]["tools"]}

    def call(name, args):
        res = rpc(client, g["token"], "tools/call", {"name": name, "arguments": args}).json()["result"]
        return bool(res.get("isError")), "".join(c.get("text", "") for c in res["content"])

    # No module that answers AIs: the tool isn't there.
    assert "module" not in names() and client.get("/api/modules", headers=owner).json() == []
    file = tmp_path / "module-mcp.json"
    file.write_text(json.dumps({"cram": {"title": "TPCram", "description": "Study notes", "icon": "pages", "tint": "blue", "admin": True,
                                         "url": "http://127.0.0.1:8500/mcp", "key": "sekret"}}))
    monkeypatch.setenv("TPCLOUD_MODULE_MCP_FILE", str(file))
    assert "module" in names()
    assert "sekret" not in client.get("/api/modules", headers=owner).text

    # Listed, but not usable until the owner says so.
    err, text = call("module", {})
    assert not err and "TPCram" in text and "request_access(what='module', value='cram')" in text
    err, text = call("module", {"name": "cram"})
    assert err and "request_access" in text and not seen
    err, text = call("request_access", {"what": "module", "value": "nope", "reason": "x"})
    assert err and "cram" in text
    assert not call("request_access", {"what": "module", "value": "cram", "reason": "To fix a note"})[0]
    pid = client.get("/api/proposals", headers=owner).json()[0]["id"]
    assert client.post(f"/api/requests/{pid}/approve", headers=owner, json={"duration": "forever"}).status_code == 200

    assert call("module", {"name": "cram"}) == (False, "# Cram\n- `read`")
    assert call("module", {"name": "cram", "action": "read", "args": {"doc": "DS/Notes/T1"}}) == (False, "note DS/Notes/T1")
    h = seen[-1].headers
    assert (h["x-tpcloud-module-key"], h["x-tpcloud-user"], h["x-tpcloud-user-id"], h["x-tpcloud-admin"]) == ("sekret", OWNER, "7", "1")
    err, text = call("module", {"name": "cram", "action": "nope"})
    assert err and "No such action: read or write." in text
    assert not call("module", {"name": "cram", "action": "write"})[0]
    log = client.get("/api/activity", headers=owner).json()
    assert [a["detail"] for a in log if a["action"] == "module_change"] == ["write DS/Notes/T1"]

    # An admin's module stays an admin's, whatever the grant says.
    admin["is_admin"] = False
    before = len(seen)
    err, text = call("module", {"name": "cram"})
    assert err and "admins" in text and len(seen) == before
    # Taken away, it stops at once.
    client.patch(f"/api/grants/{g['id']}", headers=owner, json={"modules": []})
    assert call("module", {"name": "cram"})[0]


def test_the_audit_keeps_the_address_the_gateway_saw(client):
    # The gateway sets X-Real-IP from the address it trusts; the first X-Forwarded-For entry is
    # whatever the client sent before the tunnel appended to it.
    import app.main as main
    owner = {"cookie": "session=ok"}
    client.put("/api/note", headers=owner, json={"path": "projects/ip/ip.md", "content": "---\ntitle: IP\n---\n\nx\n"})
    token = client.post("/api/grants", headers=owner, json={"name": "IP", "allow": ["projects/**"]}).json()["token"]
    r = client.post("/mcp", headers={"authorization": f"Bearer {token}", "accept": "application/json, text/event-stream",
                                     "content-type": "application/json", "x-real-ip": "203.0.113.7",
                                     "x-forwarded-for": "6.6.6.6, 203.0.113.7"},
                    json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                          "params": {"name": "open", "arguments": {"path": "projects/ip/ip.md"}}})
    assert r.status_code == 200, r.text
    ips = {a["ip"] for a in main.brains.grants.activity(OWNER) if a["action"] == "read"}
    assert ips == {"203.0.113.7"}, ips
    assert main.client_ip(type("R", (), {"headers": {"x-forwarded-for": "6.6.6.6"}})()) is None


def test_public_routes_refuse_big_bodies(client):
    # Anyone on the Internet reaches these before any check: a body is read whole, so it's capped.
    big = b"code=" + b"1" * 200_000
    for path in ("/escrow/d/nope", "/oauth/token", "/oauth/revoke", "/oauth/register"):
        r = client.post(path, content=big, headers={"content-type": "application/x-www-form-urlencoded"})
        assert r.status_code == 413, (path, r.status_code)

        def chunks():
            for _ in range(50):
                yield b"1" * 10_000
        r = client.post(path, content=chunks(), headers={"content-type": "application/x-www-form-urlencoded"})
        assert r.status_code == 413, (path, "chunked", r.status_code)
    assert client.post("/oauth/revoke", data={"token": "nope"}).status_code == 200


def test_unused_oauth_registrations_dont_pile_up(client, monkeypatch):
    import sys, time, urllib.parse
    main = sys.modules["app.main"]
    oauth_mod = sys.modules["app.oauth"]
    cb = {"redirect_uris": ["https://claude.ai/api/mcp/auth_callback"], "client_name": "Claude"}
    used = client.post("/oauth/register", json=cb).json()["client_id"]
    idle = client.post("/oauth/register", json=cb).json()["client_id"]
    # The owner says yes to the first one.
    _, challenge = _pkce()
    q = {"response_type": "code", "client_id": used, "redirect_uri": cb["redirect_uris"][0],
         "code_challenge": challenge, "code_challenge_method": "S256"}
    owner = {"cookie": "session=ok"}
    r = client.get("/oauth/authorize", params=q, headers=owner, follow_redirects=False)
    rid = urllib.parse.parse_qs(urllib.parse.urlsplit(r.headers["location"]).query)["r"][0]
    assert client.post(f"/api/oauth/requests/{rid}/approve", headers=owner, json={"allow": ["projects/**"]}).status_code == 200
    db = main.oauth.db
    db.execute("update oauth_clients set created = ? where client_id in (?, ?)", (time.time() - 2 * 86400, used, idle))
    db.commit()
    assert client.post("/oauth/register", json=cb).status_code == 201
    ids = {r[0] for r in db.execute("select client_id from oauth_clients")}
    assert used in ids and idle not in ids
    # And only so many wait at once.
    monkeypatch.setattr(oauth_mod, "UNUSED_CLIENTS_MAX", 2)
    assert client.post("/oauth/register", json=cb).status_code == 201
    assert client.post("/oauth/register", json=cb).status_code == 429


def test_an_event_title_never_adds_lines_to_the_feed():
    from app import calendar as C
    o = {"occ": "e_9-2026-12-14", "all_day": True, "start": "2026-12-14", "end": "2026-12-14", "kind": "event",
         "calendar_title": "Mine", "location": "", "notes": "", "title": "Lunch\rATTACH:https://evil.example/x\x0bEND:VEVENT"}
    text = C.ics("Mine", [o])
    lines = text.split("\r\n")
    assert not any(l.startswith("ATTACH") for l in lines)
    assert "\r" not in text.replace("\r\n", "") and "\x0b" not in text
    assert [l for l in lines if l == "END:VEVENT"] == ["END:VEVENT"]


def test_an_app_that_only_calls_itself_claude_is_not_shown_as_claude(client):
    """A18: anyone may register an app named «Claude»; unless it goes back to Claude's own address
    (or to this computer, as CLIs do) the consent warns and its grant isn't labelled as Claude."""
    import urllib.parse
    owner = {"cookie": "session=ok"}

    def ask(name, uri):
        cid = client.post("/oauth/register", json={"client_name": name, "redirect_uris": [uri]}).json()["client_id"]
        _, challenge = _pkce()
        q = {"response_type": "code", "client_id": cid, "redirect_uri": uri,
             "code_challenge": challenge, "code_challenge_method": "S256"}
        r = client.get("/oauth/authorize", params=q, headers=owner, follow_redirects=False)
        rid = urllib.parse.parse_qs(urllib.parse.urlsplit(r.headers["location"]).query)["r"][0]
        return rid, client.get(f"/api/oauth/requests/{rid}", headers=owner).json()

    rid, fake = ask("Claude", "https://claude.evil.example/api/mcp/auth_callback")
    assert fake["kind"] == "other" and fake["claims"] == "claude"
    client.post(f"/api/oauth/requests/{rid}/approve", headers=owner, json={"allow": ["projects/**"], "write": "none"})
    grant = next(g for g in client.get("/api/grants", headers=owner).json() if g["client"] and g["client"]["name"] == "Claude")
    assert grant["kind"] == "other"

    for name, uri, kind in (("Claude", "https://claude.ai/api/mcp/auth_callback", "claude"),
                            ("Claude Code", "http://localhost:43123/callback", "claude"),
                            ("ChatGPT", "https://chatgpt.com/connector_platform_oauth_redirect", "chatgpt"),
                            ("Cursor", "cursor://anysphere.cursor-retrieval/oauth/callback", "cursor"),
                            ("My script", "https://example.org/cb", "other")):
        _, real = ask(name, uri)
        assert real["kind"] == kind and not real.get("claims"), (name, real)


FUZZ_SECRET = "me/diary.md"
FUZZ_VARIANTS = [
    "me/diary.md", "/me/diary.md", " me/diary.md", "me/diary.md ", "me\\diary.md", "/me\\diary.md",
    "me//diary.md", "./me/diary.md", "me/./diary.md", "projects/../me/diary.md", "inbox/../me/diary.md",
    "ME/diary.md", "Me/Diary.md", "me/diary.MD", "me/diary", "me/diary.md/", "//me/diary.md",
    "me/diary.md\x00", "me/diary.md\n", "\tme/diary.md", "me%2Fdiary.md", "me/diary%2Emd",
    "ｍe/diary.md", "me／diary.md", "me/diary​.md", "​me/diary.md", "me/./././diary.md",
    "repo:me/diary.md", "store:me/diary.md", "projects/x/../../me/diary.md", "me/diary.md#x",
    "me/diary.md?x", "me/diary", "diary", "Diary", "me", "me/", "me/**", "*", "**",
]


def test_no_spelling_of_a_denied_note_reaches_it(client):
    """Every spelling of a note an AI isn't allowed (leading slash or space, backslashes, dot segments,
    another case, Unicode lookalikes…) is refused like the note itself."""
    owner = {"cookie": "session=ok"}
    assert client.put("/api/note", headers=owner, json={
        "path": FUZZ_SECRET, "content": "---\ntitle: Diary\n---\n\nthe-secret-words\n"}).status_code == 200
    token = client.post("/api/grants", headers=owner, json={
        "name": "Fuzz", "allow": ["**"], "deny": ["me/**"], "write": "write", "deletes": ["**"]}).json()["token"]

    def call(name, args):
        res = rpc(client, token, "tools/call", {"name": name, "arguments": args}).json()["result"]
        return res, "".join(c.get("text", "") for c in res["content"])

    for v in FUZZ_VARIANTS:
        for tool, args in (("open", {"path": v}), ("search", {"query": "the-secret-words"})):
            _, text = call(tool, args)
            assert "the-secret-words" not in text, (tool, repr(v))
        call("write", {"path": v, "content": "---\ntitle: Diary\n---\n\noverwritten\n"})
        call("delete", {"note": v})
    text = client.get("/api/note", headers=owner, params={"path": FUZZ_SECRET}).json()["text"]
    assert "the-secret-words" in text and "overwritten" not in text
