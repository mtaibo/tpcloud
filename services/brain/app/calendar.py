"""The calendar: events, one-off or repeating, in calendars that are notes.

A note with a `calendar:` header is a calendar (`calendar: {color: purple}`); its sensitivity and
branch decide who sees and changes its events, as with records. The events live here, in
`brain.db`:

- a title, a `kind` (study, gym, medical…), a start and an end in local time (`YYYY-MM-DDTHH:MM`), or
  whole days (`all_day`, dates, the end inclusive), a place, notes, and `checkpoint` (Alfred checks
  in when it starts);
- `repeat`: `{freq: daily|weekly|monthly, every: 1, days: [mon, wed], until: YYYY-MM-DD}` and `skip`,
  the dates of occurrences that don't happen;
- changing one occurrence makes an override (`series` + `occurrence`) and skips that date in the
  series; changing it from a date on ends the series the day before and starts a new one.

Every change is kept with what it was before, so it can be undone. The feed (`feed_ics`) is the same
calendars as an iCalendar file for Apple Calendar and others, through a private link.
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
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

SCHEMA = """
create table if not exists cal_events (
    id text primary key,
    owner text not null,
    note_id text not null,
    title text not null,
    kind text not null default 'other',
    start text not null,
    end text not null,
    all_day integer not null default 0,
    location text not null default '',
    notes text not null default '',
    checkpoint integer not null default 0,
    repeat text,
    skip text not null default '[]',
    series text,
    occurrence text,
    by text not null,
    created real not null,
    updated real,
    deleted real
);
create index if not exists cal_events_owner on cal_events(owner, deleted);
create table if not exists cal_changes (
    id integer primary key autoincrement,
    owner text not null,
    event_id text not null,
    ts real not null,
    by text not null,
    action text not null,
    before text,
    after text
);
create index if not exists cal_changes_owner on cal_changes(owner, ts);
create table if not exists cal_feeds (
    id text primary key,
    owner text not null,
    token_hash text not null unique,
    name text not null,
    calendars text not null default '[]',
    created real not null,
    revoked real,
    last_fetch real
);
"""

COLORS = ("blue", "green", "orange", "red", "purple", "pink", "teal", "indigo", "yellow", "gray", "mint", "cyan")
KINDS = ("study", "gym", "class", "exam", "work", "medical", "appointment", "social", "errand", "rest",
         "routine", "travel", "other")
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
FREQS = ("daily", "weekly", "monthly")
FIELDS = ("title", "kind", "start", "end", "all_day", "location", "notes", "checkpoint", "repeat", "skip")
FEED_BACK, FEED_AHEAD = 60, 180
MAX_RANGE = 400


class CalendarError(ValueError):
    """An event or a `calendar:` header that doesn't hold up; the message is safe to show."""


def parse_header(value) -> dict:
    """What a `calendar:` header says: `{color}` (or just `true`)."""
    if value is True or value is None:
        return {"color": "blue"}
    if not isinstance(value, dict):
        raise CalendarError("`calendar:` is `{color: <colour>}` (or `true`), e.g. `calendar: {color: purple}`.")
    unknown = [k for k in value if k not in ("color",)]
    if unknown:
        raise CalendarError(f"`calendar:` only takes `color` (not {', '.join(map(str, unknown))}).")
    color = str(value.get("color") or "blue").strip().lower()
    if color not in COLORS:
        raise CalendarError(f"`calendar:` colour must be one of {', '.join(COLORS)}.")
    return {"color": color}


# ── times ──

def _date(s, field: str) -> date:
    try:
        return date.fromisoformat(str(s).strip()[:10])
    except ValueError:
        raise CalendarError(f"`{field}` must be a date (YYYY-MM-DD).") from None


def _dt(s, field: str) -> datetime:
    s = str(s or "").strip()
    try:
        dt = datetime.fromisoformat(s.replace(" ", "T", 1).replace("Z", "+00:00"))
    except ValueError:
        raise CalendarError(f"`{field}` must be a date and time, e.g. 2026-12-15 10:00.") from None
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    if len(s) <= 10:
        raise CalendarError(f"`{field}` needs a time too (or make the event `all_day`).")
    return dt.replace(second=0, microsecond=0)


def fmt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M")


