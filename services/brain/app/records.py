"""Records: numbers that come back every day (a weigh-in, a meal, a gym set), kept in a table
instead of Markdown.

A series hangs from a note. The note declares its fields in a `records:` header, and the note
explains and interprets while the entries hold the numbers:

    records:
      kg: number
      note: text?

Field types: `number`, `integer`, `text`, `bool`, `date` (YYYY-MM-DD), `time` (HH:MM), `photo`
(a Store path), or a choice written `a|b|c`. A `?` at the end makes the field optional.

Entries belong to the note by its id, so moving or renaming the note keeps them. Who may read or
log them is whoever may read or change the note. Every change to an entry (added, corrected,
deleted, restored) is kept with what it was before, so any of them can be undone.

An entry can carry a `key`: its id where it came from (a HealthKit sample's UUID). Sending the same
key again updates that entry instead of adding a second one, and the source can delete by key, so
a device that syncs the same measurement twice never duplicates it.
"""

from __future__ import annotations

import base64
import json
import os
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta

SCHEMA = """
create table if not exists records (
    id text primary key,
    owner text not null,
    note_id text not null,
    at text not null,
    data text not null,
    by text not null,
    created real not null,
    updated real,
    deleted real
);
create index if not exists records_note_at on records(owner, note_id, at);
create table if not exists record_changes (
    id integer primary key autoincrement,
    owner text not null,
    record_id text not null,
    note_id text not null,
    ts real not null,
    by text not null,
    action text not null,
    before text,
    after text
);
create index if not exists record_changes_note on record_changes(owner, note_id, ts);
"""

TYPES = ("number", "integer", "text", "bool", "date", "time", "photo")
GROUPS = ("day", "week", "month")
_NAME = re.compile(r"[a-z][a-z0-9_]{0,31}\Z")
_TEXT_MAX = 2000
MAX_FIELDS = 24
AT_FORMAT = "%Y-%m-%dT%H:%M"


class RecordError(ValueError):
    """A record or a `records:` header that doesn't hold up; the message is safe to show."""


@dataclass(frozen=True)
class Field:
    name: str
    type: str                 # one of TYPES, or "choice"
    optional: bool = False
    choices: tuple[str, ...] = ()

    @property
    def spec(self) -> str:
        base = "|".join(self.choices) if self.type == "choice" else self.type
        return base + ("?" if self.optional else "")

    @property
    def numeric(self) -> bool:
        return self.type in ("number", "integer")


def parse_fields(value) -> list[Field]:
    """The fields a `records:` header declares. Raises RecordError saying what's wrong."""
    if not isinstance(value, dict) or not value:
        raise RecordError("`records:` must map each field to its type, e.g. `records: {kg: number, note: 'text?'}` (quote a type ending in ?, or one field per line).")
    if len(value) > MAX_FIELDS:
        raise RecordError(f"`records:` can have at most {MAX_FIELDS} fields.")
    out = []
    for name, spec in value.items():
        name = str(name).strip()
        if not _NAME.match(name):
            raise RecordError(f"`records:` field `{name}`: use lowercase letters, digits and `_`, starting with a letter.")
        spec = str(spec if spec is not None else "").strip()
        optional = spec.endswith("?")
        spec = spec.rstrip("?").strip()
        if "|" in spec:
            choices = tuple(c.strip() for c in spec.split("|") if c.strip())
            if len(choices) < 2:
                raise RecordError(f"`records:` field `{name}`: a choice needs at least two options (`a|b`).")
            out.append(Field(name, "choice", optional, choices))
        elif spec in TYPES:
            out.append(Field(name, spec, optional))
        else:
            raise RecordError(f"`records:` field `{name}`: `{spec}` isn't a type "
                              f"(one of {', '.join(TYPES)}, or a choice `a|b|c`; `?` makes it optional).")
    return out


def fields_text(fields: list[Field]) -> str:
    return ", ".join(f"{f.name}: {f.spec}" for f in fields)


