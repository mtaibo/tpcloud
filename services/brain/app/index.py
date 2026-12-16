"""The index: what's in the vault, in SQLite, for fast search, lists, links and the graph.

It can always be thrown away and rebuilt from the vault; the vault is the truth.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from pathlib import Path

from . import notes as N
from .vault import Vault

SCHEMA = """
create table if not exists notes (
    path text primary key,
    id text,
    title text not null,
    type text not null,
    tags text not null default '[]',
    sensitivity text not null,
    summary text not null default '',
    created text,
    updated text,
    by text,
    mtime real not null,
    words integer not null default 0,
    status text not null default 'current',
    superseded_by text,
    due text,
    sources text not null default '[]',
    label text not null default '',
    task_state text,
    priority text,
    project text,
    records text,
    calendar text
);
create index if not exists notes_id on notes(id);
create table if not exists links (
    src text not null,
    target text not null,
    dst text
);
create index if not exists links_src on links(src);
create index if not exists links_dst on links(dst);
create virtual table if not exists notes_fts using fts5(
    path unindexed, title, summary, tags, body,
    tokenize = 'unicode61 remove_diacritics 2'
);
create table if not exists meta (key text primary key, value text);
"""

_WORD = re.compile(r"\w+", re.U)


class Index:
    def __init__(self, file: Path, vault: Vault):
        self.vault = vault
        self.lock = threading.RLock()
        self.generation = 0  # goes up on every sync: what caches built from the index key on
        self.db = sqlite3.connect(str(file), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("pragma journal_mode=wal")
        cols = {r["name"] for r in self.db.execute("pragma table_info(notes)")}
        if cols and not {"status", "due", "sources", "label", "task_state", "priority", "project", "records", "calendar"} <= cols:
            # An index made before newer columns existed: it's only a cache, so make it again.
            self.db.executescript("drop table notes; drop table links; drop table notes_fts; delete from meta;")
        self.db.executescript(SCHEMA)
        self.sync()

    # ── keeping it in step ──

    def sync(self, paths: list[str] | None = None) -> None:
        """Bring the index up to date: the given paths, or every file whose mtime changed."""
        with self.lock:
            self.generation += 1
            known = {r["path"]: r["mtime"] for r in self.db.execute("select path, mtime from notes")}
            if paths is None:
                present = set(self.vault.files())
                todo = [p for p in present if self.vault.mtime(p) != known.get(p)]
                gone = [p for p in known if p not in present]
            else:
                todo = [p for p in paths if p.endswith(".md") and self.vault.exists(p)]
                gone = [p for p in paths if p.endswith(".md") and not self.vault.exists(p)]
            if not todo and not gone:
                return
            for p in gone:
                self._drop(p)
            for p in todo:
                text = self.vault.read(p)
                if text is None:
                    self._drop(p)
                else:
                    self._put(N.parse(p, text), self.vault.mtime(p))
            self._resolve_links()
            self.db.execute("insert or replace into meta values ('head', ?)", (self.vault.head() or "",))
            self.db.commit()

    def _drop(self, path: str) -> None:
        self.db.execute("delete from notes where path = ?", (path,))
        self.db.execute("delete from notes_fts where path = ?", (path,))
        self.db.execute("delete from links where src = ?", (path,))

    def _put(self, note: N.Note, mtime: float) -> None:
        self._drop(note.path)
        m = note.meta
        self.db.execute(
            "insert into notes values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (note.path, m.get("id"), note.title, note.type, json.dumps(note.tags, ensure_ascii=False),
             note.sensitivity, note.summary, _s(m.get("created")), _s(m.get("updated")), _s(m.get("by")),
             mtime, len(_WORD.findall(note.body)), note.status, _s(m.get("superseded_by")), note.due,
             json.dumps(note.sources, ensure_ascii=False), note.label, note.task_state, note.priority, note.project,
             json.dumps(m["records"], ensure_ascii=False, default=str) if isinstance(m.get("records"), dict) else None,
             json.dumps(m["calendar"], ensure_ascii=False, default=str) if "calendar" in m and m["calendar"] not in (None, False) else None),
        )
        self.db.execute(
            "insert into notes_fts (path, title, summary, tags, body) values (?,?,?,?,?)",
            (note.path, note.title, note.summary, " ".join(note.tags), note.body),
        )
        for target in dict.fromkeys(note.links()):
            self.db.execute("insert into links (src, target) values (?, ?)", (note.path, target))

    def _resolve_links(self) -> None:
        rows = self.db.execute("select path, id, title from notes").fetchall()
        by_path = {r["path"]: r["path"] for r in rows}
        by_bare = {r["path"].removesuffix(".md"): r["path"] for r in rows}
        by_id = {r["id"]: r["path"] for r in rows if r["id"]}
        by_title: dict[str, str] = {}
        by_stem: dict[str, str] = {}
        for r in rows:
            by_title.setdefault(r["title"].lower(), r["path"])
            stem = r["path"].rsplit("/", 1)[-1].removesuffix(".md").lower()
            by_stem.setdefault(stem, r["path"])
        updates = []
        for link in self.db.execute("select rowid, target from links").fetchall():
            t = link["target"].strip().strip("/")
            old = N.legacy_path(t)
            dst = (by_path.get(t) or by_bare.get(t) or by_path.get(N.folder_note(t))
                   or by_path.get(old) or by_bare.get(old)
                   or by_id.get(t) or by_title.get(t.lower()) or by_stem.get(t.lower()))
            updates.append((dst, link["rowid"]))
        self.db.executemany("update links set dst = ? where rowid = ?", updates)

    # ── questions ──

    def all(self) -> list[sqlite3.Row]:
        with self.lock:
            return self.db.execute("select * from notes order by path").fetchall()

    def get(self, path: str) -> sqlite3.Row | None:
        with self.lock:
            return self.db.execute("select * from notes where path = ?", (path,)).fetchone()

    def find(self, ref: str) -> str | None:
        """A note's path from a path, a path without `.md`, an id, a title or a file name."""
        ref = ref.strip().strip("/")
        if not ref:
            return None
        old = N.legacy_path(ref)
        with self.lock:
            for sql, arg in (
                ("select path from notes where path = ?", ref),
                ("select path from notes where path = ?", ref + ".md"),
                ("select path from notes where path = ?", N.folder_note(ref)),
                ("select path from notes where path = ?", old),
                ("select path from notes where path = ?", old + ".md"),
                ("select path from notes where id = ?", ref),
                ("select path from notes where lower(title) = lower(?) order by length(path)", ref),
                ("select path from notes where path like ? order by length(path)", "%/" + ref.removesuffix(".md") + ".md"),
            ):
                row = self.db.execute(sql, (arg,)).fetchone()
                if row:
                    return row["path"]
        return None

    def links_from(self, path: str) -> list[sqlite3.Row]:
        with self.lock:
            return self.db.execute("select target, dst from links where src = ?", (path,)).fetchall()

    def links_to(self, path: str) -> list[str]:
        with self.lock:
            return [r["src"] for r in self.db.execute("select distinct src from links where dst = ?", (path,))]

    def all_links(self) -> list[sqlite3.Row]:
        with self.lock:
            return self.db.execute("select src, dst from links where dst is not null").fetchall()

    def search(self, query: str, sensitivities: list[str], limit: int = 200, any_word: bool = False) -> list[sqlite3.Row]:
        match = fts_query(query, any_word)
        if not match:
            return []
        marks = ",".join("?" * len(sensitivities))
        with self.lock:
            return self.db.execute(
                f"""select n.*, snippet(notes_fts, 4, '**', '**', '…', 24) as snippet,
                           bm25(notes_fts, 0, 10.0, 4.0, 4.0, 1.0) as rank
                    from notes_fts join notes n on n.path = notes_fts.path
                    where notes_fts match ? and n.sensitivity in ({marks})
                    order by (n.status = 'superseded'), rank limit ?""",
                (match, *sensitivities, limit),
            ).fetchall()


def fts_query(text: str, any_word: bool = False) -> str:
    """User text → an FTS5 query: every word (or, with any_word, any of them) as a prefix, in any field."""
    words = [w for w in _WORD.findall(text) if len(w) > 1][:16]
    return (" OR " if any_word else " ").join(f'"{w}"*' for w in words)


def _s(value) -> str | None:
    return None if value is None else str(value)
