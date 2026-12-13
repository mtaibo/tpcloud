"""Custody: codes kept from the owner himself (his Screen Time passcode), handed to an AI only for a
justified cause and after a wait.

The code is a plain-text file on the host, `<data>/escrow/<owner>/<name>.txt`, outside the vault: it
isn't a note, so it's never in git, the panel, exports, shares or `open`, and no owner endpoint
returns it. The owner's only way to it without an AI is SSH into the host.

- It gets there through a **deposit link** used once (someone else types it, e.g. his brother).
- An AI whose grant has custody asks with a reason (step 1); after `WAIT` it confirms with the owner
  that the cause still stands and asks again with the request's id (step 2), within `WINDOW`; then
  it gets the code. At most one release per `PER_DAY` per code.
- A released code is **burned**: the owner knows it now, so a new one must be deposited.
- Every request is kept with its reason and what happened to it; the owner sees them, not the code.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
create table if not exists escrow_items (
    owner text not null,
    name text not null,
    title text not null,
    about text not null default '',
    created real not null,
    deposited real,
    burned real,
    primary key (owner, name)
);
create table if not exists escrow_requests (
    id text primary key,
    owner text not null,
    name text not null,
    grant_id text,
    grant_name text not null,
    reason text not null,
    created real not null,
    status text not null default 'waiting',
    closed real,
    note text not null default ''
);
create index if not exists escrow_requests_owner on escrow_requests(owner, created);
create table if not exists escrow_deposits (
    token_hash text primary key,
    owner text not null,
    name text not null,
    created real not null,
    expires real not null,
    used real
);
"""

WAIT = 30 * 60          # between asking and getting it
WINDOW = 2 * 3600       # how long after the wait the request can be completed
PER_DAY = 24 * 3600     # at most one release in this span
DEPOSIT_TTL = 24 * 3600
MIN_REASON = 30
_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,39}\Z")


class EscrowError(ValueError):
    """Something the caller did wrong or must wait for; the message is safe to show."""


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _id() -> str:
    return "q_" + base64.b32encode(os.urandom(8)).decode().lower().rstrip("=")


