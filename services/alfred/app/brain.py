"""The brain read straight from Python, without Claude: what the scheduler needs to know every few
minutes (today's events) shouldn't cost a Claude turn.

A small MCP client over streamable HTTP (JSON-RPC by POST, the answer as JSON or as server-sent
events) and a parser for the `calendar` tool's text."""

import itertools
import json
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, time

import httpx

log = logging.getLogger("alfred.brain")

PROTOCOL = "2025-06-18"


class BrainError(Exception):
    pass


class Brain:
    def __init__(self, url: str, token: str, client: httpx.AsyncClient | None = None):
        self._url = url
        self._headers = {"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"}
        self._http = client or httpx.AsyncClient(timeout=httpx.Timeout(30))
        self._session: str | None = None
        self._ids = itertools.count(1)

    async def _post(self, body: dict) -> dict | None:
        headers = dict(self._headers)
        if self._session:
            headers["Mcp-Session-Id"] = self._session
        try:
            r = await self._http.post(self._url, json=body, headers=headers)
        except httpx.HTTPError as e:
            raise BrainError(f"{body.get('method')}: {type(e).__name__}") from None
        if r.status_code == 404 and self._session:
            self._session = None  # the server forgot the session: start again
            raise BrainError("session expired")
        if r.status_code >= 400:
            raise BrainError(f"{body.get('method')}: HTTP {r.status_code}")
        self._session = r.headers.get("mcp-session-id", self._session)
        if "id" not in body or not r.content:
            return None
        if r.headers.get("content-type", "").startswith("text/event-stream"):
            for line in r.text.splitlines():
                if line.startswith("data:"):
                    msg = json.loads(line[5:])
                    if msg.get("id") == body["id"]:
                        return msg
            raise BrainError(f"{body['method']}: no answer in the stream")
        return r.json()

    async def _request(self, method: str, params: dict) -> dict:
        msg = await self._post({"jsonrpc": "2.0", "id": next(self._ids), "method": method, "params": params})
        if not msg or "error" in msg:
            raise BrainError(f"{method}: {(msg or {}).get('error')}")
        return msg["result"]

    async def _start(self) -> None:
        await self._request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                           "clientInfo": {"name": "alfred", "version": "1"}})
        await self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})

    async def tool(self, name: str, **args) -> str:
        """Calls a brain tool and returns its text."""
        for attempt in (1, 2):
            if self._session is None:
                await self._start()
            try:
                result = await self._request("tools/call", {"name": name, "arguments": args})
                break
            except BrainError:
                if attempt == 2 or self._session is not None:
                    raise
        text = "\n".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")
        if result.get("isError"):
            raise BrainError(f"{name}: {text[:200]}")
        return text

    async def calendar(self, day: date, days: int = 1) -> list["Event"]:
        return parse_calendar(await self.tool("calendar", start=day.isoformat(), days=days))

    async def close(self) -> None:
        await self._http.aclose()


@dataclass(frozen=True)
class Event:
    id: str
    title: str
    day: date
    start: time | None  # None: all day
    end: time | None
    kind: str
    calendar: str
    location: str = ""
    checkpoint: bool = False

    @property
    def starts(self) -> datetime | None:
        return datetime.combine(self.day, self.start) if self.start else None


_DAY = re.compile(r"^## \w+ (\d{4}-\d{2}-\d{2})")
_LINE = re.compile(r"^- (.+?) · \*\*(.+?)\*\* · (.+)$")
_TIMES = re.compile(r"^(\d{1,2}):(\d{2})(?:\s*[–-]\s*(\d{1,2}):(\d{2}))?$")


def parse_calendar(text: str) -> list[Event]:
    """The events in the text of the brain's `calendar` tool, one per line under each day:
    `- 10:00–12:00 · **Gimnasio** · gym · Rutina · at Place · checkpoint · repeats · `e_x@2027-01-04``."""
    events, day = [], None
    for line in text.splitlines():
        if m := _DAY.match(line):
            day = date.fromisoformat(m.group(1))
            continue
        if day is None or not line.startswith("- ") or line.startswith("- Due:"):
            continue
        # The title may hold « · » itself (`**Gimnasio · Push**`): take it whole between the stars.
        m = _LINE.match(line)
        if not m:
            continue
        when, title, rest = m.group(1), m.group(2), [p.strip() for p in m.group(3).split(" · ")]
        if len(rest) < 3 or not rest[-1].startswith("`"):
            continue
        start = end = None
        if t := _TIMES.match(when):
            start = time(int(t.group(1)), int(t.group(2)))
            if t.group(3):
                end = time(int(t.group(3)) % 24, int(t.group(4)))
        extra = rest[2:-1]
        events.append(Event(
            id=rest[-1].strip("`"), title=title, day=day, start=start, end=end, kind=rest[0], calendar=rest[1],
            location=next((p[3:] for p in extra if p.startswith("at ")), ""),
            checkpoint="checkpoint" in extra,
        ))
    return events
