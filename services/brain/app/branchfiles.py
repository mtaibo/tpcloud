"""Each branch's files: the Store folders a branch has, what the owner hides, and what each file is for.

Every branch has its own folder in Store without anyone setting it up: `Brain/<branch>` (Store's
`Brain/` mirrors the tree; `Brain/inbox/` is what the owner hands to an AI). A branch can also be
given other folders by listing them in its folder note's `sources` (`store:UDC/Q3/EC`). Whoever can
see the branch finds and reads those files live from Store: a PDF uploaded today is there today,
read as text by the server (no AI in between). The owner can hide any file or folder from every AI.
What each file is for is a line under `## Files` in the folder's note, which any AI with write
access fills in for the files nobody has described yet. (`_files.md` tables were the first way of
keeping it, before brain 2; `layout` moves them into the section.)
"""

from __future__ import annotations

import re
import sqlite3
import threading

FILES_NOTE = "_files.md"  # the first layout's table, only read by the migration
STORE_ROOT = "Brain"      # Store's folder that mirrors the tree
_LINE = re.compile(r"^-\s*`([^`]+)`\s*(?::\s*(.*))?$")
_SECTION = re.compile(r"(?m)^## Files[ \t]*$")
_ROW = re.compile(r"^\|\s*`([^`]+)`\s*\|\s*(.*?)\s*\|\s*$")

HIDDEN_SCHEMA = """
create table if not exists hidden_files (
    owner text not null,
    path text not null,
    primary key (owner, path)
);
"""


def under(path: str, folder: str) -> bool:
    path, folder = path.strip("/"), folder.strip("/")
    return not folder or path == folder or path.startswith(folder + "/")


def own_folder(branch: str) -> str:
    """A branch's own Store folder: `projects/tpcloud` → `Brain/projects/tpcloud` (the root's is `Brain`)."""
    branch = branch.strip("/")
    return f"{STORE_ROOT}/{branch}" if branch else STORE_ROOT


def store_folders(sources: list[str]) -> list[str]:
    return [s[len("store:"):].strip().strip("/") for s in sources if s.startswith("store:") and s[len("store:"):].strip("/ ")]


class Hidden:
    """Files and folders the owner keeps away from every AI."""

    def __init__(self, db: sqlite3.Connection, lock: threading.RLock):
        self.db = db
        self.lock = lock
        with self.lock:
            self.db.executescript(HIDDEN_SCHEMA)
            self.db.commit()

    def list(self, owner: str) -> list[str]:
        with self.lock:
            return [r[0] for r in self.db.execute("select path from hidden_files where owner = ? order by path", (owner,))]

    def set(self, owner: str, path: str, hidden: bool) -> None:
        path = path.strip().strip("/")
        if not path or ".." in path.split("/"):
            raise ValueError("Invalid path.")
        with self.lock:
            if hidden:
                self.db.execute("insert or ignore into hidden_files values (?, ?)", (owner, path))
            else:
                self.db.execute("delete from hidden_files where owner = ? and path = ?", (owner, path))
            self.db.commit()

    def covers(self, owner: str, path: str, hidden: list[str] | None = None) -> bool:
        return any(under(path, h) for h in (hidden if hidden is not None else self.list(owner)))


def parse_table(text: str) -> dict[str, str]:
    """`_files.md` → {path: purpose}. Rows without a purpose are kept with ''."""
    out = {}
    for line in (text or "").splitlines():
        m = _ROW.match(line.strip())
        if m and m.group(1) != "Archivo":
            out[m.group(1).strip("/")] = m.group(2).strip()
    return out


def parse_section(body: str) -> dict[str, str]:
    """A folder note's `## Files` section → {path: purpose}."""
    m = _SECTION.search(body or "")
    if not m:
        return {}
    out = {}
    for line in body[m.end():].splitlines():
        if line.startswith("## "):
            break
        found = _LINE.match(line.strip())
        if found:
            out[found.group(1).strip("/")] = (found.group(2) or "").strip()
    return out


def set_section(body: str, rows: dict[str, str]) -> str:
    """The body with its `## Files` section holding `rows` (added at the end if missing, dropped if empty)."""
    lines = [f"- `{p}`: {rows[p]}" if rows[p] else f"- `{p}`" for p in sorted(rows)]
    m = _SECTION.search(body or "")
    if m:
        rest = body[m.end():]
        nxt = re.search(r"(?m)^## ", rest)
        after = rest[nxt.start():] if nxt else ""
        before = body[:m.start()].rstrip("\n")
        block = ("\n\n## Files\n\n" + "\n".join(lines) + "\n") if lines else "\n"
        return before + block + (("\n" + after) if after else "")
    if not lines:
        return body
    return (body or "").rstrip("\n") + "\n\n## Files\n\n" + "\n".join(lines) + "\n"