class Escrow:
    def __init__(self, root: Path, db: sqlite3.Connection, lock: threading.RLock):
        self.root, self.db, self.lock = root, db, lock
        with lock:
            db.executescript(SCHEMA)
            db.commit()

    # ── the files ──

    def _file(self, owner: str, name: str) -> Path:
        if not _NAME.match(name) or "/" in owner or ".." in owner:
            raise EscrowError("Invalid name.")
        return self.root / owner / f"{name}.txt"

    def _write(self, owner: str, name: str, code: str) -> None:
        f = self._file(owner, name)
        f.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(f.parent, 0o700)
        tmp = f.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as out:
            out.write(code + "\n")
        os.replace(tmp, f)

    def _read(self, owner: str, name: str) -> str | None:
        f = self._file(owner, name)
        return f.read_text().strip() if f.exists() else None

    # ── items ──

    def create(self, owner: str, name: str, title: str, about: str = "") -> dict:
        name = name.strip().lower()
        if not _NAME.match(name):
            raise EscrowError("The name is lowercase letters, digits and '-', e.g. 'screen-time'.")
        with self.lock:
            if self.db.execute("select 1 from escrow_items where owner = ? and name = ?", (owner, name)).fetchone():
                raise EscrowError(f"There's already a code called {name!r}.")
            self.db.execute("insert into escrow_items (owner, name, title, about, created) values (?,?,?,?,?)",
                            (owner, name, " ".join(title.split())[:80] or name, about.strip()[:300], time.time()))
            self.db.commit()
        return self.item(owner, name)

    def item(self, owner: str, name: str) -> dict | None:
        with self.lock:
            r = self.db.execute("select * from escrow_items where owner = ? and name = ?", (owner, name)).fetchone()
        if r is None:
            return None
        last = self._last_release(owner, name)
        return {"name": r["name"], "title": r["title"], "about": r["about"], "created": r["created"],
                "deposited": r["deposited"], "burned": r["burned"],
                "state": "empty" if not r["deposited"] else ("burned" if r["burned"] else "kept"),
                "last_release": last}

    def items(self, owner: str) -> list[dict]:
        with self.lock:
            names = [r[0] for r in self.db.execute("select name from escrow_items where owner = ? order by name", (owner,))]
        return [self.item(owner, n) for n in names]

    def delete(self, owner: str, name: str) -> None:
        f = self._file(owner, name)
        with self.lock:
            self.db.execute("delete from escrow_items where owner = ? and name = ?", (owner, name))
            self.db.execute("delete from escrow_deposits where owner = ? and name = ?", (owner, name))
            self.db.commit()
        if f.exists():
            f.unlink()

    # ── deposit ──

    def deposit_link(self, owner: str, name: str) -> str:
        if not self.item(owner, name):
            raise EscrowError(f"No code called {name!r}.")
        token = base64.urlsafe_b64encode(os.urandom(24)).decode().rstrip("=")
        now = time.time()
        with self.lock:
            self.db.execute("delete from escrow_deposits where owner = ? and name = ? and used is null", (owner, name))
            self.db.execute("insert into escrow_deposits values (?,?,?,?,?,null)",
                            (_hash(token), owner, name, now, now + DEPOSIT_TTL))
            self.db.commit()
        return token

    def deposit_target(self, token: str) -> dict | None:
        with self.lock:
            r = self.db.execute("select * from escrow_deposits where token_hash = ? and used is null and expires > ?",
                                (_hash(token or ""), time.time())).fetchone()
        return self.item(r["owner"], r["name"]) | {"owner": r["owner"]} if r else None

    def deposit(self, token: str, code: str) -> dict:
        code = (code or "").strip()
        if not 4 <= len(code) <= 64 or "\n" in code:
            raise EscrowError("The code must be 4 to 64 characters.")
        with self.lock:
            r = self.db.execute("select * from escrow_deposits where token_hash = ? and used is null and expires > ?",
                                (_hash(token or ""), time.time())).fetchone()
            if r is None:
                raise EscrowError("This link was already used or has expired.")
            self._write(r["owner"], r["name"], code)
            now = time.time()
            self.db.execute("update escrow_deposits set used = ? where token_hash = ?", (now, r["token_hash"]))
            self.db.execute("update escrow_items set deposited = ?, burned = null where owner = ? and name = ?",
                            (now, r["owner"], r["name"]))
            self.db.commit()
        return self.item(r["owner"], r["name"])

    # ── release ──

    def _last_release(self, owner: str, name: str) -> float | None:
        with self.lock:
            r = self.db.execute("select max(closed) from escrow_requests where owner = ? and name = ? and status = 'released'",
                                (owner, name)).fetchone()
        return r[0] if r and r[0] else None

    def requests(self, owner: str, limit: int = 50) -> list[dict]:
        self._expire(owner)
        with self.lock:
            rows = self.db.execute("select * from escrow_requests where owner = ? order by created desc limit ?",
                                   (owner, limit)).fetchall()
        return [dict(r) | {"ready_at": r["created"] + WAIT} for r in rows]

    def _expire(self, owner: str) -> None:
        with self.lock:
            self.db.execute("update escrow_requests set status = 'expired', closed = ? where owner = ? and status = 'waiting'"
                            " and created + ? < ?", (time.time(), owner, WAIT + WINDOW, time.time()))
            self.db.commit()

    def ask(self, owner: str, name: str, grant_id: str, grant_name: str, reason: str) -> dict:
        """Step 1: a request with its reason. The same AI asking again while one waits gets that one."""
        item = self.item(owner, name)
        if item is None:
            raise EscrowError(f"No code called {name!r}.")
        if item["state"] == "empty":
            raise EscrowError("No code has been deposited yet.")
        if item["state"] == "burned":
            raise EscrowError("That code was already handed over and is burned: the owner knows it. A new one must be "
                              "deposited (the owner makes a deposit link in the panel, Brain → Custody).")
        reason = " ".join((reason or "").split())
        if len(reason) < MIN_REASON:
            raise EscrowError(f"Write the owner's cause and the evidence he gave, in at least {MIN_REASON} characters.")
        self._expire(owner)
        with self.lock:
            r = self.db.execute("select * from escrow_requests where owner = ? and name = ? and status = 'waiting'"
                                " order by created desc limit 1", (owner, name)).fetchone()
            if r is not None:
                return dict(r) | {"ready_at": r["created"] + WAIT, "existing": True}
            rid = _id()
            now = time.time()
            self.db.execute("insert into escrow_requests (id, owner, name, grant_id, grant_name, reason, created)"
                            " values (?,?,?,?,?,?,?)", (rid, owner, name, grant_id, grant_name, reason[:1000], now))
            self.db.commit()
        return {"id": rid, "name": name, "reason": reason, "created": now, "status": "waiting", "ready_at": now + WAIT,
                "existing": False}

    def release(self, owner: str, request_id: str, grant_id: str) -> tuple[dict, str]:
        """Step 2: the code, if the wait is over, the window still open and nothing was released today."""
        self._expire(owner)
        with self.lock:
            r = self.db.execute("select * from escrow_requests where owner = ? and id = ?", (owner, request_id)).fetchone()
            if r is None or (r["grant_id"] and r["grant_id"] != grant_id):
                raise EscrowError("No such request. Start with `escrow(name, reason)`.")
            if r["status"] != "waiting":
                raise EscrowError(f"That request is {r['status']}. Start a new one if the cause still stands.")
            now = time.time()
            if now < r["created"] + WAIT:
                mins = max(1, -int(-(r["created"] + WAIT - now) // 60))  # rounded up
                raise EscrowError(f"Not yet: {mins} more minute(s). Then confirm with the owner that the cause still stands.")
            last = self._last_release(owner, r["name"])
            if last and now - last < PER_DAY:
                self.db.execute("update escrow_requests set status = 'refused', closed = ?, note = ? where id = ?",
                                (now, "already released in the last 24 hours", r["id"]))
                self.db.commit()
                raise EscrowError("It was already handed over in the last 24 hours: not again today.")
            code = self._read(owner, r["name"])
            if code is None:
                raise EscrowError("The code's file is missing on the host: a new one must be deposited.")
            self.db.execute("update escrow_requests set status = 'released', closed = ? where id = ?", (now, r["id"]))
            self.db.execute("update escrow_items set burned = ? where owner = ? and name = ?", (now, owner, r["name"]))
            self.db.commit()
        return dict(r) | {"status": "released", "closed": now}, code

    def refuse(self, owner: str, request_id: str, note: str = "") -> None:
        with self.lock:
            self.db.execute("update escrow_requests set status = 'refused', closed = ?, note = ? where owner = ? and id = ?"
                            " and status = 'waiting'", (time.time(), note[:300], owner, request_id))
            self.db.commit()
