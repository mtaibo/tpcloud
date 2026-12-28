"""Who is asking and what they may see and do.

Two kinds of caller:
- the **owner**, signed in to TPCloud (the panel): sees and changes everything, `secret` included;
- an **AI** through a grant: sees only the branches its grant allows, never above its ceiling and
  never a `secret` note, and writes only as its write mode says.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from .grants import Grant

ORDER = {"public": 0, "normal": 1, "private": 2, "secret": 3}

# Every grant can read these: the brain's own note and the manual for AIs.
ALWAYS_READABLE = ("brain.md", "manual/**")
# What `append` lets an AI create: captures, task inbox captures, saved sessions and journal lines.
APPEND_PATHS = ("inbox/**", "tasks/inbox/**", "**/sessions/**", "journal/**")
# Store folders a wildcard never reaches: the common folder every account shares, and the photo library.
RESERVED_STORE = ("shared", "photos")


@lru_cache(maxsize=512)
def _compile(pattern: str) -> re.Pattern:
    """`projects/**` (a folder and everything under it), `me/profile*`, `**` (everything).

    A pattern with no wildcard means that note or that folder with everything in it.
    """
    pattern = pattern.strip("/")
    if not any(c in pattern for c in "*?"):
        return re.compile(re.escape(pattern) + r"(?:\.md|/.*)?\Z")
    if pattern.endswith("/**") and not any(c in pattern[:-3] for c in "*?"):
        # `X/**` is the folder X and everything in it: X itself too (deleting or moving the folder).
        return re.compile(re.escape(pattern[:-3]) + r"(?:/.*)?\Z")
    out = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append(r"(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(r".*")
            i += 2
        elif pattern[i] == "*":
            out.append(r"[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append(r"[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + r"\Z")


def matches(path: str, patterns) -> bool:
    return any(_compile(p).match(path) for p in patterns)


@dataclass
class Access:
    owner: str                 # the account whose brain this is
    grant: Grant | None = None  # None = the owner themselves
    ip: str | None = None

    @property
    def is_owner(self) -> bool:
        return self.grant is None

    @property
    def actor(self) -> str:
        return "owner" if self.grant is None else self.grant.name

    @property
    def author(self) -> str:
        if self.grant is None:
            return f"{self.owner.split('@')[0]} <{self.owner}>"
        return self.grant.author

    @property
    def write_mode(self) -> str:
        return "write" if self.grant is None else self.grant.write

    def sensitivities(self) -> list[str]:
        if self.grant is None:
            return list(ORDER)
        top = ORDER.get(self.grant.ceiling, 1)
        return [s for s, n in ORDER.items() if n <= min(top, ORDER["private"])]

    def branch_allowed(self, path: str) -> bool:
        if self.grant is None:
            return True
        if matches(path, ALWAYS_READABLE):
            return True
        return matches(path, self.grant.allow) and not matches(path, self.grant.deny)

    def can_see(self, path: str, sensitivity: str) -> bool:
        return sensitivity in self.sensitivities() and self.branch_allowed(path)

    def folder_visible(self, folder: str) -> bool:
        """Whether a folder could hold anything this caller sees (for the tree)."""
        if self.grant is None or not folder:
            return True
        probe = folder.strip("/") + "/x.md"
        if self.branch_allowed(probe):
            return True
        # A folder above an allowed one (`udc/` when only `udc/so/**` is allowed) is shown too.
        prefix = folder.strip("/") + "/"
        return any(p.strip("/").startswith(prefix) for p in self.grant.allow)

    def _files_match(self, path: str, *lists: list[str]) -> bool:
        """Whether a grant's Store patterns cover `path`. `shared/` (every account's common folder) and
        `photos/` (the library, reached only through `photos`) are never covered by a wildcard like
        `**`: only by a pattern that names them (compared case-insensitively for APFS/exFAT safety)."""
        from .sources import allowed

        patterns = [p for ps in lists for p in ps]
        top = path.strip("/").split("/", 1)[0].casefold()
        if top in RESERVED_STORE:
            patterns = [p for p in patterns if p.strip("/").split("/", 1)[0].casefold() == top]
        return allowed(path, patterns)

    def can_file(self, path: str) -> bool:
        return self.grant is None or self._files_match(path, self.grant.files, self.grant.files_write,
                                                       self.grant.files_delete)

    def can_file_write(self, path: str) -> bool:
        return self.grant is None or self._files_match(path, self.grant.files_write, self.grant.files_delete)

    def can_file_delete(self, path: str) -> bool:
        return self.grant is None or self._files_match(path, self.grant.files_delete)

    def can_repo(self, name: str) -> bool:
        from .sources import allowed

        if self.grant is None:
            return True
        short = name.split("/", 1)[-1]
        return allowed(name, self.grant.repos) or allowed(short, self.grant.repos)

    def can_grade(self, write: bool = False) -> bool:
        if self.grant is None:
            return True
        return self.grant.grade == "write" if write else self.grant.grade in ("read", "write")

    def can_module(self, name: str) -> bool:
        return self.grant is None or name in self.grant.modules

    def can_delete(self, path: str) -> bool:
        """Whether this caller may delete a note: the owner always; an AI that writes, for inbox captures
        and for whatever the owner gave it to delete (`deletes`, asked for with `request_access`)."""
        if self.grant is None:
            return True
        if matches(path, self.grant.deny):
            return False
        if self.grant.write != "write" or self.write_level(path) != "write" and not path.startswith(("inbox/", "tasks/inbox/")):
            return False
        capture = path.startswith(("inbox/", "tasks/inbox/")) and path.rsplit("/", 1)[-1] not in ("inbox.md",)
        return capture or matches(path, self.grant.deletes)

    def write_level(self, path: str) -> str:
        """What this caller may do to `path`: none, append, propose or write."""
        if self.grant is None:
            return "write"
        if matches(path, self.grant.deny):
            return "none"
        if path.startswith("manual/") and not self.grant.system:
            return "none"
        mode = self.grant.write
        if mode == "none":
            return "none"
        in_branch = matches(path, self.grant.allow)
        if mode == "append":
            return "append" if matches(path, APPEND_PATHS) and (in_branch or path.startswith(("inbox/", "tasks/inbox/", "journal/"))) else "none"
        if not in_branch and not path.startswith("manual/"):
            # Captures and journal lines are always allowed to a writing grant (unless explicitly denied above).
            return "append" if path.startswith(("inbox/", "tasks/inbox/", "journal/")) else "none"
        return mode

    def describe(self) -> str:
        """A short text for the AI: what it can do here."""
        if self.grant is None:
            return "You act as the owner: you can read and change everything."
        g = self.grant
        allow = ", ".join(g.allow) or "nothing beyond the map"
        deny = f" (except {', '.join(g.deny)})" if g.deny else ""
        writes = {
            "none": "You can only read.",
            "append": "You can add captures (`capture`) and save sessions (`save_session`), but not change notes.",
            "propose": "Your changes to notes are proposals the owner approves in the panel; captures and saved sessions are written directly.",
            "write": "You can create and change notes; every change is recorded and can be undone.",
        }[g.write]
        private = "You can also see private notes." if g.ceiling == "private" else "Private notes are hidden from you."
        system = " You may edit the manual (`manual/`)." if g.system else ""
        files = (" Files: those of the branches you can see (each has `Brain/<branch>` in Store, plus any folder it's given)"
                 + (f", and {', '.join(g.files)}." if g.files else "."))
        if g.files_write:
            files += f" You may upload, move and rename files in: {', '.join(g.files_write)}."
        if g.files_delete:
            files += f" You may permanently delete files and folders in: {', '.join(g.files_delete)}."
        repos = f" Repos you may read: {', '.join(g.repos)}." if g.repos else " No repos."
        if g.deletes:
            repos += f" You may delete: {', '.join(g.deletes)}."
        if g.custody:
            repos += " Custody: you may ask for codes kept from the owner (`escrow`), only for a justified cause (manual/notes § Custody)."
        if g.albums:
            repos += (f" Photos: you see the last 24 hours of the library (`photos`) and may add them to "
                      f"{', '.join(g.albums)} (`add_to_album`).")
        if g.grade == "read":
            repos += " Grade: you may read grades, dates and timetable (`open('grade:')`, also in `calendar`)."
        elif g.grade == "write":
            repos += " Grade: you may read (`open('grade:')`, `calendar`) and change grades, dates and classes (`grade_change`, or `save_event` on Grade events)."
        return f"Access: {g.name}. Branches: {allow}{deny}. {private} {writes}{system}{files}{repos}"