def clean_times(start, end, all_day: bool) -> tuple[str, str]:
    """(start, end) as stored: dates for a whole-day event (end inclusive), local times otherwise.
    `end` may be just `HH:MM` (that day) and defaults to an hour after a timed start."""
    if all_day:
        s = _date(start, "start")
        e = _date(end, "end") if end else s
        if e < s:
            raise CalendarError("`end` is before `start`.")
        if (e - s).days > 366:
            raise CalendarError("An all-day event can't span more than 366 days.")
        return s.isoformat(), e.isoformat()
    s = _dt(start, "start")
    if not end:
        e = s + timedelta(hours=1)
    elif re.fullmatch(r"\d{1,2}:\d{2}", str(end).strip()):
        h, m = map(int, str(end).strip().split(":"))
        if h > 23 or m > 59:
            raise CalendarError("`end` isn't a time.")
        e = s.replace(hour=h, minute=m)
        if e <= s:
            e += timedelta(days=1)  # 23:00 → 01:00 ends the next day
    else:
        e = _dt(end, "end")
    if e <= s:
        raise CalendarError("`end` must be after `start`.")
    if e - s > timedelta(days=14):
        raise CalendarError("A timed event can't last more than 14 days: make it `all_day`.")
    return fmt(s), fmt(e)


def clean_repeat(value) -> dict | None:
    if value in (None, "", False, {}):
        return None
    if isinstance(value, str):
        value = {"freq": value}
    if not isinstance(value, dict):
        raise CalendarError("`repeat` is like {freq: weekly, days: [mon, wed], until: 2027-01-31}.")
    unknown = [k for k in value if k not in ("freq", "every", "days", "until")]
    if unknown:
        raise CalendarError(f"`repeat` takes freq, every, days and until (not {', '.join(map(str, unknown))}).")
    freq = str(value.get("freq") or "").strip().lower()
    if freq not in FREQS:
        raise CalendarError(f"`repeat.freq` must be one of {', '.join(FREQS)}.")
    try:
        every = int(value.get("every") or 1)
    except (TypeError, ValueError):
        raise CalendarError("`repeat.every` must be a whole number.") from None
    if not 1 <= every <= 52:
        raise CalendarError("`repeat.every` must be between 1 and 52.")
    out: dict = {"freq": freq, "every": every}
    days = value.get("days")
    if days:
        if freq != "weekly":
            raise CalendarError("`repeat.days` only goes with `freq: weekly`.")
        if isinstance(days, str):
            days = re.split(r"[,\s]+", days)
        names = []
        for d in days:
            d = str(d).strip().lower()[:3]
            if d not in DAYS:
                raise CalendarError(f"`repeat.days`: {d!r} isn't a day (mon, tue, wed, thu, fri, sat, sun).")
            if d not in names:
                names.append(d)
        out["days"] = sorted(names, key=DAYS.index)
    if value.get("until"):
        out["until"] = _date(value["until"], "repeat.until").isoformat()
    return out


def clean_skip(value) -> list[str]:
    if not value:
        return []
    if isinstance(value, str):
        value = [value]
    return sorted({_date(v, "skip").isoformat() for v in value})


def clean_kind(value) -> str:
    k = re.sub(r"[^a-z0-9_-]", "", str(value or "other").strip().lower())[:24]
    return k or "other"


# ── occurrences ──

def _row(r) -> dict:
    return {"id": r["id"], "note_id": r["note_id"], "title": r["title"], "kind": r["kind"], "start": r["start"],
            "end": r["end"], "all_day": bool(r["all_day"]), "location": r["location"], "notes": r["notes"],
            "checkpoint": bool(r["checkpoint"]), "repeat": json.loads(r["repeat"]) if r["repeat"] else None,
            "skip": json.loads(r["skip"] or "[]"), "series": r["series"], "occurrence": r["occurrence"],
            "by": r["by"], "created": r["created"], "updated": r["updated"]}


def _first_day(ev: dict) -> date:
    return date.fromisoformat(ev["start"][:10])


def _span(ev: dict) -> int:
    """How many days an occurrence covers, beyond its first (for ranges that start mid-event)."""
    return (date.fromisoformat(ev["end"][:10]) - date.fromisoformat(ev["start"][:10])).days