def _clean_value(f: Field, v):
    if f.type == "number":
        if isinstance(v, bool):
            raise RecordError(f"`{f.name}` must be a number.")
        try:
            n = float(str(v).replace(",", ".")) if isinstance(v, str) else float(v)
        except (TypeError, ValueError):
            raise RecordError(f"`{f.name}` must be a number, not {v!r}.") from None
        if n != n or n in (float("inf"), float("-inf")):
            raise RecordError(f"`{f.name}` must be a finite number.")
        return int(n) if n.is_integer() and abs(n) < 2 ** 53 else round(n, 6)
    if f.type == "integer":
        if isinstance(v, bool):
            raise RecordError(f"`{f.name}` must be a whole number.")
        try:
            n = float(v)
        except (TypeError, ValueError):
            raise RecordError(f"`{f.name}` must be a whole number, not {v!r}.") from None
        if not n.is_integer():
            raise RecordError(f"`{f.name}` must be a whole number, not {v!r}.")
        return int(n)
    if f.type == "bool":
        if isinstance(v, bool):
            return v
        s = str(v).strip().lower()
        if s in ("true", "yes", "sí", "si", "1"):
            return True
        if s in ("false", "no", "0"):
            return False
        raise RecordError(f"`{f.name}` must be true or false.")
    s = str(v).strip()
    if f.type == "date":
        try:
            return date.fromisoformat(s[:10]).isoformat()
        except ValueError:
            raise RecordError(f"`{f.name}` must be a date (YYYY-MM-DD).") from None
    if f.type == "time":
        m = re.fullmatch(r"(\d{1,2}):(\d{2})", s)
        if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
            raise RecordError(f"`{f.name}` must be a time (HH:MM).")
        return f"{int(m.group(1)):02d}:{m.group(2)}"
    if f.type == "choice":
        for c in f.choices:
            if s.lower() == c.lower():
                return c
        raise RecordError(f"`{f.name}` must be one of {', '.join(f.choices)}, not {s!r}.")
    if f.type == "photo":
        s = s.removeprefix("store:").strip().strip("/")
        if not s or ".." in s.split("/"):
            raise RecordError(f"`{f.name}` must be a Store path (e.g. `store:me/routine/food/lunch.jpg`).")
        return "store:" + s
    if len(s) > _TEXT_MAX:
        raise RecordError(f"`{f.name}` is too long (at most {_TEXT_MAX} characters).")
    return s


def clean(fields: list[Field], data: dict, partial: bool = False) -> dict:
    """`data` checked against the fields: values converted to their type, unknown or missing ones refused.
    `partial` (a correction) only checks the fields given; `None` there removes an optional field."""
    if not isinstance(data, dict) or not data:
        raise RecordError("An entry needs its values, e.g. {\"kg\": 87.9}.")
    known = {f.name: f for f in fields}
    unknown = [k for k in data if k not in known]
    if unknown:
        raise RecordError(f"Unknown field(s) {', '.join(map(str, unknown))}. This series has: {fields_text(fields)}.")
    out = {}
    for name, v in data.items():
        f = known[name]
        if v is None or (isinstance(v, str) and not v.strip()):
            if not f.optional:
                raise RecordError(f"`{name}` is required.")
            out[name] = None
            continue
        out[name] = _clean_value(f, v)
    if not partial:
        missing = [f.name for f in fields if not f.optional and f.name not in out]
        if missing:
            raise RecordError(f"Missing field(s) {', '.join(missing)}. This series has: {fields_text(fields)}.")
        out = {k: v for k, v in out.items() if v is not None}
    return out


