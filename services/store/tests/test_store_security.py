"""Store's security properties (projects/tpcloud/security-audit-2026-12 in the brain)."""

import uuid

from conftest import FILES, as_user


def _user() -> str:
    email = f"u-{uuid.uuid4().hex[:8]}@example.com"
    (FILES / "users" / email).mkdir(parents=True)
    return email


# ── S1: nobody moves, renames or deletes the folders that hold everyone's things ──

def test_shared_folder_cant_be_taken_into_ones_own(client):
    me = _user()
    (FILES / "shared" / f"report-{me}.txt").write_text("everyone's")
    r = client.post("/api/files/move", json={"path": "shared", "dest_dir": f"users/{me}"}, headers=as_user(me))
    assert r.status_code == 403
    assert (FILES / "shared" / f"report-{me}.txt").exists()


def test_protected_roots_cant_be_renamed_or_deleted(client):
    me = _user()
    for path in ("shared", f"users/{me}"):
        assert client.post("/api/files/rename", json={"path": path, "new_name": "x"}, headers=as_user(me)).status_code == 403, path
        assert client.delete("/api/files", params={"path": path}, headers=as_user(me)).status_code == 403, path
    assert (FILES / "users" / me).is_dir() and (FILES / "shared").is_dir()


def test_things_inside_can_still_be_moved(client):
    me = _user()
    (FILES / "users" / me / "a").mkdir()
    r = client.post("/api/files/move", json={"path": f"users/{me}/a", "dest_dir": "shared"}, headers=as_user(me))
    assert r.status_code == 200, r.text


# ── S1 for links: an editable link changes what's inside, never the shared folder itself ──

def test_editable_link_cant_delete_or_rename_its_own_folder(client):
    me = _user()
    folder = FILES / "users" / me / "Trip"
    folder.mkdir()
    (folder / "photo.jpg").write_bytes(b"x")
    token = client.post("/api/shares", json={"location": "external", "path": f"users/{me}/Trip", "editable": True}, headers=as_user(me)).json()["token"]
    assert client.delete(f"/api/share/{token}/files", params={"path": ""}).status_code == 403
    assert client.post(f"/api/share/{token}/files/rename", json={"path": "", "new_name": "Gone"}).status_code == 403
    assert folder.is_dir()
    assert client.delete(f"/api/share/{token}/files", params={"path": "photo.jpg"}).status_code == 200


# ── S3: a new password signs out whoever got in with the old one ──

def test_changing_a_link_password_drops_its_sessions(client):
    me = _user()
    (FILES / "users" / me / "Doc").mkdir()
    token = client.post("/api/shares", json={"location": "external", "path": f"users/{me}/Doc", "password": "old-password"}, headers=as_user(me)).json()["token"]
    session = client.post(f"/api/share/{token}/auth", json={"password": "old-password"}).json()["session_token"]
    assert client.get(f"/api/share/{token}/files/list", headers={"X-Share-Session": session}).status_code == 200
    client.patch(f"/api/shares/{token}", json={"password": "new-password"}, headers=as_user(me))
    assert client.get(f"/api/share/{token}/files/list", headers={"X-Share-Session": session}).status_code == 401


# ── S4: an upload is its owner's, and a chunk is never bigger than it says ──

def test_another_account_cant_add_to_my_upload(client):
    me, other = _user(), _user()
    upload_id = uuid.uuid4().hex
    q = dict(upload_id=upload_id, total_chunks=2, chunk_size=4, filename="f.bin", file_size=8)
    assert client.post("/api/files/upload-chunk", params={**q, "chunk_index": 0, "path": f"users/{me}"}, content=b"aaaa", headers=as_user(me)).status_code == 200
    r = client.post("/api/files/upload-chunk", params={**q, "chunk_index": 1, "path": f"users/{other}"}, content=b"bbbb", headers=as_user(other))
    assert r.status_code == 409


def test_a_chunk_bigger_than_declared_is_refused(client):
    me = _user()
    q = dict(upload_id=uuid.uuid4().hex, total_chunks=1, chunk_index=0, chunk_size=4, filename="f.bin", file_size=4, path=f"users/{me}")
    assert client.post("/api/files/upload-chunk", params=q, content=b"x" * 5000, headers=as_user(me)).status_code == 413
    assert client.post("/api/files/upload-chunk", params={**q, "chunk_size": 1024 ** 3}, content=b"x", headers=as_user(me)).status_code == 400


# ── The basics stay right ──

def test_other_users_folders_stay_out_of_reach(client):
    me, other = _user(), _user()
    for path in (f"users/{other}", f"users/{me}/../{other}", "users", ""):
        assert client.get("/api/files/list", params={"path": path}, headers=as_user(me)).status_code in (400, 403), path
