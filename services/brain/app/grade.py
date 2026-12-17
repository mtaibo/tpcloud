"""Grade integration: read Miguel's Grade snapshot through its MCP Worker, cache it in `brain.db`,
expose `grade:` paths, expand dates and classes into a virtual Brain calendar, and forward edits
(with an immediate pending overlay until the Grade app applies them and publishes a new snapshot).
"""

from __future__ import annotations

import copy
import json
import re
import sqlite3
import threading
import time
import unicodedata
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

import httpx

from . import calendar as C

DEFAULT_URL = "https://mcp.grade.migueltaibo.com"
CACHE_TTL = 300.0        # seconds before re-checking with ETag
FETCH_TIMEOUT = 10.0     # fail fast if Cloudflare is blocked (e.g. LaLiga ISP blocks)
PENDING_MAX_AGE = 7 * 86400
GRADE_CAL_ID = "grade"
GRADE_CAL_PATH = "grade:"
GRADE_CAL_COLOR = "indigo"

WRITE_ACTIONS = (
    "set_grade",
    "set_date",
    "set_notes",
    "add_subject",
    "update_item",
    "add_item",
    "remove_item",
    "set_evaluation",
    "set_schedule",
    "add_class",
    "change_class",
    "remove_class",
    "list_changes",
)

# Apple Calendar weekday (1=Sunday..7=Saturday) <-> English/Spanish names and Python weekday (0=Mon..6=Sun).
_APPLE_TO_EN = {1: "sunday", 2: "monday", 3: "tuesday", 4: "wednesday", 5: "thursday", 6: "friday", 7: "saturday"}
_APPLE_TO_DAY = {1: "sun", 2: "mon", 3: "tue", 4: "wed", 5: "thu", 6: "fri", 7: "sat"}
_APPLE_LABEL = {1: "Sun", 2: "Mon", 3: "Tue", 4: "Wed", 5: "Thu", 6: "Fri", 7: "Sat"}
_WEEKDAY_PARSE = {
    "domingo": 1, "dom": 1, "sunday": 1, "sun": 1,
    "lunes": 2, "lun": 2, "monday": 2, "mon": 2,
    "martes": 3, "mar": 3, "tuesday": 3, "tue": 3,
    "miercoles": 4, "mie": 4, "wednesday": 4, "wed": 4,
    "jueves": 5, "jue": 5, "thursday": 5, "thu": 5,
    "viernes": 6, "vie": 6, "friday": 6, "fri": 6,
    "sabado": 7, "sab": 7, "saturday": 7, "sat": 7,
}

SCHEMA = """
create table if not exists grade_config (
    owner text primary key,
    url text not null default 'https://mcp.grade.migueltaibo.com',
    token text not null,
    etag text,
    snapshot text,
    fetched_at real,
    last_error text,
    last_error_at real,
    updated real not null
);
create table if not exists grade_pending (
    id text primary key,
    owner text not null,
    tool text not null,
    args text not null,
    summary text not null default '',
    base_generated_at text,
    created real not null
);
create index if not exists grade_pending_owner on grade_pending(owner, created);
"""


class GradeError(ValueError):
    """A Grade configuration, network or validation error safe to show to the user or AI."""


def _fold(s: str) -> str:
    norm = unicodedata.normalize("NFD", s or "")
    return "".join(ch for ch in norm if unicodedata.category(ch) != "Mn").lower().strip()


def _is_private_ip(raw: str) -> bool:
    import ipaddress

    ip = ipaddress.ip_address(raw)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
        or ip in ipaddress.ip_network("100.64.0.0/10")
    )


def _clean_url(url: str | None) -> str:
    u = (url or DEFAULT_URL).strip().rstrip("/")
    parsed = urlparse(u)
    if parsed.scheme != "https" or not parsed.hostname:
        raise GradeError("Grade URL must use https:// with a valid public hostname.")
    if parsed.query or parsed.fragment or parsed.username or parsed.password:
        raise GradeError("Grade URL cannot contain credentials, query parameters or fragments.")
    host = parsed.hostname.lower().rstrip(".")
    if "." not in host or host in ("localhost",) or host.endswith((".local", ".internal", ".localhost")):
        raise GradeError("Grade URL must point to a public hostname.")
    is_private = False
    try:
        is_private = _is_private_ip(host)
    except ValueError:
        is_private = False
    if is_private:
        raise GradeError("Grade URL cannot point to a private or local address.")
    return u


def _assert_public_host(url: str) -> None:
    import socket

    host = (urlparse(url).hostname or "").strip()
    if not host:
        raise GradeError("Grade URL must point to a public hostname.")
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError:
        raise GradeError("Could not resolve Grade hostname.") from None
    if not infos:
        raise GradeError("Could not resolve Grade hostname.")
    for *_, sockaddr in infos:
        if _is_private_ip(sockaddr[0]):
            raise GradeError("Grade URL resolves to a private or local address.")


def _token_hint(token: str) -> str:
    t = (token or "").strip()
    if len(t) <= 8:
        return "••••"
    return f"{t[:6]}…{t[-4:]}"


def _apple_weekday(d: date) -> int:
    """Python Monday=0..Sunday=6 → Apple Sunday=1..Saturday=7."""
    return ((d.weekday() + 1) % 7) + 1


