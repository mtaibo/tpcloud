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


# ── S-R1: photos traversal cannot delete or steal another user's files ──

def test_photos_traversal_cannot_delete_other_users_file(client):
    me, victim = _user(), _user()
    (FILES / "photos" / me).mkdir(parents=True)
    secret = FILES / "users" / victim / "secret.pdf"
    secret.write_bytes(b"victim secret data")
    r = client.post(
        "/api/photos",
        json={
            "path": f"photos/{me}/../../users/{victim}/secret.pdf",
            "location": "external",
            "checksum": "deadbeef",
            "source_asset_id": "asset-1",
            "original_filename": "secret.pdf",
            "file_size": 18,
            "mime_type": "application/pdf",
        },
        headers=as_user(me),
    )
    assert r.status_code == 403
    assert secret.exists(), "victim's file must never be unlinked via photo traversal"


# ── S-R2: symlinks cannot escape into another user's folder or be rmtree'd ──

def test_symlink_in_shared_cannot_escape_to_other_user(client):
    me, victim = _user(), _user()
    victim_dir = FILES / "users" / victim / "private"
    victim_dir.mkdir()
    (victim_dir / "note.txt").write_text("top secret")
    link = FILES / "shared" / f"escape-{me}"
    link.symlink_to(victim_dir)
    assert client.get("/api/files/list", params={"path": f"shared/escape-{me}"}, headers=as_user(me)).status_code == 403
    # Deleting the symlink unlinks only the symlink, never the victim's directory.
    assert client.delete("/api/files", params={"path": f"shared/escape-{me}"}, headers=as_user(me)).status_code == 200
    assert not link.is_symlink()
    assert (victim_dir / "note.txt").exists()


# ── S-R3: duplicate and compress cannot escape protected roots ──

def test_duplicate_and_compress_refuse_protected_roots(client):
    me = _user()
    for path in ("shared", f"users/{me}"):
        assert client.post("/api/files/duplicate", json={"path": path}, headers=as_user(me)).status_code == 403
        assert client.post("/api/files/compress", json={"path": path}, headers=as_user(me)).status_code == 403


# ── S-R7: CSRF middleware & GET /list never creates arbitrary nested dirs ──

def test_store_refuses_cross_site_writes(client):
    me = _user()
    for headers in (
        {"Origin": "https://evil.example.com"},
        {"Sec-Fetch-Site": "same-site"},
        {"Sec-Fetch-Site": "cross-site"},
    ):
        r = client.post("/api/files/mkdir", json={"path": f"users/{me}/x"}, headers={**as_user(me), **headers})
        assert r.status_code == 403, headers


def test_list_does_not_create_arbitrary_nested_directories(client):
    me = _user()
    nested = FILES / "users" / me / "ghost" / "dir"
    r = client.get("/api/files/list", params={"path": f"users/{me}/ghost/dir"}, headers=as_user(me))
    assert r.status_code == 404
    assert not nested.exists()


# ── S-R8: share password >72 bytes never 500s & copy into self refused ──

def test_share_password_over_72_bytes_returns_clean_errors(client):
    me = _user()
    (FILES / "users" / me / "F").mkdir()
    huge = "x" * 100
    assert client.post("/api/shares", json={"location": "external", "path": f"users/{me}/F", "password": huge}, headers=as_user(me)).status_code == 400
    token = client.post("/api/shares", json={"location": "external", "path": f"users/{me}/F", "password": "good"}, headers=as_user(me)).json()["token"]
    assert client.post(f"/api/share/{token}/auth", json={"password": huge}).status_code == 401


def test_copy_into_self_is_refused(client):
    me = _user()
    (FILES / "users" / me / "a" / "sub").mkdir(parents=True)
    r = client.post("/api/files/copy", json={"path": f"users/{me}/a", "dest_dir": f"users/{me}/a/sub"}, headers=as_user(me))
    assert r.status_code == 400


def test_creating_or_widening_share_requires_recent_auth(client):
    me = _user()
    (FILES / "users" / me / "Doc").mkdir()
    stale = {**as_user(me), "X-Test-Stale": "1"}
    r = client.post("/api/shares", json={"location": "external", "path": f"users/{me}/Doc"}, headers=stale)
    assert r.status_code == 403 and r.json()["detail"] == "reauth_required"
    created = client.post(
        "/api/shares",
        json={"location": "external", "path": f"users/{me}/Doc", "password": "secret"},
        headers=as_user(me),
    )
    assert created.status_code == 200
    token = created.json()["token"]
    assert client.patch(f"/api/shares/{token}", json={"editable": True}, headers=stale).status_code == 403
    assert client.patch(f"/api/shares/{token}", json={"clear_password": True}, headers=stale).status_code == 403
    assert client.patch(f"/api/shares/{token}", json={"editable": False}, headers=stale).status_code == 200
    assert client.delete(f"/api/shares/{token}", headers=stale).status_code == 200



# ── A5: a link with no password can't be made to mint file tokens without end ──

def test_opening_the_same_file_again_reuses_its_token(client):
    me = "minter@example.com"
    (FILES / "users" / me / "Open").mkdir(parents=True, exist_ok=True)
    (FILES / "users" / me / "Open" / "a.txt").write_text("a")
    token = client.post("/api/shares", json={"location": "external", "path": f"users/{me}/Open"}, headers=as_user(me)).json()["token"]
    got = {client.post(f"/api/share/{token}/files/token", json={"path": "a.txt"}).json()["token"] for _ in range(20)}
    assert len(got) == 1
    assert client.get(f"/api/open/{got.pop()}").status_code == 200


