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
GRADE_MODES = ("none", "read", "write")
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
create table if not exists elevations (
    id text primary key,
    grant_id text not null,
    kind text not null,
    value text not null,
    expires real,
    created real not null,
    reason text not null default ''
);
create index if not exists elevations_grant on elevations(grant_id);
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
create table if not exists mcp_metrics (
    id integer primary key autoincrement,
    ts real not null,
    owner text not null,
    grant_id text,
    tool text not null,
    chars_in integer not null default 0,
    chars_out integer not null default 0,
    est_tokens_out integer not null default 0,
    latency_ms integer not null default 0,
    ok integer not null default 1
);
create index if not exists mcp_metrics_owner_ts on mcp_metrics(owner, ts);
"""

AUDIT_DAYS = 180
# Columns added after the first release, put on older databases at start.
TOKEN_COLUMNS = {"kind": "text not null default 'personal'", "expires": "real", "client_id": "text", "family": "text"}
GRANT_COLUMNS = {"files": "text not null default '[]'", "files_write": "text not null default '[]'",
                 "files_delete": "text not null default '[]'", "repos": "text not null default '[]'",
                 "deletes": "text not null default '[]'", "albums": "text not null default '[]'",
                 "custody": "integer not null default 0", "grade": "text not null default 'none'",
                 "modules": "text not null default '[]'"}
ELEVATION_KINDS = ("allow", "ceiling", "write", "system", "files", "files_write", "files_delete", "repos", "delete", "albums", "grade", "modules")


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
    # Sources: folders of the owner's Store and repos this grant may read (patterns; empty = none).
    files: list[str] = field(default_factory=list)
    # Folders of the owner's Store this grant may upload/move/rename files in (patterns; empty = none). Implies read.
    files_write: list[str] = field(default_factory=list)
    # Folders of the owner's Store this grant may delete files and folders in (patterns; empty = none). Implies write + read.
    files_delete: list[str] = field(default_factory=list)
    repos: list[str] = field(default_factory=list)
    # Notes it may delete besides inbox captures (patterns; empty = none), given by the owner on request.
    deletes: list[str] = field(default_factory=list)
    # Photo albums it may put photos in (exact names; empty = no photo access). With one, it also sees
    # the photos of the last 24 hours, and nothing else of the library.
    albums: list[str] = field(default_factory=list)
    # May ask for codes kept from the owner (custody), only through the wait and the reason. Owner-set only.
    custody: bool = False
    # Access to Grade (none, read, write): grades, exam dates, timetable, and optionally queued edits.
    grade: str = "none"
    # External modules it may use through `module` (names; empty = none): whatever each one offers, changes included.
    modules: list[str] = field(default_factory=list)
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
        files=json.loads(r["files"]) if "files" in r.keys() and r["files"] else [],
        files_write=json.loads(r["files_write"]) if "files_write" in r.keys() and r["files_write"] else [],
        files_delete=json.loads(r["files_delete"]) if "files_delete" in r.keys() and r["files_delete"] else [],
        repos=json.loads(r["repos"]) if "repos" in r.keys() and r["repos"] else [],
        deletes=json.loads(r["deletes"]) if "deletes" in r.keys() and r["deletes"] else [],
        albums=json.loads(r["albums"]) if "albums" in r.keys() and r["albums"] else [],
        custody=bool(r["custody"]) if "custody" in r.keys() else False,
        grade=r["grade"] if "grade" in r.keys() and r["grade"] in GRADE_MODES else "none",
        modules=json.loads(r["modules"]) if "modules" in r.keys() and r["modules"] else [],
    )


def check_albums(names: list[str]) -> list[str]:
    out = []
    for n in names:
        n = " ".join(str(n).split())
        if not n or len(n) > 120:
            raise ValueError(f"Invalid album name: {n!r}")
        if n not in out:
            out.append(n)
    return out


def check_modules(names: list[str]) -> list[str]:
    out = []
    for n in names:
        n = str(n).strip().lower()
        if not re.fullmatch(r"[a-z][a-z0-9-]{1,23}", n):
            raise ValueError(f"Invalid module name: {n!r}")
        if n not in out:
            out.append(n)
    return out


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
        have = {r["name"] for r in self.db.execute("pragma table_info(tokens)")}
        for col, decl in TOKEN_COLUMNS.items():
            if col not in have:
                self.db.execute(f"alter table tokens add column {col} {decl}")
        have = {r["name"] for r in self.db.execute("pragma table_info(grants)")}
        for col, decl in GRANT_COLUMNS.items():
            if col not in have:
                self.db.execute(f"alter table grants add column {col} {decl}")
        now = time.time()
        self.db.execute("delete from audit where ts < ?", (now - AUDIT_DAYS * 86400,))
        self.db.execute("delete from mcp_metrics where ts < ?", (now - AUDIT_DAYS * 86400,))
        self.db.execute("delete from tokens where expires is not null and expires < ?", (now - 86400,))
        self.db.execute("delete from elevations where expires is not null and expires < ?", (now,))
        self.db.commit()

    # ── grants ──

    def create(self, owner: str, name: str, *, kind: str = "other", allow: list[str] | None = None,
               deny: list[str] | None = None, ceiling: str = "normal", write: str = "none",
               system: bool = False, share: bool = False, expires: float | None = None,
               files: list[str] | None = None, files_write: list[str] | None = None,
               files_delete: list[str] | None = None, repos: list[str] | None = None,
               albums: list[str] | None = None, custody: bool = False, grade: str = "none",
               modules: list[str] | None = None) -> Grant:
        if ceiling not in CEILINGS:
            raise ValueError(f"ceiling must be one of {CEILINGS}")
        if write not in WRITE_MODES:
            raise ValueError(f"write must be one of {WRITE_MODES}")
        if grade not in GRADE_MODES:
            raise ValueError(f"grade must be one of {GRADE_MODES}")
        name = name.strip()[:80]
        if not name:
            raise ValueError("A grant needs a name.")
        g = Grant(id=_new_id("g_"), owner=owner, name=name, kind=kind[:40] or "other",
                  allow=check_patterns(allow if allow is not None else ["projects/**"]),
                  deny=check_patterns(deny or []), ceiling=ceiling, write=write, system=system, share=share,
                  files=check_patterns(files or []), files_write=check_patterns(files_write or []),
                  files_delete=check_patterns(files_delete or []), repos=check_patterns(repos or []),
                  albums=check_albums(albums or []), custody=bool(custody), grade=grade,
                  modules=check_modules(modules or []),
                  created=time.time(), expires=expires)
        with self.lock:
            self.db.execute(
                "insert into grants (id, owner, name, kind, allow, deny, ceiling, write, system, share, created, expires, files, files_write, files_delete, repos, albums, custody, grade, modules)"
                " values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (g.id, owner, g.name, g.kind, json.dumps(g.allow), json.dumps(g.deny), g.ceiling, g.write,
                 int(g.system), int(g.share), g.created, g.expires, json.dumps(g.files), json.dumps(g.files_write), json.dumps(g.files_delete), json.dumps(g.repos), json.dumps(g.albums), int(g.custody), g.grade, json.dumps(g.modules)),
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
        for key in ("allow", "deny", "files", "files_write", "files_delete", "repos", "deletes"):
            if changes.get(key) is not None:
                cols[key] = json.dumps(check_patterns(changes[key]))
        if changes.get("albums") is not None:
            cols["albums"] = json.dumps(check_albums(changes["albums"]))
        if changes.get("modules") is not None:
            cols["modules"] = json.dumps(check_modules(changes["modules"]))
        if changes.get("ceiling") is not None:
            if changes["ceiling"] not in CEILINGS:
                raise ValueError(f"ceiling must be one of {CEILINGS}")
            cols["ceiling"] = changes["ceiling"]
        if changes.get("write") is not None:
            if changes["write"] not in WRITE_MODES:
                raise ValueError(f"write must be one of {WRITE_MODES}")
            cols["write"] = changes["write"]
        if changes.get("grade") is not None:
            if changes["grade"] not in GRADE_MODES:
                raise ValueError(f"grade must be one of {GRADE_MODES}")
            cols["grade"] = changes["grade"]
        for key in ("system", "share", "custody"):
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

    def current(self, owner: str, grant_id: str) -> Grant | None:
        """A grant as it stands now, with any temporary permissions applied; None if it's revoked or expired."""
        with self.lock:
            r = self.db.execute("select * from grants where id = ? and owner = ?", (grant_id, owner)).fetchone()
            if not r:
                return None
            g = _row_to_grant(r)
            if not g.active:
                return None
            self._elevate(g)
        return g

    def list(self, owner: str) -> list[Grant]:
        with self.lock:
            rows = self.db.execute("select * from grants where owner = ? order by created desc", (owner,)).fetchall()
        return [_row_to_grant(r) for r in rows]

    # ── tokens ──

    def new_token(self, owner: str, grant_id: str, kind: str = "personal", ttl: float | None = None,
                  client_id: str | None = None, family: str | None = None) -> str:
        """A token for a grant: `personal` (no expiry, for CLIs), `access` (an OAuth access token,
        short-lived) or `refresh` (exchanged for new ones at the token endpoint, never a bearer)."""
        g = self.get(owner, grant_id)
        if not g or not g.active:
            raise KeyError(grant_id)
        prefix = {"personal": TOKEN_PREFIX, "access": TOKEN_PREFIX + "at_", "refresh": TOKEN_PREFIX + "rt_"}[kind]
        token = prefix + base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("=")
        now = time.time()
        with self.lock:
            self.db.execute(
                "insert into tokens (hash, grant_id, hint, created, last_used, kind, expires, client_id, family)"
                " values (?,?,?,?,null,?,?,?,?)",
                (hash_token(token), grant_id, token[:12] + "…", now, kind, now + ttl if ttl else None, client_id, family))
            self.db.commit()
        return token

    def take_refresh(self, token: str, client_id: str) -> tuple[Grant, str] | None:
        """Use a refresh token once (rotation): it's marked used, and the caller issues new ones in
        the same family. A used one coming back means it leaked: the whole family is revoked."""
        h = hash_token(token)
        with self.lock:
            r = self.db.execute("select * from tokens where hash = ? and kind in ('refresh', 'refresh_used')",
                                (h,)).fetchone()
            if r is None:
                return None
            if r["kind"] == "refresh_used":
                if r["family"]:
                    self.db.execute("delete from tokens where family = ?", (r["family"],))
                self.db.commit()
                return None
            self.db.execute("update tokens set kind = 'refresh_used' where hash = ?", (h,))
            self.db.commit()
            if r["client_id"] != client_id or (r["expires"] and r["expires"] < time.time()):
                return None
            g = self.db.execute("select * from grants where id = ?", (r["grant_id"],)).fetchone()
        if not g:
            return None
        grant = _row_to_grant(g)
        return (grant, r["family"] or "") if grant.active else None

    def revoke_family(self, family: str) -> None:
        with self.lock:
            self.db.execute("delete from tokens where family = ?", (family,))
            self.db.commit()

    def revoke_token(self, token: str) -> None:
        with self.lock:
            r = self.db.execute("select family from tokens where hash = ?", (hash_token(token),)).fetchone()
            if r and r["family"]:
                self.db.execute("delete from tokens where family = ?", (r["family"],))
            self.db.execute("delete from tokens where hash = ?", (hash_token(token),))
            self.db.commit()

    def tokens(self, owner: str, grant_id: str) -> list[dict]:
        with self.lock:
            rows = self.db.execute(
                "select t.hint, t.created, t.last_used, t.kind, t.expires from tokens t join grants g on g.id = t.grant_id"
                " where g.id = ? and g.owner = ? and t.kind in ('personal', 'access')", (grant_id, owner)).fetchall()
        return [dict(r) for r in rows]

    def by_token(self, token: str) -> Grant | None:
        """The grant a bearer token carries, with any temporary permissions it was given applied."""
        if not token.startswith(TOKEN_PREFIX) or token.startswith(TOKEN_PREFIX + "rt_"):
            return None
        h = hash_token(token)
        with self.lock:
            r = self.db.execute(
                "select g.*, t.expires as token_expires, t.kind as token_kind from tokens t"
                " join grants g on g.id = t.grant_id where t.hash = ?", (h,)).fetchone()
            if not r:
                return None
            if r["token_kind"] in ("refresh", "refresh_used") or (r["token_expires"] and r["token_expires"] < time.time()):
                return None
            g = _row_to_grant(r)
            if not g.active:
                return None
            self._elevate(g)
            now = time.time()
            # Last use is shown in the panel; a minute's precision is enough and saves writes.
            if not g.last_used or now - g.last_used > 60:
                self.db.execute("update grants set last_used = ? where id = ?", (now, g.id))
                self.db.execute("update tokens set last_used = ? where hash = ?", (now, h))
                self.db.commit()
        return g

    # ── temporary (or permanent) extra permissions, given when the owner approves a request ──

    def elevate(self, owner: str, grant_id: str, kind: str, value: str, ttl: float | None, reason: str = "") -> None:
        """Give a grant one more permission. With `ttl`, only for that long (a «change token»);
        without, for good (written into the grant itself)."""
        g = self.get(owner, grant_id)
        if not g or not g.active:
            raise KeyError(grant_id)
        if kind not in ELEVATION_KINDS:
            raise ValueError(f"kind must be one of {ELEVATION_KINDS}")
        if kind in ("allow", "files", "files_write", "files_delete", "repos", "delete"):
            value = check_patterns([value])[0]
        elif kind == "albums":
            value = check_albums([value])[0]
        elif kind == "modules":
            value = check_modules([value])[0]
        elif kind == "ceiling" and value not in CEILINGS:
            raise ValueError(f"ceiling must be one of {CEILINGS}")
        elif kind == "write" and value not in WRITE_MODES:
            raise ValueError(f"write must be one of {WRITE_MODES}")
        elif kind == "grade" and value not in GRADE_MODES:
            raise ValueError(f"grade must be one of {GRADE_MODES}")
        if ttl is None:
            changes = {"allow": {"allow": g.allow + ([value] if value not in g.allow else [])},
                       "files": {"files": g.files + ([value] if value not in g.files else [])},
                       "files_write": {"files_write": g.files_write + ([value] if value not in g.files_write else [])},
                       "files_delete": {"files_delete": g.files_delete + ([value] if value not in g.files_delete else [])},
                       "repos": {"repos": g.repos + ([value] if value not in g.repos else [])},
                       "delete": {"deletes": g.deletes + ([value] if value not in g.deletes else [])},
                       "albums": {"albums": g.albums + ([value] if value not in g.albums else [])},
                       "ceiling": {"ceiling": value}, "write": {"write": value}, "system": {"system": True},
                       "modules": {"modules": g.modules + ([value] if value not in g.modules else [])},
                       "grade": {"grade": value}}[kind]
            self.update(owner, grant_id, **changes)
            return
        with self.lock:
            self.db.execute("insert into elevations values (?,?,?,?,?,?,?)",
                            (_new_id("e_"), grant_id, kind, value, time.time() + ttl, time.time(), reason[:300]))
            self.db.commit()

    def elevations(self, grant_id: str) -> list[dict]:
        with self.lock:
            rows = self.db.execute("select * from elevations where grant_id = ? and (expires is null or expires > ?)"
                                   " order by created", (grant_id, time.time())).fetchall()
        return [dict(r) for r in rows]

    def drop_elevation(self, owner: str, elevation_id: str) -> None:
        with self.lock:
            self.db.execute("delete from elevations where id = ? and grant_id in (select id from grants where owner = ?)",
                            (elevation_id, owner))
            self.db.commit()

    def _elevate(self, g: Grant) -> None:
        rank = {m: i for i, m in enumerate(WRITE_MODES)}
        grank = {m: i for i, m in enumerate(GRADE_MODES)}
        for e in self.elevations(g.id):
            if e["kind"] == "allow" and e["value"] not in g.allow:
                g.allow = g.allow + [e["value"]]
            elif e["kind"] in ("files", "files_write", "files_delete", "repos", "albums", "modules") and e["value"] not in getattr(g, e["kind"]):
                setattr(g, e["kind"], getattr(g, e["kind"]) + [e["value"]])
            elif e["kind"] == "ceiling":
                g.ceiling = "private"
            elif e["kind"] == "write" and rank.get(e["value"], 0) > rank.get(g.write, 0):
                g.write = e["value"]
            elif e["kind"] == "system":
                g.system = True
            elif e["kind"] == "delete" and e["value"] not in g.deletes:
                g.deletes = g.deletes + [e["value"]]
            elif e["kind"] == "grade" and grank.get(e["value"], 0) > grank.get(g.grade, 0):
                g.grade = e["value"]

    def owners_with_grants(self) -> list[str]:
        with self.lock:
            return [r["owner"] for r in self.db.execute("select distinct owner from grants where revoked is null")]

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

    # ── MCP efficiency telemetry ──

    def record_metric(self, owner: str, grant_id: str | None, tool: str, chars_in: int,
                      chars_out: int, est_tokens_out: int, latency_ms: int, ok: bool = True) -> None:
        with self.lock:
            self.db.execute(
                "insert into mcp_metrics (ts, owner, grant_id, tool, chars_in, chars_out, est_tokens_out, latency_ms, ok)"
                " values (?,?,?,?,?,?,?,?,?)",
                (time.time(), owner, grant_id, tool[:60], max(0, int(chars_in)), max(0, int(chars_out)),
                 max(0, int(est_tokens_out)), max(0, int(latency_ms)), 1 if ok else 0),
            )
            self.db.commit()

    def metrics_summary(self, owner: str, days: int = 30, grant_id: str | None = None) -> dict:
        days = max(1, min(int(days or 30), AUDIT_DAYS))
        since = time.time() - days * 86400
        where = "where owner = ? and ts >= ?"
        args: list = [owner, since]
        if grant_id:
            where += " and grant_id = ?"
            args.append(grant_id)

        with self.lock:
            tot = self.db.execute(
                f"select count(*) as calls, coalesce(sum(est_tokens_out), 0) as tokens_out,"
                f" coalesce(avg(est_tokens_out), 0) as avg_tokens_out,"
                f" coalesce(avg(latency_ms), 0) as avg_latency_ms,"
                f" coalesce(sum(case when ok = 0 then 1 else 0 end), 0) as errors"
                f" from mcp_metrics {where}",
                args,
            ).fetchone()
            by_tool = self.db.execute(
                f"select tool, count(*) as calls, coalesce(sum(est_tokens_out), 0) as tokens_out,"
                f" coalesce(avg(est_tokens_out), 0) as avg_tokens_out,"
                f" coalesce(avg(latency_ms), 0) as avg_latency_ms"
                f" from mcp_metrics {where} group by tool order by tokens_out desc",
                args,
            ).fetchall()
            by_grant = self.db.execute(
                f"select grant_id, count(*) as calls, coalesce(sum(est_tokens_out), 0) as tokens_out,"
                f" coalesce(avg(est_tokens_out), 0) as avg_tokens_out"
                f" from mcp_metrics {where} group by grant_id order by tokens_out desc",
                args,
            ).fetchall()
            by_day = self.db.execute(
                f"select strftime('%Y-%m-%d', ts, 'unixepoch') as day, count(*) as calls,"
                f" coalesce(sum(est_tokens_out), 0) as tokens_out,"
                f" coalesce(avg(est_tokens_out), 0) as avg_tokens_out"
                f" from mcp_metrics {where} group by day order by day asc",
                args,
            ).fetchall()
            grant_names = {g.id: g.name for g in self.list(owner)}

        tool_counts = {r["tool"]: r["calls"] for r in by_tool}
        entry_calls = tool_counts.get("task_context", 0) + tool_counts.get("overview", 0)
        return {
            "days": days,
            "calls": tot["calls"],
            "tokens_out": int(tot["tokens_out"]),
            "avg_tokens_out": round(float(tot["avg_tokens_out"]), 1),
            "avg_latency_ms": round(float(tot["avg_latency_ms"]), 1),
            "errors": int(tot["errors"]),
            "task_context_share": round(tool_counts.get("task_context", 0) / entry_calls, 3) if entry_calls else None,
            "by_tool": [
                {"tool": r["tool"], "calls": r["calls"], "tokens_out": int(r["tokens_out"]),
                 "avg_tokens_out": round(float(r["avg_tokens_out"]), 1),
                 "avg_latency_ms": round(float(r["avg_latency_ms"]), 1)}
                for r in by_tool
            ],
            "by_grant": [
                {"grant_id": r["grant_id"], "name": grant_names.get(r["grant_id"], r["grant_id"] or "owner"),
                 "calls": r["calls"], "tokens_out": int(r["tokens_out"]),
                 "avg_tokens_out": round(float(r["avg_tokens_out"]), 1)}
                for r in by_grant
            ],
            "by_day": [
                {"day": r["day"], "calls": r["calls"], "tokens_out": int(r["tokens_out"]),
                 "avg_tokens_out": round(float(r["avg_tokens_out"]), 1)}
                for r in by_day
            ],
        }
