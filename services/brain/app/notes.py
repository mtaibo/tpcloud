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
TYPES = ("project", "architecture", "decision", "guide", "topic", "person", "session", "profile", "journal", "source",
         "task", "note")
# Older names still read: `rule` was what the manual's notes were called before they became guides.
TYPE_ALIASES = {"rule": "guide"}

# The manual for AIs: how to talk to the owner, their code and design style, how to write here.
MANUAL = "manual"
# The brain's own note (the root of the tree). Every other folder's note is named after the folder:
# `projects/tpcloud/tpcloud.md`. Nothing starts with `_` (Miguel, 2026-12-07: «se ve raro»).
ROOT_NOTE = "brain.md"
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


def folder_note(folder: str) -> str:
    """The note that describes a folder: `projects/tpcloud` → `projects/tpcloud/tpcloud.md`."""
    folder = folder.strip("/")
    return f"{folder}/{folder.rsplit('/', 1)[-1]}.md" if folder else ROOT_NOTE


def is_folder_note(path: str) -> bool:
    if path == ROOT_NOTE:
        return True
    folder, _, name = path.rpartition("/")
    return bool(folder) and name == folder.rsplit("/", 1)[-1] + ".md"


def described_folder(path: str) -> str | None:
    """The folder a folder note describes ('' for the root), or None for any other note."""
    if path == ROOT_NOTE:
        return ""
    return path.rpartition("/")[0] if is_folder_note(path) else None


def legacy_path(ref: str) -> str:
    """A path written before the brain 2 layout (2026-12-07), in the new one: `_system/x` → `manual/x`,
    `a/b/_index(.md)` → `a/b/b(.md)`, `_index` → `brain`. Anything else comes back unchanged."""
    ref = ref.strip()
    md = ref.endswith(".md")
    bare = ref.removesuffix(".md").strip("/")
    if bare == "_system" or bare.startswith("_system/"):
        bare = MANUAL + bare[len("_system"):]
        if bare == f"{MANUAL}/rules":
            bare = f"{MANUAL}/writing"
        elif bare == f"{MANUAL}/note-format":
            bare = f"{MANUAL}/notes"
    if bare == "_index":
        bare = ROOT_NOTE.removesuffix(".md")
    elif bare.endswith("/_index"):
        bare = folder_note(bare[: -len("/_index")]).removesuffix(".md")
    return bare + (".md" if md else "")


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
        return self.path.startswith("tasks/inbox/") and not is_folder_note(self.path)

    @property
    def is_task(self) -> bool:
        if self.is_task_inbox or is_folder_note(self.path):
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
        value = TYPE_ALIASES.get(value, value)
        if value in TYPES:
            return value
        if self.path.startswith(MANUAL + "/") and not is_folder_note(self.path):
            return "guide"
        if is_folder_note(self.path):
            return "topic"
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


def header_error(text: str) -> str | None:
    """Why a note's header (the YAML between `---` lines at the top) can't be read, or None."""
    m = _FRONT.match(text)
    if not m:
        return None
    try:
        meta = yaml.safe_load(m.group(1))
    except yaml.YAMLError as e:
        where = getattr(e, "problem_mark", None)
        line = f" (line {where.line + 2})" if where is not None else ""
        return (f"its header isn't valid YAML{line}: {getattr(e, 'problem', None) or e}. Quote any value "
                "that contains `: ` or starts with a special character, e.g. `use_when: \"Always: …\"`.")
    if meta is not None and not isinstance(meta, dict):
        return "its header must be `key: value` lines."
    return None


_TOP_LINE = re.compile(r"^([A-Za-z_][\w-]*):[ \t]+(.+?)[ \t]*$")
_FLOW_OPTIONAL = re.compile(r"(?<=[:,{\[ ])\s*([A-Za-z_][\w|]*\?)(?=\s*[,}\]])")


def repair_header(text: str) -> str | None:
    """The two header mistakes models keep making, fixed the one way they can be: a plain value holding
    `: ` (`summary: Plan: exams`) gets quoted, and an optional type in a flow map (`{note: text?}`) gets
    quoted too. None when there's nothing to repair or the result still isn't valid YAML."""
    m = _FRONT.match(text)
    if not m or header_error(text) is None:
        return None
    lines = []
    for line in m.group(1).splitlines():
        found = _TOP_LINE.match(line)
        if found:
            key, value = found.groups()
            if value.startswith("{") or value.startswith("["):
                line = f"{key}: " + _FLOW_OPTIONAL.sub(lambda x: f" '{x.group(1)}'", value)
            elif value[0] not in "'\"|>&*!%@`#" and (": " in value or value.endswith(":") or " #" in value):
                line = f"{key}: '" + value.replace("'", "''") + "'"
        lines.append(line)
    head = "\n".join(lines)
    fixed = f"---\n{head}\n---\n" + text[m.end():]
    return fixed if header_error(fixed) is None and fixed != text else None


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
    # A folder's own note stands for the folder: `projects/tpcloud/tpcloud` → `projects/tpcloud`.
    if "/" in s and is_folder_note(s + ".md"):
        s = s.rpartition("/")[0]
    return s or None


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)