# ── A6: a thumbnail's size can't be varied to fill the disk with copies of the same picture ──

def test_thumbnail_sizes_come_in_a_few_steps():
    from app.media import thumb_size
    assert {thumb_size(s) for s in range(-5, 2000)} == {80, 160, 240, 320, 400}
    assert [thumb_size(s) for s in (160, 240, 320)] == [160, 240, 320]


# ── A10: a link's password check, reached by anyone, reads its JSON body whole: it's capped ──

def test_a_big_body_is_refused_before_it_is_read(client):
    me = _user()
    (FILES / "users" / me / "Big").mkdir()
    token = client.post("/api/shares", json={"location": "external", "path": f"users/{me}/Big", "password": "pw"}, headers=as_user(me)).json()["token"]
    big = b'{"password": "' + b"a" * 2_000_000 + b'"}'
    assert client.post(f"/api/share/{token}/auth", content=big, headers={"content-type": "application/json"}).status_code == 413

    def chunks():
        for _ in range(300):
            yield b"a" * 10_000
    assert client.post(f"/api/share/{token}/auth", content=chunks(), headers={"content-type": "application/json"}).status_code == 413


def test_importing_a_folder_never_follows_its_links(client):
    me, other = _user(), _user()
    secret = FILES / "users" / other / "private.jpg"
    secret.write_bytes(b"\xff\xd8\xff\xe0 not mine")
    folder = FILES / "users" / me / "trip"
    folder.mkdir()
    (folder / "stolen.jpg").symlink_to(secret)
    r = client.post("/api/photos/import", json={"path": f"users/{me}/trip"}, headers=as_user(me))
    assert r.status_code == 200, r.text
    assert r.json()["added"] == 0
    assert not list((FILES / "photos").glob(f"{me}/**/*.jpg"))


def test_bulk_thumbnails_answer_any_list_of_ids(client):
    me = _user()
    r = client.post("/api/photos/thumbnails", json={"ids": [-1, 2**40, 7]}, headers=as_user(me))
    assert r.status_code == 200, r.text


def _locked_link(client, me, name="Locked"):
    (FILES / "users" / me / name).mkdir()
    return client.post("/api/shares", json={"location": "external", "path": f"users/{me}/{name}", "password": "right-password"},
                       headers=as_user(me)).json()["token"]


def test_thirty_link_password_guesses_at_once_get_three_checks(client, monkeypatch):
    """A20/A22: guesses sent all at once get three bcrypt checks between them, then the link locks."""
    import threading
    from app.routes import share_access
    share_access._password_failures.clear()
    me = _user()
    token = _locked_link(client, me)
    checks = []
    real = share_access.bcrypt.checkpw

    class CountingBcrypt:
        @staticmethod
        def checkpw(password, hashed):
            checks.append(password)
            return real(password, hashed)

    monkeypatch.setattr(share_access, "bcrypt", CountingBcrypt)
    answers = []

    def guess(i):
        answers.append(client.post(f"/api/share/{token}/auth", json={"password": f"guess-{i}"},
                                   headers={"X-Real-IP": f"198.51.100.{i}"}).status_code)

    threads = [threading.Thread(target=guess, args=(i,)) for i in range(30)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(checks) <= 3, len(checks)
    assert answers.count(423) >= 27 and 200 not in answers


def test_three_wrong_link_passwords_lock_it_until_a_new_password(client):
    """A22: the third wrong password locks the link, even for the right one; a new password opens it."""
    from app.routes import share_access
    share_access._password_failures.clear()
    me = _user()
    token = _locked_link(client, me, "Doc")
    guesses = [client.post(f"/api/share/{token}/auth", json={"password": f"wrong-{i}"}).status_code for i in range(3)]
    assert guesses == [401, 401, 423]
    assert client.get(f"/api/share/{token}").json()["locked"] is True
    assert client.post(f"/api/share/{token}/auth", json={"password": "right-password"}).status_code == 423
    mine = next(s for s in client.get("/api/shares", headers=as_user(me)).json() if s["token"] == token)
    assert mine["locked"] is True
    assert client.patch(f"/api/shares/{token}", json={"password": "a-new-password"}, headers=as_user(me)).status_code == 200
    assert client.get(f"/api/share/{token}").json()["locked"] is False
    assert client.post(f"/api/share/{token}/auth", json={"password": "right-password"}).status_code == 401
    assert client.post(f"/api/share/{token}/auth", json={"password": "a-new-password"}).status_code == 200


def test_a_right_link_password_starts_the_count_again(client):
    from app.routes import share_access
    share_access._password_failures.clear()
    me = _user()
    token = _locked_link(client, me, "Again")
    for _ in range(2):
        assert client.post(f"/api/share/{token}/auth", json={"password": "wrong"}).status_code == 401
    assert client.post(f"/api/share/{token}/auth", json={"password": "right-password"}).status_code == 200
    for _ in range(2):
        assert client.post(f"/api/share/{token}/auth", json={"password": "wrong"}).status_code == 401