def parse_at(value: str | None, now: datetime | None = None) -> str:
    """When an entry happened, as local `YYYY-MM-DDTHH:MM`. Accepts a date, a date and time, an ISO
    time with an offset (converted to local time), `HH:MM` (today) or nothing (now)."""
    now = now or datetime.now()
    s = str(value or "").strip()
    if not s or s.lower() == "now":
        return now.strftime(AT_FORMAT)
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", s)
    if m:
        if int(m.group(1)) > 23 or int(m.group(2)) > 59:
            raise RecordError(f"`at`: {s!r} isn't a time.")
        return f"{now.date().isoformat()}T{int(m.group(1)):02d}:{m.group(2)}"
    try:
        dt = datetime.fromisoformat(s.replace(" ", "T", 1).replace("Z", "+00:00"))
    except ValueError:
        raise RecordError("`at` must be a date (2026-12-14), a date and time (2026-12-14 07:45), "
                          "a time today (07:45) or empty for now.") from None
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    if len(s) <= 10:
        dt = dt.replace(hour=12, minute=0)  # a day without a time sits at midday
    return dt.strftime(AT_FORMAT)


def parse_since(value: str | None, today: date | None = None) -> str | None:
    """A range start: `30d`, `8w`, `6m`, `1y`, a date, or nothing (no limit)."""
    s = str(value or "").strip().lower()
    if not s:
        return None
    today = today or date.today()
    m = re.fullmatch(r"(\d{1,4})\s*([dwmy])", s)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        days = {"d": 1, "w": 7, "m": 30, "y": 365}[unit] * n
        return (today - timedelta(days=max(days - 1, 0))).isoformat()
    try:
        return date.fromisoformat(s[:10]).isoformat()
    except ValueError:
        raise RecordError("`since` must be like `30d`, `8w`, `6m`, `1y` or a date (YYYY-MM-DD).") from None


def parse_until(value: str | None) -> str | None:
    s = str(value or "").strip()
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10]).isoformat() + "T23:59"
    except ValueError:
        raise RecordError("`until` must be a date (YYYY-MM-DD).") from None


def bucket(at: str, group: str) -> str:
    if group == "day":
        return at[:10]
    if group == "month":
        return at[:7]
    y, w, _ = date.fromisoformat(at[:10]).isocalendar()
    return f"{y}-W{w:02d}"


def summarize(entries: list[dict], fields: list[Field], group: str) -> list[dict]:
    """Entries grouped by day, ISO week or month, oldest first: how many, and avg/min/max/sum of
    each numeric field; for a choice field, how many of each option."""
    if group not in GROUPS:
        raise RecordError(f"`group` must be one of {', '.join(GROUPS)}.")
    buckets: dict[str, list[dict]] = {}
    for e in sorted(entries, key=lambda e: e["at"]):
        buckets.setdefault(bucket(e["at"], group), []).append(e)
    out = []
    for key, items in buckets.items():
        row: dict = {"period": key, "count": len(items), "from": items[0]["at"], "to": items[-1]["at"], "fields": {}}
        for f in fields:
            vals = [e["data"][f.name] for e in items if e["data"].get(f.name) is not None]
            if not vals:
                continue
            if f.numeric:
                row["fields"][f.name] = {"avg": round(sum(vals) / len(vals), 3), "min": min(vals), "max": max(vals),
                                         "sum": round(sum(vals), 3), "n": len(vals)}
            elif f.type in ("choice", "bool"):
                counts: dict[str, int] = {}
                for v in vals:
                    counts[str(v).lower()] = counts.get(str(v).lower(), 0) + 1
                row["fields"][f.name] = {"counts": counts}
        out.append(row)
    return out


def _new_id() -> str:
    return "r_" + base64.b32encode(os.urandom(10)).decode().lower().rstrip("=")


def _row(r) -> dict:
    return {"id": r["id"], "at": r["at"], "data": json.loads(r["data"]), "by": r["by"],
            "created": r["created"], "updated": r["updated"], "key": r["key"] if "key" in r.keys() else None}