def occurs_on(ev: dict, d: date) -> bool:
    """Whether a repeating (or single) event starts an occurrence on day `d`."""
    d0 = _first_day(ev)
    if d < d0 or d.isoformat() in ev["skip"]:
        return False
    rep = ev["repeat"]
    if not rep:
        return d == d0
    if rep.get("until") and d.isoformat() > rep["until"]:
        return False
    every = rep.get("every", 1)
    if rep["freq"] == "daily":
        return (d - d0).days % every == 0
    if rep["freq"] == "weekly":
        days = rep.get("days") or [DAYS[d0.weekday()]]
        if DAYS[d.weekday()] not in days:
            return False
        weeks = ((d - timedelta(days=d.weekday())) - (d0 - timedelta(days=d0.weekday()))).days // 7
        return weeks % every == 0
    months = (d.year - d0.year) * 12 + d.month - d0.month
    return d.day == d0.day and months % every == 0


def occurrences(ev: dict, first: date, last: date) -> list[dict]:
    """The occurrences of an event that touch the days first..last, each with its own start and end."""
    out = []
    span = min(max(_span(ev), 0), 366)
    earliest = first - timedelta(days=span) if (first - date.min).days > span else date.min
    d = max(_first_day(ev), earliest)
    end_day = last
    if ev["repeat"] and ev["repeat"].get("until"):
        end_day = min(end_day, date.fromisoformat(ev["repeat"]["until"]))
    elif not ev["repeat"]:
        end_day = min(end_day, _first_day(ev))
    if ev["all_day"]:
        s0, length = None, timedelta(days=span)
    else:
        s0 = datetime.fromisoformat(ev["start"])
        length = datetime.fromisoformat(ev["end"]) - s0
    while d <= end_day:
        if occurs_on(ev, d):
            if ev["all_day"]:
                start, end = d.isoformat(), (d + length).isoformat()
            else:
                s = datetime.combine(d, s0.time())
                start, end = fmt(s), fmt(s + length)
            occ_id = f"{ev['id']}@{d.isoformat()}" if ev["repeat"] else ev["id"]
            out.append(ev | {"occ": occ_id, "date": d.isoformat(), "start": start, "end": end})
        d += timedelta(days=1)
    return out


def overlaps(a: dict, b: dict) -> bool:
    if a["all_day"] or b["all_day"]:
        return False
    return a["start"] < b["end"] and b["start"] < a["end"]


# ── the store ──

def _new_id(prefix: str = "e_") -> str:
    return prefix + base64.b32encode(os.urandom(10)).decode().lower().rstrip("=")


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass
class Feed:
    id: str
    name: str
    calendars: list[str]
    created: float
    last_fetch: float | None