def _parse_iso_local_dt(raw: str | None) -> datetime | None:
    """Parse an ISO-8601 timestamp (UTC or local) into a naive local datetime."""
    s = (raw or "").strip()
    if not s:
        return None
    try:
        if len(s) == 10:
            d = date.fromisoformat(s)
            return datetime(d.year, d.month, d.day, 9, 0)
        dt = datetime.fromisoformat(s.replace(" ", "T", 1).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt.replace(second=0, microsecond=0)


def _parse_iso_local_date(raw: str | None) -> date | None:
    """Parse an ISO-8601 date or midnight timestamp into the local calendar date.
    Swift encodes local `startOfDay` as UTC ISO-8601 (e.g. 2026-09-07T22:00:00Z for 2026-09-08 in
    Europe/Madrid), so timezone-aware strings MUST be converted to local time before taking `.date()`.
    """
    s = (raw or "").strip()
    if not s:
        return None
    if len(s) == 10:
        try:
            return date.fromisoformat(s)
        except ValueError:
            return None
    dt = _parse_iso_local_dt(s)
    return dt.date() if dt else None


def _minutes_to_hhmm(mins: int) -> str:
    h, m = divmod(max(0, min(23 * 60 + 59, int(mins))), 60)
    return f"{h:02d}:{m:02d}"


def _hhmm_to_minutes(s: str | None) -> int | None:
    m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", (s or "").strip())
    if not m:
        return None
    return int(m.group(1)) * 60 + int(m.group(2))


def _age_text(seconds: float | None) -> str:
    if seconds is None or seconds < 0:
        return "unknown age"
    s = int(seconds)
    if s < 60:
        return f"{s}s ago"
    if s < 3600:
        return f"{s // 60}m ago"
    if s < 86400:
        return f"{s // 3600}h ago"
    return f"{s // 86400}d ago"


def _fmt_num(v: float | int | None) -> str:
    if v is None:
        return "—"
    if isinstance(v, float):
        if v != v:  # NaN
            return "—"
        return f"{v:.2f}".rstrip("0").rstrip(".")
    return str(v)


def _all_subjects(snap: dict) -> list[dict]:
    out: list[dict] = []
    for course in snap.get("courses") or []:
        out.extend(course.get("subjects") or [])
    return out


def _find_subject(snap: dict, query: str) -> tuple[dict | None, list[dict]]:
    """Return `(exact_or_unique_match, candidates)`. Mirrors Grade Worker's matching."""
    subjects = _all_subjects(snap)
    q = (query or "").strip()
    if not q:
        return None, subjects
    fq = _fold(q)
    for s in subjects:
        if str(s.get("id") or "").lower() == q.lower() or _fold(s.get("name") or "") == fq:
            return s, [s]
    partial = [s for s in subjects if fq in _fold(s.get("name") or "")]
    if len(partial) == 1:
        return partial[0], partial
    return None, partial


def _active_schedule(snap: dict, on: date | None = None) -> dict | None:
    schedules = snap.get("schedules") or []
    if not schedules:
        return None
    if on is not None:
        for sc in schedules:
            s0, s1 = _parse_iso_local_date(sc.get("startDate")), _parse_iso_local_date(sc.get("endDate"))
            if s0 and s1 and s0 <= on <= s1:
                return sc
    active_id = snap.get("activeScheduleID")
    if active_id:
        for sc in schedules:
            if sc.get("id") == active_id:
                return sc
    return schedules[0]


def _find_schedule(snap: dict, query: str | None) -> dict | None:
    schedules = snap.get("schedules") or []
    q = (query or "").strip()
    if not q:
        return _active_schedule(snap)
    fq = _fold(q)
    for sc in schedules:
        if str(sc.get("id") or "").lower() == q.lower() or _fold(sc.get("name") or "") == fq:
            return sc
    partial = [sc for sc in schedules if fq in _fold(sc.get("name") or "")]
    return partial[0] if len(partial) == 1 else None


def _leaves(node: dict | None) -> list[dict]:
    if not node:
        return []
    if node.get("kind") == "grade":
        return [node]
    out: list[dict] = []
    for ch in node.get("children") or []:
        out.extend(_leaves(ch))
    return out


def _apply_pending(snap: dict, pending: list[dict]) -> dict:
    """Return a copy of `snap` with queued Grade edits applied optimistically so calendar & views
    reflect changes immediately before the Grade app pushes a fresh snapshot."""
    if not pending:
        return snap
    s = copy.deepcopy(snap)
    dates = s.setdefault("dates", [])
    schedules = s.setdefault("schedules", [])

    for op in pending:
        tool = op["tool"]
        args = op["args"] or {}
        if tool == "set_date":
            subj, _ = _find_subject(s, str(args.get("subject") or ""))
            if not subj:
                continue
            sitting = args.get("sitting") or "ordinary"
            item_name = args.get("item")
            new_date = args.get("date")
            new_end = args.get("end")
            sid = str(subj["id"])
            if not item_name:
                target_id = f"{sid}/exam.{sitting}"
                dates[:] = [d for d in dates if d.get("id") != target_id]
                sit_obj = subj.get(sitting)
                if isinstance(sit_obj, dict):
                    sit_obj["examDate"] = new_date
                    sit_obj["examEndDate"] = new_end
                if new_date:
                    label = "Ordinaria" if sitting == "ordinary" else "Extraordinaria"
                    dates.append({
                        "id": target_id,
                        "subjectID": sid,
                        "subjectName": subj["name"],
                        "year": subj.get("year", 1),
                        "termLabel": subj.get("termLabel", ""),
                        "title": f"Examen · {label}",
                        "date": new_date,
                        "endDate": new_end,
                        "kind": "exam",
                        "isGraded": False,
                        "_pending": True,
                    })
            else:
                # Match existing DateItem or leaf name.
                fitem = _fold(str(item_name))
                matched = next((d for d in dates if str(d.get("subjectID")) == sid and (
                    _fold(d.get("title") or "") == fitem or fitem in _fold(d.get("title") or "")
                )), None)
                leaf = None
                sit_obj = subj.get(sitting)
                if isinstance(sit_obj, dict):
                    leaves = _leaves(sit_obj.get("evaluation"))
                    leaf = next((x for x in leaves if _fold(x.get("name") or "") == fitem), None) or next(
                        (x for x in leaves if fitem in _fold(x.get("name") or "")), None)
                    if leaf is not None:
                        leaf["date"] = new_date
                        leaf["endDate"] = new_end
                if matched is not None:
                    if new_date is None:
                        dates.remove(matched)
                    else:
                        matched["date"] = new_date
                        matched["endDate"] = new_end
                        matched["_pending"] = True
                elif new_date:
                    title = (leaf or {}).get("name") or str(item_name)
                    dates.append({
                        "id": f"{sid}/grade.{title}",
                        "subjectID": sid,
                        "subjectName": subj["name"],
                        "year": subj.get("year", 1),
                        "termLabel": subj.get("termLabel", ""),
                        "title": title,
                        "date": new_date,
                        "endDate": new_end,
                        "kind": (leaf or {}).get("category") or "other",
                        "isGraded": bool((leaf or {}).get("grade")),
                        "_pending": True,
                    })
            dates.sort(key=lambda d: (_parse_iso_local_dt(d.get("date")) or datetime.max, d.get("id") or ""))

        elif tool == "set_schedule":
            create = bool(args.get("create"))
            sc = None if create else _find_schedule(s, args.get("schedule"))
            free_days = None
            if isinstance(args.get("free_days"), list):
                free_days = [
                    {
                        "name": str(f.get("name") or ""),
                        "start": str(f.get("start") or ""),
                        "end": str(f.get("end") or f.get("start") or ""),
                    }
                    for f in args["free_days"]
                    if isinstance(f, dict) and f.get("start")
                ]
            if sc is None:
                if not args.get("start_date") or not args.get("end_date"):
                    continue
                new_sc = {
                    "id": f"pending-{op['id']}",
                    "name": str(args.get("name") or "Horario").strip() or "Horario",
                    "startDate": str(args["start_date"]),
                    "endDate": str(args["end_date"]),
                    "classes": [],
                    "freeDays": free_days or [],
                    "overrides": [],
                    "_pending": True,
                }
                schedules.append(new_sc)
                if not s.get("activeScheduleID"):
                    s["activeScheduleID"] = new_sc["id"]
            else:
                if args.get("name") is not None:
                    sc["name"] = str(args["name"]).strip()
                if args.get("start_date"):
                    sc["startDate"] = str(args["start_date"])
                if args.get("end_date"):
                    sc["endDate"] = str(args["end_date"])
                if free_days is not None:
                    sc["freeDays"] = free_days
                sc["_pending"] = True

        elif tool == "change_class":
            day_str = str(args.get("date") or "")
            day = _parse_iso_local_date(day_str)
            if not day:
                continue
            sc = _active_schedule(s, day)
            if not sc:
                continue
            wd = _apple_weekday(day)
            q = _fold(str(args.get("subject") or ""))
            lbl_q = _fold(str(args.get("type") or "")) if args.get("type") else None
            orig_sm = _hhmm_to_minutes(args.get("original_start")) if args.get("original_start") else None
            cls = next((c for c in sc.get("classes") or [] if c.get("weekday") == wd and (
                _fold(c.get("title") or "") == q or q in _fold(c.get("title") or "")
            ) and (lbl_q is None or _fold(c.get("label") or "") == lbl_q)
              and (orig_sm is None or c.get("startMinutes") == orig_sm)), None)
            if not cls:
                continue
            occ_id = f"{cls['id']}/{day.isoformat()}"
            overrides = sc.setdefault("overrides", [])
            if args.get("reset") is True:
                sc["overrides"] = [o for o in overrides if o.get("occurrenceID") != occ_id]
                continue
            ov = next((o for o in overrides if o.get("occurrenceID") == occ_id), None)
            if ov is None:
                ov = {"occurrenceID": occ_id, "classTitle": cls.get("title", ""), "day": day.isoformat(),
                      "isCancelled": False, "start": None, "end": None, "room": None, "note": None}
                overrides.append(ov)
            if args.get("cancelled") is True:
                ov["isCancelled"] = True
            elif args.get("cancelled") is False:
                ov["isCancelled"] = False
            if args.get("start"):
                ov["start"] = f"{day.isoformat()}T{str(args['start']).strip()}"
            if args.get("end"):
                ov["end"] = f"{day.isoformat()}T{str(args['end']).strip()}"
            if args.get("room") is not None:
                ov["room"] = str(args["room"])
            if args.get("note") is not None:
                ov["note"] = str(args["note"])
            ov["_pending"] = True

        elif tool == "add_class":
            sc = _find_schedule(s, args.get("schedule"))
            if not sc:
                from_d = _parse_iso_local_date(args.get("from"))
                until_d = _parse_iso_local_date(args.get("until"))
                if from_d or until_d:
                    d0 = from_d or date.today()
                    d1 = until_d or (d0 + timedelta(days=120))
                    sc = {
                        "id": f"pending-sched-{op['id']}",
                        "name": "Horario",
                        "startDate": d0.isoformat(),
                        "endDate": max(d0, d1).isoformat(),
                        "classes": [],
                        "freeDays": [],
                        "overrides": [],
                        "_pending": True,
                    }
                    schedules.append(sc)
                else:
                    continue
            wd = _WEEKDAY_PARSE.get(_fold(str(args.get("weekday") or "")))
            sm = _hhmm_to_minutes(args.get("start"))
            em = _hhmm_to_minutes(args.get("end"))
            if not wd or sm is None or em is None or em <= sm:
                continue
            subj, _ = _find_subject(s, str(args.get("subject") or ""))
            sc.setdefault("classes", []).append({
                "id": f"pending-{op['id']}",
                "subjectID": subj["id"] if subj else None,
                "title": subj["name"] if subj else str(args.get("subject") or "").strip(),
                "label": str(args.get("type") or ""),
                "weekday": wd,
                "weekdayName": _APPLE_LABEL[wd],
                "startMinutes": sm,
                "endMinutes": em,
                "timeText": f"{_minutes_to_hhmm(sm)} – {_minutes_to_hhmm(em)}",
                "room": str(args.get("room") or ""),
                "from": args.get("from") or None,
                "until": args.get("until") or None,
                "_pending": True,
            })

        elif tool == "remove_class":
            sc = _find_schedule(s, args.get("schedule"))
            if not sc:
                continue
            q = _fold(str(args.get("subject") or ""))
            wd = _WEEKDAY_PARSE.get(_fold(str(args.get("weekday") or ""))) if args.get("weekday") else None
            lbl_q = _fold(str(args.get("type") or "")) if args.get("type") else None
            start_m = _hhmm_to_minutes(args.get("start")) if args.get("start") else None
            from_day = _parse_iso_local_date(args.get("from"))
            kept = []
            for c in sc.get("classes") or []:
                matches_subj = _fold(c.get("title") or "") == q or q in _fold(c.get("title") or "")
                matches_wd = wd is None or c.get("weekday") == wd
                matches_lbl = lbl_q is None or _fold(c.get("label") or "") == lbl_q
                matches_start = start_m is None or c.get("startMinutes") == start_m
                if matches_subj and matches_wd and matches_lbl and matches_start:
                    if from_day:
                        c["until"] = (from_day - timedelta(days=1)).isoformat()
                        c["_pending"] = True
                        kept.append(c)
                    # else drop entirely
                else:
                    kept.append(c)
            sc["classes"] = kept

        elif tool == "set_grade":
            subj, _ = _find_subject(s, str(args.get("subject") or ""))
            if not subj:
                continue
            item_q = _fold(str(args.get("item") or ""))
            val = args.get("value")
            for d in dates:
                if str(d.get("subjectID")) == str(subj["id"]) and (
                    _fold(d.get("title") or "") == item_q or item_q in _fold(d.get("title") or "")
                ):
                    d["isGraded"] = val is not None

    return s


def _expand_classes(snap: dict, first: date, last: date) -> list[dict]:
    """Expand Grade's schedules between `first` and `last` (inclusive), mirroring `Schedule.swift`."""
    out: list[dict] = []
    for sc in snap.get("schedules") or []:
        s_start = _parse_iso_local_date(sc.get("startDate"))
        s_end = _parse_iso_local_date(sc.get("endDate"))
        if not s_start or not s_end:
            continue
        start = max(first, s_start)
        end = min(last, s_end)
        if start > end:
            continue

        free_ranges: list[tuple[date, date, str]] = []
        for f in sc.get("freeDays") or []:
            fs, fe = _parse_iso_local_date(f.get("start")), _parse_iso_local_date(f.get("end"))
            if fs and fe:
                free_ranges.append((fs, fe, str(f.get("name") or "")))

        overrides_by_id = {str(o.get("occurrenceID") or ""): o for o in sc.get("overrides") or [] if o.get("occurrenceID")}

        day = start
        while day <= end:
            if any(fs <= day <= fe for fs, fe, _ in free_ranges):
                day += timedelta(days=1)
                continue
            wd = _apple_weekday(day)
            day_iso = day.isoformat()
            for cls in sc.get("classes") or []:
                if cls.get("weekday") != wd:
                    continue
                c_from = _parse_iso_local_date(cls.get("from"))
                c_until = _parse_iso_local_date(cls.get("until"))
                if c_from and day < c_from:
                    continue
                if c_until and day > c_until:
                    continue
                occ_key = f"{cls['id']}/{day_iso}"
                ov = overrides_by_id.get(occ_key)
                if ov and ov.get("isCancelled"):
                    continue
                sm = int(cls.get("startMinutes") or 0)
                em = max(sm, int(cls.get("endMinutes") or sm))
                planned_start = datetime(day.year, day.month, day.day) + timedelta(minutes=sm)
                planned_end = datetime(day.year, day.month, day.day) + timedelta(minutes=em)
                ov_start = _parse_iso_local_dt(ov.get("start")) if ov and ov.get("start") else None
                ov_end = _parse_iso_local_dt(ov.get("end")) if ov and ov.get("end") else None
                st = ov_start or planned_start
                if ov_end is not None:
                    en = ov_end
                elif ov_start is not None:
                    en = st + (planned_end - planned_start)
                else:
                    en = planned_end
                if en <= st:
                    en = st + timedelta(minutes=30)
                room = ov["room"] if ov and ov.get("room") is not None else (cls.get("room") or "")
                note_parts = []
                if ov and ov.get("note"):
                    note_parts.append(str(ov["note"]).strip())
                if cls.get("_pending") or (ov and ov.get("_pending")):
                    note_parts.append("Pending sync to Grade")
                label = (cls.get("label") or "").strip()
                title = f"{cls.get('title') or 'Class'} · {label}" if label else (cls.get("title") or "Class")
                ev_id = f"gr_c_{cls['id']}"
                out.append({
                    "id": ev_id,
                    "occ": f"{ev_id}@{day_iso}",
                    "note_id": GRADE_CAL_ID,
                    "calendar": "Grade",
                    "calendar_path": GRADE_CAL_PATH,
                    "color": GRADE_CAL_COLOR,
                    "title": title,
                    "kind": "class",
                    "start": C.fmt(st),
                    "end": C.fmt(en),
                    "date": day_iso,
                    "all_day": False,
                    "location": room,
                    "notes": " · ".join(note_parts),
                    "checkpoint": False,
                    "repeat": {"freq": "weekly", "every": 1, "days": [_APPLE_TO_DAY[wd]]},
                    "skip": [],
                    "series": None,
                    "occurrence": day_iso,
                    "by": "Grade",
                    "created": 0.0,
                    "updated": None,
                    "virtual": True,
                    "grade": {
                        "type": "class",
                        "class_id": str(cls["id"]),
                        "subject_id": cls.get("subjectID"),
                        "subject_name": cls.get("title") or "",
                        "weekday": wd,
                        "day": day_iso,
                        "changed": bool(ov and (ov.get("start") or ov.get("end") or ov.get("room") is not None)),
                        "pending": bool(cls.get("_pending") or (ov and ov.get("_pending"))),
                    },
                })
            day += timedelta(days=1)
    out.sort(key=lambda o: (o["start"], o["title"]))
    return out


def _expand_dates(snap: dict, first: date, last: date) -> list[dict]:
    """Expand Grade's `dates[]` touching `first..last` into Brain calendar occurrences."""
    out: list[dict] = []
    for d in snap.get("dates") or []:
        st = _parse_iso_local_dt(d.get("date"))
        if not st:
            continue
        en = _parse_iso_local_dt(d.get("endDate")) if d.get("endDate") else None
        kind = str(d.get("kind") or "other")
        if en is None or en <= st:
            en = st + timedelta(minutes=30 if kind == "work" else 60)
        if en.date() < first or st.date() > last:
            continue
        raw_id = str(d.get("id") or "")
        key = raw_id.split("/", 1)[1] if "/" in raw_id else ""
        ev_id = f"gr_d_{raw_id}"
        note_parts = []
        if d.get("isGraded"):
            note_parts.append("Graded")
        if d.get("_pending"):
            note_parts.append("Pending sync to Grade")
        out.append({
            "id": ev_id,
            "occ": ev_id,
            "note_id": GRADE_CAL_ID,
            "calendar": "Grade",
            "calendar_path": GRADE_CAL_PATH,
            "color": GRADE_CAL_COLOR,
            "title": f"{d.get('subjectName') or ''} · {d.get('title') or ''}".strip(" ·"),
            "kind": kind if kind in ("exam", "quiz", "work", "other") else "other",
            "start": C.fmt(st),
            "end": C.fmt(en),
            "date": st.date().isoformat(),
            "all_day": False,
            "location": "",
            "notes": " · ".join(note_parts),
            "checkpoint": False,
            "repeat": None,
            "skip": [],
            "series": None,
            "occurrence": None,
            "by": "Grade",
            "created": 0.0,
            "updated": None,
            "virtual": True,
            "grade": {
                "type": "date",
                "date_id": raw_id,
                "key": key,
                "subject_id": str(d.get("subjectID") or ""),
                "subject_name": str(d.get("subjectName") or ""),
                "item_title": str(d.get("title") or ""),
                "is_graded": bool(d.get("isGraded")),
                "pending": bool(d.get("_pending")),
            },
        })
    out.sort(key=lambda o: (o["start"], o["title"]))
    return out


class Grade:
    """Per-owner Grade Worker connection, snapshot cache and pending-write overlay in `brain.db`."""

    def __init__(self, db: sqlite3.Connection, lock: threading.RLock, transport: httpx.AsyncBaseTransport | None = None):
        self.db, self.lock = db, lock
        self._transport = transport
        with lock:
            db.executescript(SCHEMA)
            db.commit()

    def _client(self) -> httpx.AsyncClient:
        kw: dict[str, Any] = {"timeout": FETCH_TIMEOUT, "follow_redirects": False}
        if self._transport is not None:
            kw["transport"] = self._transport
        return httpx.AsyncClient(**kw)

    def _row(self, owner: str) -> sqlite3.Row | None:
        with self.lock:
            return self.db.execute("select * from grade_config where owner = ?", (owner,)).fetchone()

    def _pending_rows(self, owner: str) -> list[dict]:
        cutoff = time.time() - PENDING_MAX_AGE
        with self.lock:
            self.db.execute("delete from grade_pending where owner = ? and created < ?", (owner, cutoff))
            rows = self.db.execute(
                "select * from grade_pending where owner = ? order by created asc", (owner,)
            ).fetchall()
            self.db.commit()
        return [{"id": r["id"], "tool": r["tool"], "args": json.loads(r["args"]), "summary": r["summary"],
                 "base_generated_at": r["base_generated_at"], "created": r["created"]} for r in rows]

    def is_configured(self, owner: str) -> bool:
        return self._row(owner) is not None

    def configure(self, owner: str, token: str | None, url: str | None = None) -> dict:
        existing = self._row(owner)
        clean_url = _clean_url(url or (existing["url"] if existing else DEFAULT_URL))
        clean_tok = (token or "").strip()
        if not clean_tok:
            if existing is None or clean_url != existing["url"]:
                raise GradeError("Paste a personal token from Grade (starts with grt_).")
            clean_tok = existing["token"]
        now = time.time()
        token_changed = existing is None or clean_tok != existing["token"] or clean_url != existing["url"]
        with self.lock:
            if existing is None:
                self.db.execute(
                    "insert into grade_config (owner, url, token, updated) values (?,?,?,?)",
                    (owner, clean_url, clean_tok, now),
                )
            elif token_changed:
                self.db.execute(
                    "update grade_config set url = ?, token = ?, etag = null, snapshot = null, fetched_at = null,"
                    " last_error = null, last_error_at = null, updated = ? where owner = ?",
                    (clean_url, clean_tok, now, owner),
                )
                self.db.execute("delete from grade_pending where owner = ?", (owner,))
            else:
                self.db.execute("update grade_config set updated = ? where owner = ?", (now, owner))
            self.db.commit()
        return self.status(owner)

    def disconnect(self, owner: str) -> None:
        with self.lock:
            self.db.execute("delete from grade_config where owner = ?", (owner,))
            self.db.execute("delete from grade_pending where owner = ?", (owner,))
            self.db.commit()

    def status(self, owner: str) -> dict:
        r = self._row(owner)
        if r is None:
            return {"configured": False, "url": DEFAULT_URL}
        snap = json.loads(r["snapshot"]) if r["snapshot"] else None
        pending = self._pending_rows(owner)
        if snap and pending:
            snap = _apply_pending(snap, pending)
        subjects = _all_subjects(snap) if snap else []
        classes = sum(len(sc.get("classes") or []) for sc in (snap.get("schedules") or [])) if snap else 0
        return {
            "configured": True,
            "url": r["url"],
            "token_hint": _token_hint(r["token"]),
            "fetched_at": r["fetched_at"],
            "generated_at": snap.get("generatedAt") if snap else None,
            "study_name": (snap.get("study") or {}).get("name") if snap else None,
            "institution": (snap.get("study") or {}).get("institution") if snap else None,
            "subjects_count": len(subjects),
            "dates_count": len(snap.get("dates") or []) if snap else 0,
            "classes_count": classes,
            "allows_changes": snap.get("allowsChanges") is not False if snap else True,
            "pending_count": len(pending),
            "last_error": r["last_error"],
            "last_error_at": r["last_error_at"],
            "updated": r["updated"],
        }

    def cached_snapshot(self, owner: str) -> tuple[dict | None, dict]:
        """Synchronous read of the cached snapshot (with any pending writes overlaid)."""
        r = self._row(owner)
        if r is None:
            return None, {"configured": False}
        snap = json.loads(r["snapshot"]) if r["snapshot"] else None
        pending = self._pending_rows(owner)
        if snap and pending:
            snap = _apply_pending(snap, pending)
        age = (time.time() - r["fetched_at"]) if r["fetched_at"] else None
        stale = bool(r["last_error"] and r["last_error_at"] and (not r["fetched_at"] or r["last_error_at"] >= r["fetched_at"]))
        return snap, {
            "configured": True,
            "fetched_at": r["fetched_at"],
            "age_seconds": age,
            "stale": stale,
            "error": r["last_error"] if stale else None,
            "pending_count": len(pending),
        }

    async def fetch(self, owner: str, *, force: bool = False) -> tuple[dict | None, dict]:
        """Return `(snapshot, meta)` for `owner`, refreshing via ETag when stale or `force=True`.
        On network/upstream failures, falls back to the cached snapshot with `meta['stale'] = True`."""
        r = self._row(owner)
        if r is None:
            return None, {"configured": False}
        now = time.time()
        cached = json.loads(r["snapshot"]) if r["snapshot"] else None
        if cached is not None and not force and r["fetched_at"] and (now - r["fetched_at"]) < CACHE_TTL:
            pending = self._pending_rows(owner)
            stale = bool(r["last_error"] and r["last_error_at"] and r["last_error_at"] >= r["fetched_at"])
            return (_apply_pending(cached, pending) if pending else cached), {
                "configured": True,
                "fetched_at": r["fetched_at"],
                "age_seconds": now - r["fetched_at"],
                "stale": stale,
                "error": r["last_error"] if stale else None,
                "pending_count": len(pending),
            }

        headers = {"Authorization": f"Bearer {r['token']}", "Accept": "application/json"}
        if r["etag"] and cached is not None:
            headers["If-None-Match"] = r["etag"]

        err: str | None = None
        new_snap: dict | None = None
        new_etag: str | None = r["etag"]
        try:
            if self._transport is None:
                _assert_public_host(r["url"])
            async with self._client() as client:
                resp = await client.get(f"{r['url']}/api/snapshot", headers=headers)
            if resp.status_code == 304 and cached is not None:
                with self.lock:
                    self.db.execute(
                        "update grade_config set fetched_at = ?, last_error = null, last_error_at = null where owner = ?",
                        (now, owner),
                    )
                    self.db.commit()
                pending = self._pending_rows(owner)
                return (_apply_pending(cached, pending) if pending else cached), {
                    "configured": True,
                    "fetched_at": now,
                    "age_seconds": 0.0,
                    "stale": False,
                    "error": None,
                    "pending_count": len(pending),
                }
            if resp.status_code == 200:
                data = resp.json()
                if not isinstance(data, dict):
                    raise GradeError("Grade returned an unexpected snapshot.")
                new_snap = data
                new_etag = resp.headers.get("etag") or resp.headers.get("ETag")
            elif resp.status_code == 401:
                err = "Grade token rejected (revoked or invalid)."
            elif resp.status_code == 404:
                err = "Grade hasn't published a snapshot yet. Open Grade → Cuenta → Datos → Conectar con IA."
            else:
                err = f"Grade Worker returned HTTP {resp.status_code}."
        except (httpx.HTTPError, OSError, ValueError) as e:
            err = f"Could not reach Grade ({type(e).__name__}: {e})."

        if new_snap is not None:
            new_gen = str(new_snap.get("generatedAt") or "")
            with self.lock:
                self.db.execute(
                    "update grade_config set etag = ?, snapshot = ?, fetched_at = ?, last_error = null, last_error_at = null where owner = ?",
                    (new_etag, json.dumps(new_snap, ensure_ascii=False), now, owner),
                )
                # Drop pending ops whose base snapshot is older than the freshly published one.
                if new_gen:
                    self.db.execute(
                        "delete from grade_pending where owner = ? and (base_generated_at is null or base_generated_at < ?)",
                        (owner, new_gen),
                    )
                self.db.commit()
            pending = self._pending_rows(owner)
            return (_apply_pending(new_snap, pending) if pending else new_snap), {
                "configured": True,
                "fetched_at": now,
                "age_seconds": 0.0,
                "stale": False,
                "error": None,
                "pending_count": len(pending),
            }

        with self.lock:
            self.db.execute(
                "update grade_config set last_error = ?, last_error_at = ? where owner = ?",
                (err, now, owner),
            )
            self.db.commit()
        if cached is not None:
            pending = self._pending_rows(owner)
            return (_apply_pending(cached, pending) if pending else cached), {
                "configured": True,
                "fetched_at": r["fetched_at"],
                "age_seconds": (now - r["fetched_at"]) if r["fetched_at"] else None,
                "stale": True,
                "error": err,
                "pending_count": len(pending),
            }
        raise GradeError(err or "Grade snapshot unavailable.")

    # ── writes (forwarded to Grade Worker /mcp) ──

    async def call_write(self, owner: str, action: str, args: dict[str, Any] | None = None) -> dict:
        """Forward a Grade write (or `list_changes`) to the Grade Worker's `/mcp` endpoint."""
        action = (action or "").strip()
        if action not in WRITE_ACTIONS:
            raise GradeError(f"Unknown Grade action {action!r}. Use one of: {', '.join(WRITE_ACTIONS)}.")
        r = self._row(owner)
        if r is None:
            raise GradeError("Grade isn't connected yet. Paste your Grade personal token in Brain → Connections → Grade.")
        clean_args = {
            k: v for k, v in (args or {}).items()
            if v is not None or k in ("value", "date", "minimum", "recovery", "absorbed_by")
        }
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": action, "arguments": clean_args},
        }
        try:
            if self._transport is None:
                _assert_public_host(r["url"])
            async with self._client() as client:
                resp = await client.post(
                    f"{r['url']}/mcp",
                    headers={
                        "Authorization": f"Bearer {r['token']}",
                        "Content-Type": "application/json",
                        "Accept": "application/json",
                    },
                    json=payload,
                )
        except (httpx.HTTPError, OSError) as e:
            raise GradeError(f"Could not reach Grade to apply the change ({type(e).__name__}: {e}).") from None

        if resp.status_code == 401:
            raise GradeError("Grade token was rejected (revoked or invalid).")
        if resp.status_code >= 400:
            raise GradeError(f"Grade Worker returned HTTP {resp.status_code}: {resp.text[:200]}")
        try:
            body = resp.json()
        except ValueError:
            raise GradeError("Grade Worker returned invalid JSON.") from None

        if body.get("error"):
            msg = body["error"].get("message") if isinstance(body["error"], dict) else str(body["error"])
            raise GradeError(msg or "Grade rejected the request.")

        result = body.get("result") or {}
        texts = [c.get("text", "") for c in (result.get("content") or []) if isinstance(c, dict)]
        joined = "\n".join(t for t in texts if t).strip()
        if result.get("isError"):
            raise GradeError(joined or "Grade rejected the change.")

        parsed: dict[str, Any]
        try:
            parsed = json.loads(joined) if joined else {}
        except ValueError:
            parsed = {"text": joined}

        if action == "list_changes":
            changes = parsed.get("changes") or []
            pending_ids = {str(c.get("id")) for c in changes if c.get("status") == "pending"}
            known_ids = {str(c.get("id")) for c in changes}
            with self.lock:
                for row in self._pending_rows(owner):
                    if row["id"] in known_ids and row["id"] not in pending_ids:
                        self.db.execute("delete from grade_pending where id = ?", (row["id"],))
                self.db.commit()
            return parsed

        if parsed.get("queued") and parsed.get("id"):
            cached = json.loads(r["snapshot"]) if r["snapshot"] else None
            base_gen = str(cached.get("generatedAt") or "") if cached else None
            with self.lock:
                self.db.execute(
                    "insert or replace into grade_pending (id, owner, tool, args, summary, base_generated_at, created)"
                    " values (?,?,?,?,?,?,?)",
                    (str(parsed["id"]), owner, action, json.dumps(clean_args, ensure_ascii=False),
                     str(parsed.get("change") or ""), base_gen, time.time()),
                )
                self.db.commit()
        return parsed

    # ── calendar bridge: edit/delete/add Grade calendar events via save_event / Calendar UI ──

    async def save_calendar_event(
        self,
        owner: str,
        event_id: str | None,
        changes: dict[str, Any] | None,
        scope: str | None = None,
        delete: bool = False,
    ) -> dict:
        """Translate a Brain `save_event` (or Calendar UI edit) targeting Grade into a Grade Worker write."""
        snap, _ = self.cached_snapshot(owner)
        if snap is None:
            snap, _ = await self.fetch(owner)
        if snap is None:
            raise GradeError("Grade has no snapshot yet.")

        ch = changes or {}
        if event_id:
            eid = event_id.strip()
            if eid.startswith("gr_d_"):
                return await self._save_grade_date(owner, snap, eid[len("gr_d_"):], ch, delete)
            if eid.startswith("gr_c_"):
                return await self._save_grade_class(owner, snap, eid[len("gr_c_"):], ch, scope, delete)
            raise GradeError(f"Unknown Grade event id `{eid}`.")

        # Creating a new event in the Grade calendar.
        title = str(ch.get("title") or "").strip()
        if not title:
            raise GradeError("Give a title (subject name, or 'Subject · Item').")
        rep = ch.get("repeat")
        if ch.get("kind") == "class" or (isinstance(rep, dict) and rep.get("freq") == "weekly"):
            start_s = str(ch.get("start") or "").strip()
            end_s = str(ch.get("end") or "").strip()
            st = _parse_iso_local_dt(start_s)
            if not st:
                raise GradeError("Give `start` with date and time (e.g. '2026-12-15 10:00') to add a class.")
            if re.fullmatch(r"\d{1,2}:\d{2}", end_s):
                end_hm = end_s
            else:
                en = _parse_iso_local_dt(end_s) if end_s else (st + timedelta(hours=1))
                end_hm = en.strftime("%H:%M") if en else (st + timedelta(hours=1)).strftime("%H:%M")
            days = (rep or {}).get("days") if isinstance(rep, dict) else None
            wd_name = (days[0] if days else _APPLE_TO_EN[_apple_weekday(st.date())])
            wd_num = _WEEKDAY_PARSE.get(_fold(str(wd_name)), _apple_weekday(st.date()))
            args = {
                "subject": title.split(" · ", 1)[0].strip(),
                "weekday": _APPLE_TO_EN[wd_num],
                "start": st.strftime("%H:%M"),
                "end": end_hm,
                "room": str(ch.get("location") or ""),
                "type": title.split(" · ", 1)[1].strip() if " · " in title else "",
            }
            if isinstance(rep, dict) and rep.get("until"):
                args["until"] = str(rep["until"])
            res = await self.call_write(owner, "add_class", args)
            return {"action": "queued", "summary": res.get("change") or title, "result": res}

        # Otherwise treat as setting an exam/item date: "Subject · Item" or "Subject".
        parts = [p.strip() for p in title.split(" · ", 1)]
        subj_q = parts[0]
        item_q = parts[1] if len(parts) > 1 else None
        start_s = str(ch.get("start") or "").strip()
        if not start_s:
            raise GradeError("Give `start` (e.g. '2026-12-18 09:00') or use `grade_change(action='set_date', ...)`.")
        date_val, end_val = _clean_grade_date_times(start_s, ch.get("end"), bool(ch.get("all_day")))
        args: dict[str, Any] = {"subject": subj_q, "date": date_val}
        if item_q:
            args["item"] = item_q
        if end_val:
            args["end"] = end_val
        res = await self.call_write(owner, "set_date", args)
        return {"action": "queued", "summary": res.get("change") or title, "result": res}

    async def _save_grade_date(self, owner: str, snap: dict, raw_id: str, ch: dict, delete: bool) -> dict:
        item = next((d for d in snap.get("dates") or [] if str(d.get("id")) == raw_id), None)
        if item is None:
            raise GradeError(f"No Grade date `{raw_id}`. Call `calendar` or `open('grade:dates')` to see current dates.")
        key = raw_id.split("/", 1)[1] if "/" in raw_id else ""
        sitting = "extraordinary" if key == "exam.extraordinary" else "ordinary"
        args: dict[str, Any] = {"subject": item["subjectName"], "sitting": sitting}
        if not key.startswith("exam."):
            args["item"] = item["title"]
        if delete:
            args["date"] = None
        else:
            start_s = ch.get("start")
            if not start_s:
                raise GradeError("Give the new `start` date/time to reschedule a Grade date (or `delete=True` to clear it).")
            date_val, end_val = _clean_grade_date_times(str(start_s), ch.get("end"), bool(ch.get("all_day")))
            args["date"] = date_val
            if end_val:
                args["end"] = end_val
        res = await self.call_write(owner, "set_date", args)
        return {"action": "deleted" if delete else "changed", "summary": res.get("change") or item["title"], "result": res}

    async def _save_grade_class(self, owner: str, snap: dict, raw: str, ch: dict, scope: str | None, delete: bool) -> dict:
        class_id, _, day = raw.partition("@")
        cls = None
        for sc in snap.get("schedules") or []:
            for c in sc.get("classes") or []:
                if str(c.get("id")) == class_id:
                    cls = c
                    break
            if cls:
                break
        if cls is None:
            raise GradeError(f"No Grade class `{class_id}` in the current timetable.")
        sc_mode = (scope or ("this" if day else "all")).strip().lower()
        if sc_mode not in ("this", "following", "all"):
            raise GradeError("`scope` must be 'this', 'following' or 'all'.")
        wd_en = _APPLE_TO_EN.get(int(cls.get("weekday") or 2), "monday")
        subj = cls.get("title") or ""

        if delete:
            if sc_mode == "this":
                if not day:
                    raise GradeError("Pass the occurrence id with `@YYYY-MM-DD` to cancel one day's class.")
                res = await self.call_write(owner, "change_class", {"subject": subj, "date": day, "cancelled": True})
            elif sc_mode == "following":
                if not day:
                    raise GradeError("Pass the occurrence id with `@YYYY-MM-DD` to remove the class from that day on.")
                res = await self.call_write(owner, "remove_class", {"subject": subj, "weekday": wd_en, "from": day})
            else:
                res = await self.call_write(owner, "remove_class", {"subject": subj, "weekday": wd_en})
            return {"action": "deleted", "summary": res.get("change") or subj, "result": res}

        if sc_mode != "this":
            raise GradeError(
                "To change a weekly Grade class for every week, use `grade_change(action='remove_class', ...)` and "
                "`grade_change(action='add_class', ...)`; to move or change one day, use `scope='this'`."
            )
        target_day = day or (str(ch.get("start") or "")[:10] if ch.get("start") else "")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", target_day):
            raise GradeError("Pass the occurrence id with `@YYYY-MM-DD` to change a class on one day.")
        args: dict[str, Any] = {"subject": subj, "date": target_day}
        if ch.get("start"):
            st = _parse_iso_local_dt(str(ch["start"]))
            if not st:
                raise GradeError("Invalid `start` time.")
            args["start"] = st.strftime("%H:%M")
        if ch.get("end"):
            end_s = str(ch["end"]).strip()
            if re.fullmatch(r"\d{1,2}:\d{2}", end_s):
                h, m = map(int, end_s.split(":"))
                args["end"] = f"{h:02d}:{m:02d}"
            else:
                en = _parse_iso_local_dt(end_s)
                if not en:
                    raise GradeError("Invalid `end` time.")
                args["end"] = en.strftime("%H:%M")
        if "location" in ch:
            args["room"] = str(ch["location"] or "")
        if "notes" in ch:
            args["note"] = str(ch["notes"] or "")
        res = await self.call_write(owner, "change_class", args)
        return {"action": "changed", "summary": res.get("change") or subj, "result": res}

    # ── virtual calendar & summaries ──

    def calendar_events(self, owner: str, first: date, last: date) -> list[dict]:
        """All Grade dates and expanded classes touching `first..last` (from cached snapshot + pending)."""
        snap, _ = self.cached_snapshot(owner)
        if not snap:
            return []
        items = _expand_dates(snap, first, last) + _expand_classes(snap, first, last)
        items.sort(key=lambda o: (o["start"], o["title"]))
        return items

    def calendar_count(self, owner: str) -> int:
        snap, _ = self.cached_snapshot(owner)
        if not snap:
            return 0
        dates_n = len(snap.get("dates") or [])
        classes_n = sum(len(sc.get("classes") or []) for sc in snap.get("schedules") or [])
        return dates_n + classes_n

    def allows_changes(self, owner: str) -> bool:
        snap, _ = self.cached_snapshot(owner)
        return True if snap is None else (snap.get("allowsChanges") is not False)

    def summary_line(self, owner: str, today: date | None = None) -> str | None:
        """One compact line for `overview` / `task_context`: today's classes + next upcoming exam/deadline."""
        snap, meta = self.cached_snapshot(owner)
        if not snap:
            if meta.get("configured") and meta.get("error"):
                return f"connected, waiting for snapshot ({meta['error']})"
            return None
        today = today or date.today()
        parts: list[str] = []
        classes = _expand_classes(snap, today, today)
        if classes:
            shown = ", ".join(f"{c['title']} {c['start'][11:16]}–{c['end'][11:16]}" for c in classes[:3])
            more = f" (+{len(classes) - 3})" if len(classes) > 3 else ""
            parts.append(f"{len(classes)} class{'es' if len(classes) != 1 else ''} today ({shown}{more})")
        else:
            parts.append("no classes today")

        upcoming = self._upcoming_dates(snap, today, days=60, pending_only=True)
        if upcoming:
            nxt = upcoming[0]
            delta = (nxt["dt"].date() - today).days
            when = "today" if delta == 0 else ("tomorrow" if delta == 1 else f"in {delta}d")
            parts.append(f"next: {nxt['subjectName']} · {nxt['title']} ({nxt['dt'].strftime('%Y-%m-%d %H:%M')}, {when})")
        if meta.get("pending_count"):
            n = meta["pending_count"]
            parts.append(f"{n} change{'s' if n != 1 else ''} pending sync")
        if meta.get("stale"):
            parts.append(f"cached {_age_text(meta.get('age_seconds'))}")
        return "; ".join(parts)

    def events_summary(self, owner: str, today: date | None = None) -> dict | None:
        """Structured Grade block for `events` (morning report & checkpoints)."""
        snap, meta = self.cached_snapshot(owner)
        if not snap:
            return None
        today = today or date.today()
        classes = _expand_classes(snap, today, today)
        upcoming = self._upcoming_dates(snap, today, days=14, pending_only=True)
        return {
            "today_classes": [
                {"title": c["title"], "start": c["start"][11:16], "end": c["end"][11:16], "room": c["location"]}
                for c in classes
            ],
            "upcoming_dates": [
                {
                    "subject": u["subjectName"],
                    "title": u["title"],
                    "kind": u["kind"],
                    "when": u["dt"].strftime("%Y-%m-%d %H:%M"),
                    "days": (u["dt"].date() - today).days,
                    "pending": bool(u.get("_pending")),
                }
                for u in upcoming[:8]
            ],
            "pending_count": meta.get("pending_count", 0),
            "stale": bool(meta.get("stale")),
            "age": _age_text(meta.get("age_seconds")) if meta.get("stale") else None,
        }

    def search(self, owner: str, query: str, limit: int = 10) -> list[dict]:
        """Search cached Grade subjects and dates by all query words (prefix match, accent-insensitive)."""
        snap, _ = self.cached_snapshot(owner)
        if not snap:
            return []
        words = [w for w in re.split(r"\s+", _fold(query)) if w]
        if not words:
            return []
        hits: list[dict] = []
        for s in _all_subjects(snap):
            blob = _fold(f"{s.get('name', '')} {s.get('termLabel', '')} {s.get('yearLabel', '')} {s.get('annotations', '')}")
            if all(w in blob for w in words):
                act = _active_sitting(s)
                hits.append({
                    "path": f"grade:{s['name']}",
                    "title": s["name"],
                    "kind": "subject",
                    "detail": f"{s.get('yearLabel', '')} · {s.get('termLabel', '')} · {act.get('verdict') or act.get('status', '')}".strip(" ·"),
                })
                if len(hits) >= limit:
                    return hits
        for d in snap.get("dates") or []:
            blob = _fold(f"{d.get('subjectName', '')} {d.get('title', '')} {d.get('kind', '')} {d.get('date', '')}")
            if all(w in blob for w in words):
                dt = _parse_iso_local_dt(d.get("date"))
                when = dt.strftime("%Y-%m-%d %H:%M") if dt else str(d.get("date") or "")
                hits.append({
                    "path": f"grade:{d['subjectName']}",
                    "title": f"{d['subjectName']} · {d['title']}",
                    "kind": d.get("kind") or "date",
                    "detail": f"{when} ({'graded' if d.get('isGraded') else 'pending'})",
                })
                if len(hits) >= limit:
                    return hits
        return hits

    # ── `open('grade:...')` formatting ──

    def format_open(self, snap: dict, subpath: str, meta: dict, today: date | None = None) -> str:
        today = today or date.today()
        sub = (subpath or "").strip().strip("/")
        key = _fold(sub)
        banner = self._banner(snap, meta)
        if not key:
            return self._fmt_overview(snap, today, banner)
        if key in ("dates", "fechas", "calendario", "calendar"):
            return self._fmt_dates(snap, today, banner)
        if key in ("schedule", "horario", "timetable", "clases", "classes"):
            return self._fmt_schedule(snap, today, banner)
        if key in ("record", "expediente"):
            return self._fmt_record(snap, banner)
        return self._fmt_subject(snap, sub, today, banner)

    def _banner(self, snap: dict, meta: dict) -> list[str]:
        notes: list[str] = []
        if meta.get("stale"):
            notes.append(f"⚠ Showing cached Grade snapshot ({_age_text(meta.get('age_seconds'))}): {meta.get('error')}")
        if meta.get("pending_count"):
            n = meta["pending_count"]
            notes.append(f"ℹ {n} AI change{'s' if n != 1 else ''} queued and shown optimistically until Grade applies them.")
        return notes

    def _upcoming_dates(self, snap: dict, today: date, days: int = 30, past_days: int = 0, pending_only: bool = False) -> list[dict]:
        lo = today - timedelta(days=past_days)
        hi = today + timedelta(days=days)
        out: list[dict] = []
        for d in snap.get("dates") or []:
            dt = _parse_iso_local_dt(d.get("date"))
            if not dt or dt.date() < lo or dt.date() > hi:
                continue
            if pending_only and d.get("isGraded"):
                continue
            out.append(d | {"dt": dt})
        out.sort(key=lambda x: (x["dt"], x.get("subjectName") or "", x.get("title") or ""))
        return out

    def _fmt_overview(self, snap: dict, today: date, banner: list[str]) -> str:
        study = snap.get("study") or {}
        rec = snap.get("record") or {}
        title = study.get("name") or "Grade"
        inst = f" · {study['institution']}" if study.get("institution") else ""
        avg = f"avg **{_fmt_num(rec.get('average'))}**" if rec.get("average") is not None else "no average yet"
        cred = (f" · {_fmt_num(rec.get('passedCredits'))}/{_fmt_num(rec.get('totalCredits'))} ECTS"
                if rec.get("usesCredits") else "")
        out = [
            f"# {title}{inst}",
            f"{avg}{cred} · {rec.get('passedCount', 0)}/{rec.get('totalCount', 0)} passed · "
            f"changes {'enabled' if snap.get('allowsChanges') is not False else 'disabled'} in Grade",
            "",
        ]
        if banner:
            out += [*banner, ""]

        # Today's classes
        classes = _expand_classes(snap, today, today)
        out.append(f"## Today's classes ({today.isoformat()})")
        out.append("")
        if classes:
            for c in classes:
                room = f" · {c['location']}" if c["location"] else ""
                note = f" ({c['notes']})" if c["notes"] else ""
                out.append(f"- {c['start'][11:16]}–{c['end'][11:16]} **{c['title']}**{room}{note}")
        else:
            out.append("No classes today.")
        out.append("")

        # Upcoming dates
        upcoming = self._upcoming_dates(snap, today, days=30, pending_only=False)
        if not upcoming:
            upcoming = self._upcoming_dates(snap, today, days=180, pending_only=False)[:5]
        out.append("## Upcoming dates")
        out.append("")
        if upcoming:
            for d in upcoming[:10]:
                delta = (d["dt"].date() - today).days
                rel = "today" if delta == 0 else ("tomorrow" if delta == 1 else f"in {delta}d")
                graded = " · graded" if d.get("isGraded") else ""
                pend = " · pending sync" if d.get("_pending") else ""
                out.append(f"- **{d['dt'].strftime('%Y-%m-%d %H:%M')}** ({rel}) · {d['subjectName']} · {d['title']} [{d.get('kind', 'other')}]{graded}{pend}")
        else:
            out.append("No upcoming dates.")
        out.append("")

        # Subjects by course
        out.append("## Subjects")
        out.append("")
        for course in snap.get("courses") or []:
            subjects = course.get("subjects") or []
            if not subjects:
                continue
            out.append(f"### {course.get('label') or f'Year {course.get('year')}'}")
            for s in subjects:
                act = _active_sitting(s)
                rng = f"{_fmt_num(act.get('worst'))}" if act.get("isComplete") else f"{_fmt_num(act.get('worst'))}–{_fmt_num(act.get('best'))}"
                need = f", needs {_fmt_num(act['neededAverage'])}" if act.get("neededAverage") is not None and not act.get("isComplete") else ""
                verdict = act.get("verdict") or act.get("status") or ""
                out.append(f"- `grade:{s['name']}` ({s.get('termLabel', '')}, {_fmt_num(s.get('ectsCredits'))} ECTS): {rng} ({verdict}{need})")
            out.append("")

        out.append("Paths: `grade:dates` (`grade:fechas`), `grade:schedule` (`grade:horario`), `grade:record` (`grade:expediente`), `grade:<subject>`.")
        return "\n".join(out).rstrip()

    def _fmt_dates(self, snap: dict, today: date, banner: list[str]) -> str:
        out = ["# Grade · Dates", ""]
        if banner:
            out += [*banner, ""]
        upcoming = self._upcoming_dates(snap, today, days=180, pending_only=False)
        out.append("## Upcoming")
        out.append("")
        if upcoming:
            for d in upcoming:
                delta = (d["dt"].date() - today).days
                rel = "today" if delta == 0 else ("tomorrow" if delta == 1 else f"in {delta}d")
                end_dt = _parse_iso_local_dt(d.get("endDate")) if d.get("endDate") else None
                end_str = f"–{end_dt.strftime('%H:%M')}" if end_dt and end_dt.date() == d["dt"].date() else ""
                flags = [d.get("kind") or "other"]
                if d.get("isGraded"):
                    flags.append("graded")
                if d.get("_pending"):
                    flags.append("pending sync")
                out.append(f"- **{d['dt'].strftime('%Y-%m-%d %H:%M')}{end_str}** ({rel}) · {d['subjectName']} · {d['title']} ({', '.join(flags)})")
        else:
            out.append("No upcoming dates.")
        past_ungraded = [d for d in self._upcoming_dates(snap, today, days=-1, past_days=30, pending_only=True)]
        if past_ungraded:
            out += ["", "## Recent without grade", ""]
            for d in past_ungraded:
                out.append(f"- {d['dt'].strftime('%Y-%m-%d %H:%M')} · {d['subjectName']} · {d['title']} [{d.get('kind', 'other')}]")
        return "\n".join(out).rstrip()

    def _fmt_schedule(self, snap: dict, today: date, banner: list[str]) -> str:
        out = ["# Grade · Schedule", ""]
        if banner:
            out += [*banner, ""]
        sc = _active_schedule(snap, today)
        if not sc:
            out.append("No class schedule configured in Grade.")
            return "\n".join(out)
        s0, s1 = _parse_iso_local_date(sc.get("startDate")), _parse_iso_local_date(sc.get("endDate"))
        out.append(f"Active timetable: **{sc.get('name') or 'Timetable'}** ({s0} → {s1})")
        out.append("")

        # This week (Mon..Sun)
        monday = today - timedelta(days=today.weekday())
        sunday = monday + timedelta(days=6)
        week_classes = _expand_classes(snap, monday, sunday)
        out.append(f"## This week ({monday.isoformat()} → {sunday.isoformat()})")
        out.append("")
        if week_classes:
            by_day: dict[str, list[dict]] = {}
            for c in week_classes:
                by_day.setdefault(c["date"], []).append(c)
            for d_iso in sorted(by_day):
                wd = _APPLE_LABEL[_apple_weekday(date.fromisoformat(d_iso))]
                out.append(f"### {wd} {d_iso}")
                for c in by_day[d_iso]:
                    room = f" · {c['location']}" if c["location"] else ""
                    note = f" · {c['notes']}" if c["notes"] else ""
                    out.append(f"- {c['start'][11:16]}–{c['end'][11:16]} **{c['title']}**{room}{note}")
            out.append("")
        else:
            out += ["No classes this week.", ""]

        # Weekly template
        out.append("## Weekly template")
        out.append("")
        by_wd: dict[int, list[dict]] = {}
        for c in sc.get("classes") or []:
            by_wd.setdefault(int(c.get("weekday") or 2), []).append(c)
        for wd in (2, 3, 4, 5, 6, 7, 1):
            items = sorted(by_wd.get(wd) or [], key=lambda x: (x.get("startMinutes", 0), x.get("title", "")))
            if not items:
                continue
            lines = []
            for c in items:
                lbl = f" ({c['label']})" if c.get("label") else ""
                rm = f" · {c['room']}" if c.get("room") else ""
                t = c.get("timeText") or f"{_minutes_to_hhmm(c.get('startMinutes', 0))}–{_minutes_to_hhmm(c.get('endMinutes', 0))}"
                lines.append(f"{t} {c.get('title')}{lbl}{rm}")
            out.append(f"- **{_APPLE_LABEL[wd]}**: " + "; ".join(lines))

        free = sc.get("freeDays") or []
        if free:
            out += ["", "## Free days / holidays", ""]
            for f in free:
                fs, fe = _parse_iso_local_date(f.get("start")), _parse_iso_local_date(f.get("end"))
                span = f"{fs}" if fs == fe else f"{fs} → {fe}"
                out.append(f"- {span}: {f.get('name') or 'Free'}")

        overrides = sc.get("overrides") or []
        if overrides:
            out += ["", "## Single-day changes", ""]
            for o in overrides[:20]:
                if o.get("isCancelled"):
                    detail = "cancelled"
                else:
                    bits = []
                    if o.get("start") or o.get("end"):
                        st = _parse_iso_local_dt(o.get("start"))
                        en = _parse_iso_local_dt(o.get("end"))
                        bits.append(f"{st.strftime('%H:%M') if st else '?'}–{en.strftime('%H:%M') if en else '?'}")
                    if o.get("room"):
                        bits.append(f"room {o['room']}")
                    if o.get("note"):
                        bits.append(str(o["note"]))
                    detail = ", ".join(bits) or "changed"
                out.append(f"- {o.get('day')}: {o.get('classTitle')} — {detail}")
        return "\n".join(out).rstrip()

    def _fmt_record(self, snap: dict, banner: list[str]) -> str:
        study = snap.get("study") or {}
        rec = snap.get("record") or {}
        out = [f"# Grade · Record ({study.get('name') or 'Study'})", ""]
        if banner:
            out += [*banner, ""]
        out.append(f"- Average: **{_fmt_num(rec.get('average'))}**")
        if rec.get("usesCredits"):
            out.append(f"- Credits: **{_fmt_num(rec.get('passedCredits'))} / {_fmt_num(rec.get('totalCredits'))} ECTS**")
        out.append(f"- Subjects: {rec.get('passedCount', 0)} passed · {rec.get('completedCount', 0)} completed · {rec.get('totalCount', 0)} total")
        if rec.get("byYear"):
            out += ["", "## By year", ""]
            for y in rec["byYear"]:
                cred = f" · {_fmt_num(y.get('passedCredits'))}/{_fmt_num(y.get('totalCredits'))} ECTS" if rec.get("usesCredits") else ""
                out.append(f"- **{y.get('label')}**: avg {_fmt_num(y.get('average'))}{cred} · {y.get('passedCount', 0)}/{y.get('totalCount', 0)} passed")
        completed = []
        for s in _all_subjects(snap):
            act = _active_sitting(s)
            if act.get("isComplete"):
                honors = " · MH" if s.get("hasHonors") else ""
                completed.append(f"- {s['name']} ({s.get('yearLabel', '')}, {_fmt_num(s.get('ectsCredits'))} ECTS): **{_fmt_num(act.get('worst'))}** ({act.get('label', '')}{honors})")
        if completed:
            out += ["", "## Completed subjects", "", *completed]
        if snap.get("archives"):
            out += ["", "## Archived studies", ""]
            for a in snap["archives"]:
                out.append(f"- **{a.get('name')}** ({a.get('institution') or a.get('studyType')}): avg {_fmt_num(a.get('average'))} · {a.get('subjectCount', 0)} subjects")
        return "\n".join(out).rstrip()

    def _fmt_subject(self, snap: dict, query: str, today: date, banner: list[str]) -> str:
        match, candidates = _find_subject(snap, query)
        if not match:
            if candidates:
                names = ", ".join(f"`grade:{s['name']}`" for s in candidates)
                raise GradeError(f"Multiple subjects match '{query}': {names}.")
            avail = ", ".join(f"`grade:{s['name']}`" for s in _all_subjects(snap))
            raise GradeError(f"Subject '{query}' not found in Grade. Available: {avail or 'none'}.")

        gen = f" · snapshot: {snap['generatedAt']}" if snap.get("generatedAt") else ""
        out = [
            f"# {match['name']}  (`grade:{match['name']}`)",
            f"{match.get('yearLabel', '')} · {match.get('termLabel', '')} · {_fmt_num(match.get('ectsCredits'))} ECTS · "
            f"active: {match.get('activeSession', 'ordinary')}{gen}",
            "",
        ]
        if banner:
            out += [*banner, ""]
        if match.get("annotations"):
            out += ["## Notes", "", str(match["annotations"]).strip(), ""]

        for key in ("ordinary", "extraordinary"):
            sit = match.get(key)
            if not sit:
                continue
            out.append(f"## {sit.get('label') or key.title()}")
            exam_dt = _parse_iso_local_dt(sit.get("examDate"))
            bits = [
                f"Status: **{sit.get('verdict') or sit.get('status')}**",
                f"range {_fmt_num(sit.get('worst'))}–{_fmt_num(sit.get('best'))} (pass ≥ {_fmt_num(sit.get('threshold'))})",
                f"{sit.get('enteredCount', 0)}/{sit.get('leafCount', 0)} graded",
            ]
            if sit.get("neededAverage") is not None and not sit.get("isComplete"):
                bits.append(f"needs **{_fmt_num(sit['neededAverage'])}** on remaining")
            if exam_dt:
                bits.append(f"exam {exam_dt.strftime('%Y-%m-%d %H:%M')}")
            out += ["", " · ".join(bits), ""]
            if sit.get("evaluation"):
                out += _fmt_eval_node(sit["evaluation"], 0)
                out.append("")

        subj_dates = [d for d in snap.get("dates") or [] if str(d.get("subjectID")) == str(match["id"])]
        if subj_dates:
            out += ["## Dates", ""]
            for d in subj_dates:
                dt = _parse_iso_local_dt(d.get("date"))
                when = dt.strftime("%Y-%m-%d %H:%M") if dt else str(d.get("date") or "")
                out.append(f"- **{when}** · {d['title']} [{d.get('kind', 'other')}]" + (" · graded" if d.get("isGraded") else ""))
            out.append("")

        sc = _active_schedule(snap, today)
        if sc:
            subj_classes = [c for c in sc.get("classes") or [] if str(c.get("subjectID") or "") == str(match["id"]) or _fold(c.get("title") or "") == _fold(match["name"])]
            if subj_classes:
                out += ["## Weekly classes", ""]
                for c in subj_classes:
                    rm = f" · {c['room']}" if c.get("room") else ""
                    lbl = f" ({c['label']})" if c.get("label") else ""
                    out.append(f"- {_APPLE_LABEL.get(c.get('weekday', 2), '')} {c.get('timeText') or _minutes_to_hhmm(c.get('startMinutes', 0))}{lbl}{rm}")
        return "\n".join(out).rstrip()


