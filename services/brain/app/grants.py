"""Grants: what each AI may see and do, the tokens that carry them, their activity log, and the
changes waiting for the owner's approval.

Shared by every account on the host (one SQLite file), each row tagged with its owner.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

WRITE_MODES = ("none", "append", "propose", "write")
CEILINGS = ("normal", "private")  # `secret` is never available to an AI
TOKEN_PREFIX = "tpb_"

SCHEMA = """
create table if not exists grants (
    id text primary key,
    owner text not null,
    name text not null,
    kind text not null default 'other',
    allow text not null default '[]',
    deny text not null default '[]',
    ceiling text not null default 'normal',
    write text not null default 'none',
    system integer not null default 0,
    share integer not null default 0,
    created real not null,
    last_used real,
    expires real,
    revoked real
);
create index if not exists grants_owner on grants(owner);
create table if not exists tokens (
    hash text primary key,
    grant_id text not null,
    hint text not null,
    created real not null,
    last_used real
);
create table if not exists audit (
    ts real not null,
    owner text not null,
    grant_id text,
    action text not null,
    paths text not null default '[]',
    detail text not null default '',
    ip text
);
create index if not exists audit_owner_ts on audit(owner, ts);
create table if not exists proposals (
    id text primary key,
    owner text not null,
    grant_id text,
    author text not null,
    kind text not null,
    path text not null,
    base_version text,
    content text not null,
    reason text not null default '',
    created real not null,
    status text not null default 'pending',
    decided real
);
create index if not exists proposals_owner on proposals(owner, status);
"""

AUDIT_DAYS = 180


@dataclass
class Grant:
    id: str
    owner: str
    name: str
    kind: str = "other"
    allow: list[str] = field(default_factory=list)
    deny: list[str] = field(default_factory=list)
    ceiling: str = "normal"
    write: str = "none"
    system: bool = False
    share: bool = False
    created: float = 0.0
    last_used: float | None = None
    expires: float | None = None
    revoked: float | None = None

    @property
    def active(self) -> bool:
        return not self.revoked and not (self.expires and self.expires < time.time())

    @property
    def author(self) -> str:
        """How this grant signs its commits."""
        name = re.sub(r"[<>\n]", "", self.name).strip() or "AI"
        return f"{name} <{self.id}@brain>"

    def public(self) -> dict:
        d = asdict(self)
        d["active"] = self.active
        return d


def _row_to_grant(r: sqlite3.Row) -> Grant:
    return Grant(
        id=r["id"], owner=r["owner"], name=r["name"], kind=r["kind"],
        allow=json.loads(r["allow"]), deny=json.loads(r["deny"]), ceiling=r["ceiling"], write=r["write"],
        system=bool(r["system"]), share=bool(r["share"]), created=r["created"], last_used=r["last_used"],
        expires=r["expires"], revoked=r["revoked"],
    )


def _new_id(prefix: str) -> str:
    return prefix + base64.b32encode(os.urandom(10)).decode().lower().rstrip("=")


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def check_patterns(patterns: list[str]) -> list[str]:
    out = []
    for p in patterns:
        p = str(p).strip().strip("/")
        if not p or ".." in p.split("/") or len(p) > 200:
            raise ValueError(f"Invalid branch pattern: {p!r}")
        out.append(p)
    return out


class Grants:
    def __init__(self, file: Path):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(str(file), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("pragma journal_mode=wal")
        self.db.executescript(SCHEMA)
        self.db.execute("delete from audit where ts < ?", (time.time() - AUDIT_DAYS * 86400,))
        self.db.commit()

    # ── grants ──

    def create(self, owner: str, name: str, *, kind: str = "other", allow: list[str] | None = None,
               deny: list[str] | None = None, ceiling: str = "normal", write: str = "none",
               system: bool = False, share: bool = False, expires: float | None = None) -> Grant:
        if ceiling not in CEILINGS:
            raise ValueError(f"ceiling must be one of {CEILINGS}")
        if write not in WRITE_MODES:
            raise ValueError(f"write must be one of {WRITE_MODES}")
        name = name.strip()[:80]
        if not name:
            raise ValueError("A grant needs a name.")
        g = Grant(id=_new_id("g_"), owner=owner, name=name, kind=kind[:40] or "other",
                  allow=check_patterns(allow if allow is not None else ["projects/**"]),
                  deny=check_patterns(deny or []), ceiling=ceiling, write=write, system=system, share=share,
                  created=time.time(), expires=expires)
        with self.lock:
            self.db.execute(
                "insert into grants (id, owner, name, kind, allow, deny, ceiling, write, system, share, created, expires)"
                " values (?,?,?,?,?,?,?,?,?,?,?,?)",
                (g.id, owner, g.name, g.kind, json.dumps(g.allow), json.dumps(g.deny), g.ceiling, g.write,
                 int(g.system), int(g.share), g.created, g.expires),
            )
            self.db.commit()
        return g

    def update(self, owner: str, grant_id: str, **changes) -> Grant:
        g = self.get(owner, grant_id)
        if not g:
            raise KeyError(grant_id)
        cols = {}
        if "name" in changes and changes["name"] is not None:
            cols["name"] = str(changes["name"]).strip()[:80] or g.name
        for key in ("allow", "deny"):
            if changes.get(key) is not None:
                cols[key] = json.dumps(check_patterns(changes[key]))
        if changes.get("ceiling") is not None:
            if changes["ceiling"] not in CEILINGS:
                raise ValueError(f"ceiling must be one of {CEILINGS}")
            cols["ceiling"] = changes["ceiling"]
        if changes.get("write") is not None:
            if changes["write"] not in WRITE_MODES:
                raise ValueError(f"write must be one of {WRITE_MODES}")
            cols["write"] = changes["write"]
        for key in ("system", "share"):
            if changes.get(key) is not None:
                cols[key] = int(bool(changes[key]))
        if "expires" in changes:
            cols["expires"] = changes["expires"]
        if cols:
            with self.lock:
                sets = ", ".join(f"{k} = ?" for k in cols)
                self.db.execute(f"update grants set {sets} where id = ? and owner = ?", (*cols.values(), grant_id, owner))
                self.db.commit()
        return self.get(owner, grant_id)

    def revoke(self, owner: str, grant_id: str) -> None:
        with self.lock:
            self.db.execute("update grants set revoked = ? where id = ? and owner = ? and revoked is null",
                            (time.time(), grant_id, owner))
            self.db.execute("delete from tokens where grant_id in (select id from grants where id = ? and owner = ?)",
                            (grant_id, owner))
            self.db.commit()

    def get(self, owner: str, grant_id: str) -> Grant | None:
        with self.lock:
            r = self.db.execute("select * from grants where id = ? and owner = ?", (grant_id, owner)).fetchone()
        return _row_to_grant(r) if r else None

    def list(self, owner: str) -> list[Grant]:
        with self.lock:
            rows = self.db.execute("select * from grants where owner = ? order by created desc", (owner,)).fetchall()
        return [_row_to_grant(r) for r in rows]

    # ── tokens ──

    def new_token(self, owner: str, grant_id: str) -> str:
        g = self.get(owner, grant_id)
        if not g or not g.active:
            raise KeyError(grant_id)
        token = TOKEN_PREFIX + base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("=")
        with self.lock:
            self.db.execute("insert into tokens values (?,?,?,?,null)",
                            (hash_token(token), grant_id, token[:10] + "…", time.time()))
            self.db.commit()
        return token

    def tokens(self, owner: str, grant_id: str) -> list[dict]:
        with self.lock:
            rows = self.db.execute(
                "select t.hint, t.created, t.last_used from tokens t join grants g on g.id = t.grant_id"
                " where g.id = ? and g.owner = ?", (grant_id, owner)).fetchall()
        return [dict(r) for r in rows]

    def by_token(self, token: str) -> Grant | None:
        if not token.startswith(TOKEN_PREFIX):
            return None
        h = hash_token(token)
        with self.lock:
            r = self.db.execute(
                "select g.* from tokens t join grants g on g.id = t.grant_id where t.hash = ?", (h,)).fetchone()
            if not r:
                return None
            g = _row_to_grant(r)
            if not g.active:
                return None
            now = time.time()
            # Last use is shown in the panel; a minute's precision is enough and saves writes.
            if not g.last_used or now - g.last_used > 60:
                self.db.execute("update grants set last_used = ? where id = ?", (now, g.id))
                self.db.execute("update tokens set last_used = ? where hash = ?", (now, h))
                self.db.commit()
        return g

    # ── activity ──

    def log(self, owner: str, grant_id: str | None, action: str, paths: list[str] | None = None,
            detail: str = "", ip: str | None = None) -> None:
        with self.lock:
            self.db.execute("insert into audit values (?,?,?,?,?,?,?)",
                            (time.time(), owner, grant_id, action, json.dumps((paths or [])[:50]), detail[:300], ip))
            self.db.commit()

    def activity(self, owner: str, grant_id: str | None = None, limit: int = 200) -> list[dict]:
        sql = "select * from audit where owner = ?"
        args: list = [owner]
        if grant_id:
            sql += " and grant_id = ?"
            args.append(grant_id)
        sql += " order by ts desc limit ?"
        args.append(limit)
        with self.lock:
            rows = self.db.execute(sql, args).fetchall()
        return [dict(r) | {"paths": json.loads(r["paths"])} for r in rows]

    # ── proposals ──

    def propose(self, owner: str, grant: Grant | None, author: str, kind: str, path: str, content: str,
                base_version: str | None = None, reason: str = "") -> str:
        pid = _new_id("p_")
        with self.lock:
            self.db.execute(
                "insert into proposals (id, owner, grant_id, author, kind, path, base_version, content, reason, created)"
                " values (?,?,?,?,?,?,?,?,?,?)",
                (pid, owner, grant.id if grant else None, author, kind, path, base_version, content, reason[:500], time.time()))
            self.db.commit()
        return pid

    def proposals(self, owner: str, status: str | None = "pending") -> list[dict]:
        sql = "select * from proposals where owner = ?"
        args: list = [owner]
        if status:
            sql += " and status = ?"
            args.append(status)
        with self.lock:
            return [dict(r) for r in self.db.execute(sql + " order by created desc", args).fetchall()]

    def proposal(self, owner: str, pid: str) -> dict | None:
        with self.lock:
            r = self.db.execute("select * from proposals where id = ? and owner = ?", (pid, owner)).fetchone()
        return dict(r) if r else None

    def decide(self, owner: str, pid: str, status: str) -> None:
        with self.lock:
            self.db.execute("update proposals set status = ?, decided = ? where id = ? and owner = ?",
                            (status, time.time(), pid, owner))
            self.db.commit()