class Calendar:
    """Events and feeds of every account, in `brain.db`."""

    def __init__(self, db: sqlite3.Connection, lock: threading.RLock):
        self.db, self.lock = db, lock
        with lock:
            db.executescript(SCHEMA)
            db.commit()

    def _change(self, owner: str, eid: str, by: str, action: str, before, after) -> None:
        self.db.execute("insert into cal_changes (owner, event_id, ts, by, action, before, after) values (?,?,?,?,?,?,?)",
                        (owner, eid, time.time(), by, action,
                         json.dumps(before, ensure_ascii=False) if before is not None else None,
                         json.dumps(after, ensure_ascii=False) if after is not None else None))

    def get(self, owner: str, eid: str) -> dict | None:
        with self.lock:
            r = self.db.execute("select * from cal_events where id = ? and owner = ? and deleted is null",
                                (eid, owner)).fetchone()
        return _row(r) if r else None

    def add(self, owner: str, note_id: str, fields: dict, by: str, series: str | None = None,
            occurrence: str | None = None) -> dict:
        eid = _new_id()
        now = time.time()
        f = fields
        with self.lock:
            self.db.execute(
                "insert into cal_events (id, owner, note_id, title, kind, start, end, all_day, location, notes, checkpoint,"
                " repeat, skip, series, occurrence, by, created) values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (eid, owner, note_id, f["title"], f["kind"], f["start"], f["end"], int(f["all_day"]), f["location"],
                 f["notes"], int(f["checkpoint"]), json.dumps(f["repeat"]) if f["repeat"] else None,
                 json.dumps(f["skip"]), series, occurrence, by, now))
            ev = _row(self.db.execute("select * from cal_events where id = ?", (eid,)).fetchone())
            self._change(owner, eid, by, "add", None, ev)
            self.db.commit()
        return ev

    def update(self, owner: str, eid: str, fields: dict, by: str, note_id: str | None = None) -> dict:
        with self.lock:
            r = self.db.execute("select * from cal_events where id = ? and owner = ? and deleted is null",
                                (eid, owner)).fetchone()
            if r is None:
                raise KeyError(eid)
            before = _row(r)
            f = fields
            self.db.execute(
                "update cal_events set note_id = ?, title = ?, kind = ?, start = ?, end = ?, all_day = ?, location = ?,"
                " notes = ?, checkpoint = ?, repeat = ?, skip = ?, by = ?, updated = ? where id = ?",
                (note_id or r["note_id"], f["title"], f["kind"], f["start"], f["end"], int(f["all_day"]), f["location"],
                 f["notes"], int(f["checkpoint"]), json.dumps(f["repeat"]) if f["repeat"] else None,
                 json.dumps(f["skip"]), by, time.time(), eid))
            after = _row(self.db.execute("select * from cal_events where id = ?", (eid,)).fetchone())
            self._change(owner, eid, by, "edit", before, after)
            self.db.commit()
        return after

    def delete(self, owner: str, eid: str, by: str) -> dict:
        """Delete an event, and the occurrences changed apart from it if it's a series."""
        with self.lock:
            r = self.db.execute("select * from cal_events where id = ? and owner = ? and deleted is null",
                                (eid, owner)).fetchone()
            if r is None:
                raise KeyError(eid)
            now = time.time()
            for x in [r, *self.db.execute("select * from cal_events where owner = ? and series = ? and deleted is null",
                                          (owner, eid)).fetchall()]:
                self.db.execute("update cal_events set deleted = ? where id = ?", (now, x["id"]))
                self._change(owner, x["id"], by, "delete", _row(x), None)
            self.db.commit()
        return _row(r)

    def overrides(self, owner: str, series: str) -> list[dict]:
        with self.lock:
            rows = self.db.execute("select * from cal_events where owner = ? and series = ? and deleted is null",
                                   (owner, series)).fetchall()
        return [_row(r) for r in rows]

    def in_notes(self, owner: str, note_ids: list[str]) -> list[dict]:
        if not note_ids:
            return []
        marks = ",".join("?" * len(note_ids))
        with self.lock:
            rows = self.db.execute(f"select * from cal_events where owner = ? and deleted is null and note_id in ({marks})",
                                   (owner, *note_ids)).fetchall()
        return [_row(r) for r in rows]

    def counts(self, owner: str) -> dict[str, int]:
        with self.lock:
            return {r[0]: r[1] for r in self.db.execute(
                "select note_id, count(*) from cal_events where owner = ? and deleted is null group by note_id", (owner,))}

    def changes(self, owner: str, limit: int = 50) -> list[dict]:
        with self.lock:
            rows = self.db.execute("select * from cal_changes where owner = ? order by ts desc, id desc limit ?",
                                   (owner, limit)).fetchall()
        return [{"id": r["id"], "event": r["event_id"], "ts": r["ts"], "by": r["by"], "action": r["action"],
                 "before": json.loads(r["before"]) if r["before"] else None,
                 "after": json.loads(r["after"]) if r["after"] else None} for r in rows]

    def undo(self, owner: str, change_id: int, by: str) -> dict:
        """Put an event back as it was before a change (an addition is deleted, a deletion restored)."""
        with self.lock:
            c = self.db.execute("select * from cal_changes where owner = ? and id = ?", (owner, change_id)).fetchone()
            if c is None:
                raise KeyError(change_id)
            r = self.db.execute("select * from cal_events where id = ? and owner = ?", (c["event_id"], owner)).fetchone()
            if r is None:
                raise KeyError(change_id)
            now_state = None if r["deleted"] else _row(r)
            before = json.loads(c["before"]) if c["before"] else None
            if before is None:
                self.db.execute("update cal_events set deleted = ? where id = ?", (time.time(), r["id"]))
            else:
                self.db.execute(
                    "update cal_events set note_id = ?, title = ?, kind = ?, start = ?, end = ?, all_day = ?, location = ?,"
                    " notes = ?, checkpoint = ?, repeat = ?, skip = ?, updated = ?, deleted = null where id = ?",
                    (before["note_id"], before["title"], before["kind"], before["start"], before["end"], int(before["all_day"]),
                     before["location"], before["notes"], int(before["checkpoint"]),
                     json.dumps(before["repeat"]) if before["repeat"] else None, json.dumps(before["skip"]), time.time(), r["id"]))
            self._change(owner, r["id"], by, "undo", now_state, before)
            self.db.commit()
        return {"event": r["id"], "state": before}

    # ── feeds ──

    def new_feed(self, owner: str, name: str, calendars: list[str]) -> tuple[Feed, str]:
        token = base64.urlsafe_b64encode(os.urandom(24)).decode().rstrip("=")
        f = Feed(id=_new_id("cf_"), name=(name or "Calendar").strip()[:80], calendars=calendars, created=time.time(),
                 last_fetch=None)
        with self.lock:
            self.db.execute("insert into cal_feeds (id, owner, token_hash, name, calendars, created) values (?,?,?,?,?,?)",
                            (f.id, owner, _hash(token), f.name, json.dumps(calendars), f.created))
            self.db.commit()
        return f, token

    def feeds(self, owner: str) -> list[Feed]:
        with self.lock:
            rows = self.db.execute("select * from cal_feeds where owner = ? and revoked is null order by created",
                                   (owner,)).fetchall()
        return [Feed(r["id"], r["name"], json.loads(r["calendars"]), r["created"], r["last_fetch"]) for r in rows]

    def revoke_feed(self, owner: str, feed_id: str) -> None:
        with self.lock:
            self.db.execute("update cal_feeds set revoked = ? where id = ? and owner = ?", (time.time(), feed_id, owner))
            self.db.commit()

    def feed_by_token(self, token: str) -> tuple[str, Feed] | None:
        with self.lock:
            r = self.db.execute("select * from cal_feeds where token_hash = ? and revoked is null", (_hash(token),)).fetchone()
            if r is None:
                return None
            self.db.execute("update cal_feeds set last_fetch = ? where id = ?", (time.time(), r["id"]))
            self.db.commit()
        return r["owner"], Feed(r["id"], r["name"], json.loads(r["calendars"]), r["created"], time.time())