def _active_sitting(subject: dict) -> dict:
    if subject.get("activeSession") == "extraordinary" and subject.get("extraordinary"):
        return subject["extraordinary"]
    return subject.get("ordinary") or {}


def _fmt_eval_node(node: dict, depth: int) -> list[str]:
    indent = "  " * depth
    name = node.get("name") or node.get("kind") or "Item"
    node_id = f" `{node['id']}`" if node.get("id") else ""
    bits: list[str] = []
    if node.get("variable"):
        bits.append(f"var {node['variable']}")
    w = node.get("weight")
    if w is not None:
        pct = w * 100 if w <= 1.0001 else w
        bits.append(f"{_fmt_num(pct)}%")
    if node.get("combination"):
        bits.append(str(node["combination"]))
    if node.get("isFinalExam"):
        bits.append("final exam")
    scale_max = node.get("scaleMax")
    if scale_max is not None and scale_max != 10:
        bits.append(f"/{_fmt_num(scale_max)}")
    g = node.get("grade")
    if isinstance(g, dict):
        bits.append(f"**{_fmt_num(g.get('value'))}/{_fmt_num(g.get('outOf'))}**")
        if g.get("carriedOver"):
            bits.append("carried over")
    elif node.get("kind") == "grade":
        bits.append("pending")
    if node.get("date"):
        dt = _parse_iso_local_dt(node["date"])
        if dt:
            bits.append(f"date {dt.strftime('%Y-%m-%d %H:%M')}")
    if node.get("minimum"):
        bits.append(f"min {node['minimum']}")
    if node.get("recovery"):
        bits.append(f"recovery: {node['recovery']}")
    if node.get("absorbedBy"):
        bits.append(f"absorbed by {node['absorbedBy']}")
    if node.get("expression"):
        bits.append(f"`{node['expression']}`")
    if node.get("parentCap") is not None:
        bits.append(f"cap {_fmt_num(node['parentCap'])}")
    suffix = f" ({', '.join(bits)})" if bits else ""
    lines = [f"{indent}- {name}{node_id}{suffix}"]
    for ch in node.get("children") or []:
        lines.extend(_fmt_eval_node(ch, depth + 1))
    return lines


def _clean_grade_date_times(start: str, end: str | None, all_day: bool) -> tuple[str, str | None]:
    """Convert Brain local date/time strings into Grade `set_date` format ('YYYY-MM-DDTHH:MM' or 'YYYY-MM-DD')."""
    s = start.strip()
    if all_day or len(s) == 10:
        d = C._date(s, "start")
        return d.isoformat(), None
    st = _parse_iso_local_dt(s)
    if not st:
        raise GradeError("`start` must be 'YYYY-MM-DD HH:MM' or 'YYYY-MM-DD'.")
    start_out = st.strftime("%Y-%m-%dT%H:%M")
    if not end:
        return start_out, None
    e = str(end).strip()
    if re.fullmatch(r"\d{1,2}:\d{2}", e):
        h, m = map(int, e.split(":"))
        en = st.replace(hour=h, minute=m)
        if en <= st:
            en += timedelta(days=1)
        return start_out, en.strftime("%Y-%m-%dT%H:%M")
    en = _parse_iso_local_dt(e)
    if not en:
        raise GradeError("`end` must be 'YYYY-MM-DD HH:MM' or 'HH:MM'.")
    return start_out, en.strftime("%Y-%m-%dT%H:%M")
