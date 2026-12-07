"""Bring a vault written in the first layout to the brain 2 one (agreed with Miguel, 2026-12-07).

- `_system/` → `manual/` (`rules.md` → `writing.md`, `note-format.md` → `notes.md`, both rewritten
  with the current text);
- every folder's `_index.md` → a note named after the folder (`projects/tpcloud/tpcloud.md`), the
  root's → `brain.md`;
- every `_files.md` table → a `## Files` section in its folder's note;
- every link and path mention updated to match.

It runs by itself when a brain opens, as one commit (so it can be undone from the history), and
does nothing on a vault that's already in the new layout.
"""

from __future__ import annotations

import os
import re

from . import branchfiles as BF
from . import defaults
from . import notes as N

MESSAGE = "refactor: move the brain to its second layout (manual/, folder notes named after their folder)"

_WIKI = re.compile(r"\[\[([^\]\|#\n]+)(#[^\]\|\n]*)?(\|[^\]\n]+)?\]\]")
_MD = re.compile(r"(\[[^\]\n]*\]\()([^)\s]+?\.md)(#[^)\s]*)?\)")
_SYSTEM = re.compile(r"(?<![\w/.-])_system/")
_INDEX_PATH = re.compile(r"(?<![\w/.-])((?:[\w.-]+/)*[\w.-]+)/_index(\.md)?\b")

# Notes whose old text was the seed: they get the current seed instead.
_REPLACED = {"_system/rules.md": defaults.WRITING, "_system/note-format.md": defaults.NOTES}


def needed(files: list[str]) -> bool:
    return any(_old_name(p) for p in files)


def _old_name(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return path.startswith("_system/") or name in ("_index.md", BF.FILES_NOTE)


def plan(read, files: list[str]) -> dict[str, str | None]:
    """The changes that bring `files` (read with `read(path)`) to the new layout: {path: text | None}."""
    if not needed(files):
        return {}
    present = set(files)
    rename: dict[str, str] = {}
    for p in files:
        if p.rsplit("/", 1)[-1] == BF.FILES_NOTE:
            continue
        new = N.legacy_path(p)
        if new != p:
            rename[p] = new
    # A note already sitting where a renamed one goes (say `projects/x/x.md` next to `projects/x/_index.md`)
    # steps aside instead of being overwritten.
    taken = set(present) | set(rename.values())
    for old, new in list(rename.items()):
        if new in present and new not in rename:
            stem, n = new.removesuffix(".md") + "-note", 1
            alt = f"{stem}.md"
            while alt in taken:
                n += 1
                alt = f"{stem}-{n}.md"
            rename[new] = alt
            taken.add(alt)

    def moved(path: str) -> str:
        return rename.get(path, path)

    texts: dict[str, str] = {}
    for p in files:
        if p.rsplit("/", 1)[-1] == BF.FILES_NOTE:
            continue
        text = read(p)
        if text is None:
            continue
        if p in _REPLACED:
            text = _keep_ids(read(p) or "", _REPLACED[p])
        elif p == "_index.md" and text.strip() == _OLD_ROOT.strip():
            text = defaults.ROOT
        texts[moved(p)] = _rewrite(text, p, moved(p), present, moved)

    # `_files.md` tables become a `## Files` section in their folder's note.
    for p in files:
        if p.rsplit("/", 1)[-1] != BF.FILES_NOTE:
            continue
        rows = BF.parse_table(N.parse(p, read(p) or "").body)
        folder = p.rpartition("/")[0]
        target = N.folder_note(folder)
        base = texts.get(target)
        if base is None:
            name = folder.rsplit("/", 1)[-1] or "Brain"
            base = N.Note(target, {"title": name, "type": "topic"}, f"# {name}\n").render()
        texts[target] = _add_files(base, rows) if rows else base

    for p in manual_seeds(set(texts) | {moved(p) for p in files}):
        texts[p] = defaults.seed_files()[p]

    changes: dict[str, str | None] = {}
    for p in files:
        if moved(p) != p or p.rsplit("/", 1)[-1] == BF.FILES_NOTE:
            changes[p] = None
    for p, text in texts.items():
        if text != (read(p) if p in present else None):
            changes[p] = text
    return changes


def manual_seeds(existing: set[str]) -> list[str]:
    """Seed notes of the manual a vault doesn't have yet."""
    return [p for p in defaults.seed_files() if p.startswith(N.MANUAL + "/") and p not in existing]


def migrate(vault) -> str | None:
    """Apply the plan to a vault as one commit. Returns the commit, or None when nothing was needed."""
    from .vault import SYSTEM_AUTHOR

    with vault.lock:
        files = vault.files()
        changes = plan(vault.read, files)
        if not changes:
            return None
        return vault.apply(changes, MESSAGE, SYSTEM_AUTHOR)


# ── rewriting ──

def _rewrite(text: str, old_path: str, new_path: str, present: set[str], moved) -> str:
    def wiki(m):
        target = m.group(1)
        new = N.legacy_path(target.strip())
        if new == target.strip():
            return m.group(0)
        return f"[[{new}{m.group(2) or ''}{m.group(3) or ''}]]"

    def md(m):
        target = m.group(2)
        if "://" in target or target.startswith(("mailto:", "/")):
            return m.group(0)
        absolute = N.resolve_relative(old_path, target)
        if absolute.rsplit("/", 1)[-1] == BF.FILES_NOTE:
            new_abs = N.folder_note(absolute.rpartition("/")[0])
        elif absolute in present:
            new_abs = moved(absolute)
        else:
            new_abs = N.legacy_path(absolute)
        if new_abs == absolute and new_path == old_path:
            return m.group(0)
        rel = os.path.relpath(new_abs, os.path.dirname(new_path) or ".")
        return f"{m.group(1)}{rel}{m.group(3) or ''})"

    text = _WIKI.sub(wiki, text)
    text = _MD.sub(md, text)
    text = _INDEX_PATH.sub(lambda m: N.legacy_path(m.group(0)), text)
    text = _SYSTEM.sub(N.MANUAL + "/", text)
    return text


def _keep_ids(old: str, new: str) -> str:
    """The new text, keeping the old note's id and creation date (so links by id still work)."""
    before = N.parse("x.md", old).meta
    note = N.parse("x.md", new)
    meta = {k: before[k] for k in ("id", "created") if before.get(k)}
    meta.update(note.meta)
    return N.Note("x.md", meta, note.body.lstrip("\n")).render()


def _add_files(text: str, rows: dict[str, str]) -> str:
    note = N.parse("x.md", text)
    lines = [f"- `{p}`: {rows[p]}" if rows[p] else f"- `{p}`" for p in sorted(rows)]
    body = note.body.rstrip("\n")
    if re.search(r"(?m)^## Files\s*$", body):
        body = re.sub(r"(?m)^## Files\s*$", "## Files\n\n" + "\n".join(lines), body, count=1)
    else:
        body += "\n\n## Files\n\n" + "\n".join(lines)
    return N.Note(note.path, note.meta, body + "\n").render() if note.meta else body + "\n"


_OLD_ROOT = """---
title: Brain
type: topic
summary: Everything about the owner, kept by them and the AIs they allow.
---

# Brain

The owner's second brain. Each folder is a branch, and its `_index.md` says what's in it.

- `me/` who the owner is: profile, preferences, history, people
- `projects/` everything they build, one folder per project
- `tasks/` actionable tasks and reminders linked to projects, plus `tasks/inbox/` for raw captures
- `topics/` what they think about, with the history of how their views changed
- `journal/` dated entries and the log of saved sessions
- `inbox/` quick captures waiting to be sorted
- `_system/` how this brain works
"""
