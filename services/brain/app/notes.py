"""What a note is: Markdown with an optional YAML header, and the links inside it.

A note is a `.md` file in the vault. Its header (frontmatter) is optional, so plain Markdown
written by hand or imported from elsewhere is a note too: the title then comes from the first
`# heading` or the file name.
"""

from __future__ import annotations

import hashlib
import os
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

import yaml

SENSITIVITIES = ("public", "normal", "private", "secret")
TYPES = ("project", "topic", "person", "decision", "session", "profile", "journal", "source", "rule", "task", "note")
TASK_STATES = ("todo", "doing", "done", "cancelled")
PRIORITIES = ("urgent", "high", "normal", "low")

_FRONT = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n?", re.S)
_LINK = re.compile(r"\[\[([^\]\|#\n]+)(?:#[^\]\|\n]*)?(?:\|([^\]\n]+))?\]\]")
_MDLINK = re.compile(r"\[[^\]\n]*\]\(([^)\s]+\.md)(?:#[^)]*)?\)")
_H1 = re.compile(r"^#\s+(.+?)\s*#*\s*$", re.M)

_ULID_CHARS = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def new_id() -> str:
    """A ULID: sortable by creation time, stable across renames."""
    ms = int(time.time() * 1000)
    rand = int.from_bytes(os.urandom(10), "big")
    value = (ms << 80) | rand
    out = []
    for _ in range(26):
        out.append(_ULID_CHARS[value & 31])
        value >>= 5
    return "".join(reversed(out))


def version_of(text: str) -> str:
    """A note's version: a short hash of its exact text. Edits must name the version they read."""
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def today() -> str:
    return date.today().isoformat()


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@dataclass
class Note:
    path: str
    meta: dict = field(default_factory=dict)
    body: str = ""

    @property
    def title(self) -> str:
        if self.meta.get("title"):
            return str(self.meta["title"])
        m = _H1.search(self.body)
        if m:
            return m.group(1).strip()
        name = self.path.rsplit("/", 1)[-1].removesuffix(".md")
        if name == "_index":
            parent = self.path.rsplit("/", 2)
            name = parent[-2] if len(parent) > 1 else "brain"
        return name.replace("-", " ").replace("_", " ").strip() or name

    @property
    def label(self) -> str:
        """A short display name for the graph and lists ('Design system'), when the title is long."""
        value = self.meta.get("label")
        return str(value).strip() if value else ""

    @property
    def sensitivity(self) -> str:
        value = str(self.meta.get("sensitivity", "normal")).lower()
        return value if value in SENSITIVITIES else "normal"

    @property
    def due(self) -> str | None:
        """A deadline (YYYY-MM-DD), for practices, deliveries and anything with a date to meet."""
        value = self.meta.get("due")
        return str(value)[:10] if value and re.match(r"\d{4}-\d{2}-\d{2}", str(value)) else None

    @property
    def sources(self) -> list[str]:
        """What this note's subject lives in besides the brain: 'repo:owner/name', 'store:Folder/…'."""
        value = self.meta.get("sources") or []
        if isinstance(value, str):
            value = [value]
        return [str(v).strip() for v in value if str(v).strip()]

    @property
    def status(self) -> str:
        """current (default), superseded (kept for history; something newer replaced it), draft."""
        value = str(self.meta.get("status", "current")).lower()
        return value if value in ("current", "superseded", "draft") else "current"

    @property
    def is_task_inbox(self) -> bool:
        return self.path.startswith("tasks/inbox/") and not self.path.endswith("_index.md")

    @property
    def is_task(self) -> bool:
        if self.is_task_inbox or self.path.endswith("/_index.md") or self.path == "_index.md":
            return False
        raw = str(self.meta.get("type", "")).lower()
        return raw == "task" or self.path.startswith("tasks/")

    @property
    def task_state(self) -> str | None:
        """todo, doing, done or cancelled (for task notes)."""
        value = str(self.meta.get("state") or self.meta.get("task_state") or "").lower()
        if value in TASK_STATES:
            return value
        return "todo" if self.is_task else None

    @property
    def priority(self) -> str | None:
        """urgent, high, normal or low (for task notes)."""
        value = str(self.meta.get("priority") or "").lower()
        if value in PRIORITIES:
            return value
        return "normal" if self.is_task else None

    @property
    def project(self) -> str | None:
        """Branch or note this task belongs to, e.g. 'projects/tpcloud', 'udc/diseno-software', 'me/erasmus'."""
        raw = self.meta.get("project")
        return normalize_project(raw)

    @property
    def type(self) -> str:
        value = str(self.meta.get("type", "")).lower()
        if value in TYPES:
            return value
        if self.path.endswith("/_index.md") or self.path == "_index.md":
            return "topic"
        if self.path.startswith("_system/"):
            return "rule"
        if self.path.startswith("tasks/") and not self.is_task_inbox:
            return "task"
        return "note"

    @property
    def tags(self) -> list[str]:
        tags = self.meta.get("tags") or []
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",")]
        return [str(t) for t in tags if str(t).strip()]

    @property
    def summary(self) -> str:
        if self.meta.get("summary"):
            return str(self.meta["summary"])
        for line in self.body.splitlines():
            line = line.strip()
            if line and not line.startswith(("#", "|", "```", "---", "<", "!")):
                return (line[:197] + "…") if len(line) > 200 else line
        return ""

    def links(self) -> list[str]:
        """Targets of `[[wiki links]]` and relative `[text](file.md)` links, as written."""
        found = [m.group(1).strip() for m in _LINK.finditer(self.body)]
        for m in _MDLINK.finditer(self.body):
            target = m.group(1)
            if "://" not in target:
                found.append(resolve_relative(self.path, target))
        return found

    def render(self) -> str:
        if not self.meta:
            return self.body
        header = yaml.safe_dump(self.meta, allow_unicode=True, sort_keys=False, default_flow_style=None).strip()
        body = self.body if self.body.startswith("\n") else "\n" + self.body
        return f"---\n{header}\n---\n{body}"


