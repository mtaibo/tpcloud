"""Each branch's files: the Store folders a branch is given, what the owner hides, and what each file is for.

A branch gets folders by listing them in a note's `sources` (`store:UDC/Q3/EC`), usually its
`_index.md`. Whoever can see that note can find and read the files under those folders, live from
Store: a PDF uploaded today is there today, read as text by the server (no AI in between). The owner
can hide any file or folder from every AI. What each file is for lives in the branch's `_files.md`, a
plain table any AI with write access fills in for the files nobody has described yet.
"""

from __future__ import annotations

import re
import sqlite3
import threading

FILES_NOTE = "_files.md"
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


def render_table(title: str, folders: list[str], rows: dict[str, str], body_before: str = "") -> str:
    """The `_files.md` note. Anything written above the table by hand is kept."""
    head = ("---\n"
            f"title: \"Archivos · {title}\"\n"
            "label: Archivos\n"
            "type: source\n"
            f"summary: \"Para qué sirve cada archivo de {', '.join(folders) or 'las carpetas de esta rama'} en Store.\"\n"
            "---\n\n")
    intro = body_before.strip() or (
        "# Archivos\n\n"
        f"Carpetas de Store de esta rama: {', '.join(f'`{f}`' for f in folders) or '(ninguna)'}. "
        "Los archivos se leen en vivo desde Store (`files_list`, `files_read`); aquí solo se apunta para "
        "qué sirve cada uno.")
    lines = ["| Archivo | Para qué |", "|---|---|"]
    for path in sorted(rows):
        purpose = rows[path].replace("|", "/").replace("\n", " ").strip()
        lines.append(f"| `{path}` | {purpose} |")
    return head + intro + "\n\n" + "\n".join(lines) + "\n"


def split_note(body: str) -> str:
    """The part of a `_files.md` body above its table (to keep it when the table is rewritten)."""
    keep = []
    for line in body.splitlines():
        if line.strip().startswith("| Archivo") or _ROW.match(line.strip()):
            break
        keep.append(line)
    return "\n".join(keep).strip()
