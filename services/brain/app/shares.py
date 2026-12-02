"""Share links: one branch of the brain as a single Markdown file anyone with the link can read,
for an AI that can't take an MCP server («pásale un enlace a Gemini»).

`/share/b/<token>` (or a short code like `SO-7K2P-QX`) returns the branch's pack, built the same
way as `context` but contained: only notes inside the branch, never private or secret ones,
links leading out turned into plain text. Live by default (always the current notes), or frozen
when it was made. Optional expiry and view limit; revocable; every view is logged.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import sqlite3
import threading
import time
from dataclasses import asdict, dataclass

SCHEMA = """
create table if not exists shares (
    id text primary key,
    owner text not null,
    token_hash text not null unique,
    code text not null unique,
    branch text not null,
    title text not null,
    intro text not null default '',
    created real not null,
    expires real,
    max_views integer,
    views integer not null default 0,
    last_view real,
    revoked real,
    snapshot text
);
create index if not exists shares_owner on shares(owner);
"""

CODE_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def is_code(value: str) -> bool:
    return bool(re.fullmatch(r"[A-Z0-9]{1,6}-[A-Z0-9]{4}-[A-Z0-9]{4}", value.strip().upper()))


def _code(branch: str) -> str:
    word = re.sub(r"[^A-Za-z0-9]", "", (branch.rsplit("/", 1)[-1] or "BR")).upper()
    initials = "".join(p[0] for p in re.split(r"[-_ ]+", branch.rsplit("/", 1)[-1]) if p).upper()
    prefix = (initials if 2 <= len(initials) <= 4 else word[:4]) or "BR"
    rand = "".join(CODE_CHARS[b % len(CODE_CHARS)] for b in os.urandom(8))
    return f"{prefix}-{rand[:4]}-{rand[4:]}"


@dataclass
class Share:
    id: str
    owner: str
    code: str
    branch: str
    title: str
    intro: str
    created: float
    expires: float | None
    max_views: int | None
    views: int
    last_view: float | None
    revoked: float | None
    frozen: bool

    @property
    def active(self) -> bool:
        return not self.revoked and not (self.expires and self.expires < time.time()) and not (
            self.max_views and self.views >= self.max_views)

    def public(self) -> dict:
        return asdict(self) | {"active": self.active}


def _row(r) -> Share:
    return Share(r["id"], r["owner"], r["code"], r["branch"], r["title"], r["intro"], r["created"], r["expires"],
                 r["max_views"], r["views"], r["last_view"], r["revoked"], r["snapshot"] is not None)


class Shares:
    def __init__(self, db: sqlite3.Connection, lock: threading.RLock):
        self.db = db
        self.lock = lock
        self._hits: dict[str, list[float]] = {}
        with lock:
            db.executescript(SCHEMA)
            db.commit()

    def create(self, owner: str, branch: str, title: str, intro: str = "", expires: float | None = None,
               max_views: int | None = None, snapshot: str | None = None) -> tuple[Share, str]:
        token = base64.urlsafe_b64encode(os.urandom(18)).decode().rstrip("=")
        sid = "s_" + base64.b32encode(os.urandom(8)).decode().lower().rstrip("=")
        code = _code(branch)
        with self.lock:
            while self.db.execute("select 1 from shares where code = ?", (code,)).fetchone():
                code = _code(branch)
            self.db.execute(
                "insert into shares (id, owner, token_hash, code, branch, title, intro, created, expires, max_views, snapshot)"
                " values (?,?,?,?,?,?,?,?,?,?,?)",
                (sid, owner, hashlib.sha256(token.encode()).hexdigest(), code, branch.strip("/"), title[:120], intro[:2000],
                 time.time(), expires, max_views, snapshot))
            self.db.commit()
        return self.get(owner, sid), token

    def get(self, owner: str, sid: str) -> Share | None:
        with self.lock:
            r = self.db.execute("select * from shares where id = ? and owner = ?", (sid, owner)).fetchone()
        return _row(r) if r else None

    def list(self, owner: str) -> list[Share]:
        with self.lock:
            rows = self.db.execute("select * from shares where owner = ? order by created desc", (owner,)).fetchall()
        return [_row(r) for r in rows]

    def revoke(self, owner: str, sid: str) -> None:
        with self.lock:
            self.db.execute("update shares set revoked = ? where id = ? and owner = ? and revoked is null", (time.time(), sid, owner))
            self.db.commit()

    def find(self, token_or_code: str) -> tuple[Share, str | None] | None:
        """The share a link token or a code opens (counting the view), and its frozen text if any."""
        value = token_or_code.strip().removesuffix(".md")
        with self.lock:
            if is_code(value):
                r = self.db.execute("select * from shares where code = ?", (value.upper(),)).fetchone()
            else:
                r = self.db.execute("select * from shares where token_hash = ?", (hashlib.sha256(value.encode()).hexdigest(),)).fetchone()
            if not r:
                return None
            share = _row(r)
            if not share.active:
                return None
            self.db.execute("update shares set views = views + 1, last_view = ? where id = ?", (time.time(), share.id))
            self.db.commit()
        return share, r["snapshot"]

    def limited(self, ip: str | None) -> bool:
        """At most 60 opens a minute from one address (links are long; codes are what this guards)."""
        now = time.time()
        key = ip or "?"
        hits = [t for t in self._hits.get(key, []) if t > now - 60]
        hits.append(now)
        self._hits[key] = hits
        if len(self._hits) > 5000:
            self._hits = {k: v for k, v in self._hits.items() if v and v[-1] > now - 60}
        return len(hits) > 60