def parse(path: str, text: str) -> Note:
    m = _FRONT.match(text)
    if not m:
        return Note(path=path, meta={}, body=text)
    try:
        meta = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError:
        return Note(path=path, meta={}, body=text)
    if not isinstance(meta, dict):
        return Note(path=path, meta={}, body=text)
    # YAML turns 2026-12-02 into a date; keep everything plain text so it round-trips.
    meta = {str(k): (v.isoformat() if isinstance(v, (date, datetime)) else v) for k, v in meta.items()}
    return Note(path=path, meta=meta, body=text[m.end():])


def resolve_relative(from_path: str, target: str) -> str:
    base = from_path.rsplit("/", 1)[0] if "/" in from_path else ""
    parts = [p for p in (base.split("/") if base else [])]
    for piece in target.split("/"):
        if piece in ("", "."):
            continue
        if piece == "..":
            if parts:
                parts.pop()
        else:
            parts.append(piece)
    return "/".join(parts)


_SLUG_KEEP = re.compile(r"[^a-z0-9]+")


def slug(text: str, limit: int = 60) -> str:
    import unicodedata

    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    out = _SLUG_KEEP.sub("-", plain).strip("-")
    return out[:limit].strip("-") or "note"


def normalize_project(value) -> str | None:
    if not value:
        return None
    s = str(value).strip()
    if s.startswith("[[") and s.endswith("]]"):
        s = s[2:-2].split("|", 1)[0].split("#", 1)[0].strip()
    s = s.strip("/")
    if s.endswith("/_index.md"):
        s = s[:-len("/_index.md")]
    elif s.endswith("/_index"):
        s = s[:-len("/_index")]
    elif s.endswith(".md"):
        s = s[:-3]
    s = s.strip("/")
    return s or None


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)