# ── iCalendar ──

def _ics_text(s: str) -> str:
    """A TEXT value: escaped, every kind of line break as \\n and other control characters dropped,
    so a title can never start a line of its own (a lone CR ends a line for many readers)."""
    s = (s or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    s = s.replace("\r\n", "\n").replace("\r", "\n").replace("\u2028", "\n").replace("\u2029", "\n").replace("\n", "\\n")
    return "".join(c for c in s if c == "\t" or not (ord(c) < 32 or ord(c) == 127))


def _fold(line: str) -> str:
    """Lines longer than 75 octets continue on the next one, after a space (RFC 5545)."""
    data = line.encode()
    if len(data) <= 75:
        return line
    parts, cur = [], b""
    for ch in line:
        b = ch.encode()
        if len(cur) + len(b) > (75 if not parts else 74):
            parts.append(cur.decode())
            cur = b""
        cur += b
    parts.append(cur.decode())
    return "\r\n ".join(parts)


def _utc(local: str) -> str:
    return datetime.fromisoformat(local).astimezone().astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def ics(name: str, items: list[dict], host: str = "tpcloud") -> str:
    """Occurrences (from `occurrences`, with `calendar` filled) as one iCalendar file."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//TPCloud//Brain calendar//EN", "CALSCALE:GREGORIAN",
             "METHOD:PUBLISH", f"X-WR-CALNAME:{_ics_text(name)}", "REFRESH-INTERVAL;VALUE=DURATION:PT15M",
             "X-PUBLISHED-TTL:PT15M"]
    for o in items:
        lines += ["BEGIN:VEVENT", f"UID:{o['occ'].replace('@', '-')}@{host}", f"DTSTAMP:{stamp}"]
        if o["all_day"]:
            end = date.fromisoformat(o["end"]) + timedelta(days=1)
            lines += [f"DTSTART;VALUE=DATE:{o['start'].replace('-', '')}", f"DTEND;VALUE=DATE:{end.strftime('%Y%m%d')}"]
        else:
            lines += [f"DTSTART:{_utc(o['start'])}", f"DTEND:{_utc(o['end'])}"]
        lines.append(f"SUMMARY:{_ics_text(o['title'])}")
        if o.get("location"):
            lines.append(f"LOCATION:{_ics_text(o['location'])}")
        desc = " · ".join(x for x in (o.get("calendar_title", ""), o["kind"], o.get("notes", "")) if x)
        if desc:
            lines.append(f"DESCRIPTION:{_ics_text(desc)}")
        lines.append(f"CATEGORIES:{_ics_text(o['kind'])}")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(x) for x in lines) + "\r\n"
