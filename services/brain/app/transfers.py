"""Short-lived links that move Store bytes without them ever passing through a model.

An AI asks with `download_file` / `upload_file` and gets a link plus a ready `curl` line; whatever
runs that line (its shell, a cloud sandbox, a script, the owner's browser) moves the bytes straight
between Store and disk. The AI never holds its grant's token (its client keeps it), so the link is
the credential: random, stored only as a hash, valid for minutes, tied to one grant and one path,
and checked again against the grant's current permissions every time it's used.

- download: a file, or a folder as a zip; any number of uses until it expires (curl retries).
- upload to a file path: used once.
- upload to a folder (a path ending in `/`): any number of files until it expires, each named by the
  request (`?name=sub/file.pdf` or a multipart filename), so one call covers a whole batch.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass

TTL = 15 * 60
PREFIX = "tpl_"

SCHEMA = """
create table if not exists transfer_links (
    hash text primary key,
    owner text not null,
    grant_id text not null,
    mode text not null,
    path text not null,
    folder integer not null default 0,
    overwrite integer not null default 0,
    purpose text,
    created real not null,
    expires real not null,
    uses integer not null default 0,
    spent integer not null default 0
);
"""


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass
class Link:
    hash: str
    owner: str
    grant_id: str
    mode: str          # 'download' or 'upload'
    path: str          # Store path, no slashes at the ends
    folder: bool       # upload: a folder that takes many files; download: decided when used
    overwrite: bool
    purpose: str | None
    expires: float


class LinkError(Exception):
    pass


class Transfers:
    def __init__(self, db: sqlite3.Connection, lock: threading.RLock):
        self.db = db
        self.lock = lock
        with self.lock:
            self.db.executescript(SCHEMA)
            self.db.commit()

    def create(self, owner: str, grant_id: str, mode: str, path: str, *, folder: bool = False,
               overwrite: bool = False, purpose: str | None = None, ttl: int = TTL) -> tuple[str, float]:
        if mode not in ("download", "upload"):
            raise ValueError("mode")
        token = PREFIX + secrets.token_urlsafe(32)
        now = time.time()
        with self.lock:
            self.db.execute("delete from transfer_links where expires < ?", (now - 3600,))
            self.db.execute(
                "insert into transfer_links (hash, owner, grant_id, mode, path, folder, overwrite, purpose, created, expires)"
                " values (?,?,?,?,?,?,?,?,?,?)",
                (_hash(token), owner, grant_id, mode, path.strip("/"), int(folder), int(overwrite),
                 (purpose or "").strip() or None, now, now + ttl))
            self.db.commit()
        return token, now + ttl

    def take(self, token: str, mode: str) -> Link:
        """The link behind `token` if it's still good for `mode`. A one-file upload link is claimed here
        (so two requests can't both use it); `release` gives it back if the upload then fails."""
        if not token.startswith(PREFIX):
            raise LinkError("This link isn't valid.")
        h = _hash(token)
        with self.lock:
            r = self.db.execute("select * from transfer_links where hash = ?", (h,)).fetchone()
            if r is None or r["mode"] != mode:
                raise LinkError("This link isn't valid.")
            if r["expires"] < time.time():
                raise LinkError("This link has expired: ask for a new one.")
            one_shot = mode == "upload" and not r["folder"]
            if one_shot and r["spent"]:
                raise LinkError("This link was already used: ask for a new one.")
            self.db.execute("update transfer_links set uses = uses + 1, spent = ? where hash = ?",
                            (1 if one_shot else r["spent"], h))
            self.db.commit()
        return Link(hash=h, owner=r["owner"], grant_id=r["grant_id"], mode=r["mode"], path=r["path"],
                    folder=bool(r["folder"]), overwrite=bool(r["overwrite"]), purpose=r["purpose"],
                    expires=r["expires"])

    def release(self, link: Link) -> None:
        with self.lock:
            self.db.execute("update transfer_links set spent = 0 where hash = ?", (link.hash,))
            self.db.commit()