class Records:
    """The table of entries for every account, in `brain.db`."""

    def __init__(self, db: sqlite3.Connection, lock: threading.RLock):
        self.db, self.lock = db, lock
        with lock:
            db.executescript(SCHEMA)
            if "key" not in {r[1] for r in db.execute("pragma table_info(records)")}:
                db.execute("alter table records add column key text")
            db.execute("create unique index if not exists records_key on records(owner, note_id, key) where key is not null")
            db.commit()

    def _change(self, owner: str, rid: str, note_id: str, by: str, action: str, before, after) -> None:
        self.db.execute(
            "insert into record_changes (owner, record_id, note_id, ts, by, action, before, after) values (?,?,?,?,?,?,?,?)",
            (owner, rid, note_id, time.time(), by, action,
             json.dumps(before, ensure_ascii=False) if before is not None else None,
             json.dumps(after, ensure_ascii=False) if after is not None else None))

    def add(self, owner: str, note_id: str, at: str, data: dict, by: str, key: str | None = None) -> dict:
        """A new entry; with a `key` already in this series, that entry is updated (or brought back
        if it was deleted) instead. The answer's `action` says which: added, updated or unchanged."""
        now = time.time()
        with self.lock:
            if key:
                r = self.db.execute("select * from records where owner = ? and note_id = ? and key = ?",
                                    (owner, note_id, key)).fetchone()
                if r is not None:
                    before = None if r["deleted"] else {"at": r["at"], "data": json.loads(r["data"])}
                    after = {"at": at, "data": data}
                    if before == after:
                        return _row(r) | {"action": "unchanged"}
                    self.db.execute("update records set at = ?, data = ?, by = ?, updated = ?, deleted = null where id = ?",
                                    (at, json.dumps(data, ensure_ascii=False), by, now, r["id"]))
                    self._change(owner, r["id"], note_id, by, "edit" if before else "add", before, after)
                    self.db.commit()
                    r = self.db.execute("select * from records where id = ?", (r["id"],)).fetchone()
                    return _row(r) | {"action": "updated"}
            rid = _new_id()
            self.db.execute("insert into records (id, owner, note_id, at, data, by, created, key) values (?,?,?,?,?,?,?,?)",
                            (rid, owner, note_id, at, json.dumps(data, ensure_ascii=False), by, now, key))
            self._change(owner, rid, note_id, by, "add", None, {"at": at, "data": data})
            self.db.commit()
        return {"id": rid, "at": at, "data": data, "by": by, "created": now, "updated": None, "key": key, "action": "added"}

    def by_key(self, owner: str, note_id: str, key: str) -> dict | None:
        with self.lock:
            r = self.db.execute("select * from records where owner = ? and note_id = ? and key = ? and deleted is null",
                                (owner, note_id, key)).fetchone()
        return _row(r) if r else None

    def get(self, owner: str, rid: str, with_deleted: bool = False) -> tuple[str, dict] | None:
        """(note id, entry) for an entry of this owner, or None."""
        with self.lock:
            r = self.db.execute("select * from records where id = ? and owner = ?", (rid, owner)).fetchone()
        if r is None or (r["deleted"] and not with_deleted):
            return None
        return r["note_id"], _row(r)

    def update(self, owner: str, rid: str, by: str, at: str | None = None, data: dict | None = None) -> dict:
        with self.lock:
            r = self.db.execute("select * from records where id = ? and owner = ? and deleted is null",
                                (rid, owner)).fetchone()
            if r is None:
                raise KeyError(rid)
            before = {"at": r["at"], "data": json.loads(r["data"])}
            merged = dict(before["data"])
            for k, v in (data or {}).items():
                if v is None:
                    merged.pop(k, None)
                else:
                    merged[k] = v
            after = {"at": at or r["at"], "data": merged}
            self.db.execute("update records set at = ?, data = ?, updated = ? where id = ?",
                            (after["at"], json.dumps(merged, ensure_ascii=False), time.time(), rid))
            self._change(owner, rid, r["note_id"], by, "edit", before, after)
            self.db.commit()
            r = self.db.execute("select * from records where id = ?", (rid,)).fetchone()
        return _row(r)

    def delete(self, owner: str, rid: str, by: str) -> dict:
        with self.lock:
            r = self.db.execute("select * from records where id = ? and owner = ? and deleted is null",
                                (rid, owner)).fetchone()
            if r is None:
                raise KeyError(rid)
            self.db.execute("update records set deleted = ? where id = ?", (time.time(), rid))
            self._change(owner, rid, r["note_id"], by, "delete", {"at": r["at"], "data": json.loads(r["data"])}, None)
            self.db.commit()
        return _row(r)

    def list(self, owner: str, note_id: str, since: str | None = None, until: str | None = None,
             limit: int | None = None, newest_first: bool = True) -> list[dict]:
        sql = "select * from records where owner = ? and note_id = ? and deleted is null"
        args: list = [owner, note_id]
        if since:
            sql += " and at >= ?"
            args.append(since)
        if until:
            sql += " and at <= ?"
            args.append(until)
        sql += " order by at " + ("desc" if newest_first else "asc") + ", created " + ("desc" if newest_first else "asc")
        if limit:
            sql += " limit ?"
            args.append(int(limit))
        with self.lock:
            rows = self.db.execute(sql, args).fetchall()
        return [_row(r) for r in rows]

    def stats(self, owner: str, note_ids: list[str]) -> dict[str, dict]:
        """For each note id: how many entries and the latest one."""
        if not note_ids:
            return {}
        out: dict[str, dict] = {}
        marks = ",".join("?" * len(note_ids))
        with self.lock:
            for r in self.db.execute(
                    f"select note_id, count(*) n, max(at) last from records where owner = ? and deleted is null"
                    f" and note_id in ({marks}) group by note_id", (owner, *note_ids)):
                out[r["note_id"]] = {"count": r["n"], "last": r["last"]}
            for nid, s in out.items():
                r = self.db.execute("select * from records where owner = ? and note_id = ? and deleted is null"
                                    " order by at desc, created desc limit 1", (owner, nid)).fetchone()
                s["latest"] = _row(r) if r else None
        return out

    def changes(self, owner: str, note_id: str, limit: int = 50) -> list[dict]:
        with self.lock:
            rows = self.db.execute("select * from record_changes where owner = ? and note_id = ? order by ts desc, id desc"
                                   " limit ?", (owner, note_id, limit)).fetchall()
        return [{"id": r["id"], "record": r["record_id"], "ts": r["ts"], "by": r["by"], "action": r["action"],
                 "before": json.loads(r["before"]) if r["before"] else None,
                 "after": json.loads(r["after"]) if r["after"] else None} for r in rows]

    def change(self, owner: str, change_id: int) -> dict | None:
        with self.lock:
            r = self.db.execute("select * from record_changes where owner = ? and id = ?", (owner, change_id)).fetchone()
        if r is None:
            return None
        return {"id": r["id"], "record": r["record_id"], "note_id": r["note_id"], "action": r["action"],
                "before": json.loads(r["before"]) if r["before"] else None,
                "after": json.loads(r["after"]) if r["after"] else None}

    def undo(self, owner: str, change_id: int, by: str) -> dict:
        """Put an entry back as it was before a change: an addition is deleted, a correction reverted,
        a deletion restored. The undo is itself a change, so it can be undone too."""
        c = self.change(owner, change_id)
        if c is None:
            raise KeyError(change_id)
        rid, nid = c["record"], c["note_id"]
        with self.lock:
            r = self.db.execute("select * from records where id = ? and owner = ?", (rid, owner)).fetchone()
            if r is None:
                raise KeyError(change_id)
            now_state = None if r["deleted"] else {"at": r["at"], "data": json.loads(r["data"])}
            target = c["before"]
            if target is None:  # undoing an addition
                self.db.execute("update records set deleted = ? where id = ?", (time.time(), rid))
            else:
                self.db.execute("update records set at = ?, data = ?, updated = ?, deleted = null where id = ?",
                                (target["at"], json.dumps(target["data"], ensure_ascii=False), time.time(), rid))
            self._change(owner, rid, nid, by, "undo", now_state, target)
            self.db.commit()
        return {"record": rid, "state": target}
