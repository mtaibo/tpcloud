"""The vault: one user's brain as a folder of Markdown files under git.

Every change is one commit whose author is whoever made it (Miguel in the panel, or the AI
behind a grant), so the history says who wrote what and anything can be undone. Git is done
with dulwich (pure Python), so the host needs no `git` program.
"""

from __future__ import annotations

import io
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from dulwich import porcelain
from dulwich.bundle import read_bundle
from dulwich.object_store import tree_lookup_path
from dulwich.repo import Repo

from . import defaults

BRANCH = b"refs/heads/main"
SYSTEM_AUTHOR = "TPCloud Brain <brain@tpcloud>"


class VaultError(Exception):
    pass


@dataclass
class Revision:
    rev: str
    message: str
    author: str
    time: int


def check_path(path: str) -> str:
    """A safe path inside the vault: relative, no `..`, no hidden parts, no `.git`."""
    path = path.strip().strip("/").replace("\\", "/")
    if not path:
        raise VaultError("Empty path.")
    parts = path.split("/")
    for part in parts:
        if part in ("", ".", "..") or part.startswith(".") or "\0" in part:
            raise VaultError(f"Invalid path: {path}")
    if len(path) > 400:
        raise VaultError("Path too long.")
    return path


class Vault:
    def __init__(self, root: Path):
        self.root = root
        self.lock = threading.RLock()
        self._ensure()

    # ── setup ──

    def _ensure(self) -> None:
        with self.lock:
            if (self.root / ".git").is_dir():
                self.repo = Repo(str(self.root))
                return
            self.root.mkdir(parents=True, exist_ok=True)
            os.chmod(self.root, 0o700)
            self.repo = Repo.init(str(self.root))
            self.repo.refs.set_symbolic_ref(b"HEAD", BRANCH)
            files = defaults.seed_files()
            for path, text in files.items():
                self._write_file(path, text)
            self._commit(list(files), "chore: a new brain, with the rules every ai follows", SYSTEM_AUTHOR)

    # ── reading ──

    def head(self) -> str | None:
        try:
            return self.repo.refs[BRANCH].decode()
        except KeyError:
            return None

    def _safe_file(self, path: str) -> Path | None:
        """Resolves `path` inside `self.root` and refuses symlinks or anything outside `self.root`."""
        file = self.root / check_path(path)
        if file.is_symlink():
            return None
        root = self.root.resolve()
        try:
            resolved = file.resolve()
        except OSError:
            return None
        if not resolved.is_relative_to(root):
            return None
        return file

    def read(self, path: str) -> str | None:
        file = self._safe_file(path)
        if file is None:
            return None
        try:
            return file.read_text(encoding="utf-8")
        except (FileNotFoundError, IsADirectoryError):
            return None
        except UnicodeDecodeError:
            return None

    def exists(self, path: str) -> bool:
        file = self._safe_file(path)
        return file is not None and file.is_file()

    def files(self) -> list[str]:
        """Every Markdown file in the vault, as vault paths (symlinks skipped)."""
        out = []
        root = self.root.resolve()
        for dirpath, dirnames, filenames in os.walk(self.root, followlinks=False):
            dirnames[:] = sorted(
                d for d in dirnames if not d.startswith(".") and not (Path(dirpath) / d).is_symlink()
            )
            rel = os.path.relpath(dirpath, self.root)
            for name in sorted(filenames):
                if name.endswith(".md") and not name.startswith("."):
                    full = Path(dirpath) / name
                    if full.is_symlink() or not full.resolve().is_relative_to(root):
                        continue
                    out.append(name if rel == "." else f"{rel}/{name}".replace(os.sep, "/"))
        return out

    def mtime(self, path: str) -> float:
        try:
            return (self.root / path).stat().st_mtime
        except FileNotFoundError:
            return 0.0

    def history(self, path: str | None = None, limit: int = 50) -> list[Revision]:
        head = self.head()
        if not head:
            return []
        kwargs = {"include": [head.encode()], "max_entries": limit}
        if path:
            kwargs.update(paths=[check_path(path).encode()], follow=True)
        out = []
        for entry in self.repo.get_walker(**kwargs):
            c = entry.commit
            out.append(Revision(
                rev=c.id.decode(),
                message=c.message.decode("utf-8", "replace").strip(),
                author=c.author.decode("utf-8", "replace"),
                time=c.author_time,
            ))
        return out

    def read_at(self, rev: str, path: str) -> str | None:
        try:
            commit = self.repo[rev.encode()]
            _, sha = tree_lookup_path(self.repo.__getitem__, commit.tree, check_path(path).encode())
            return self.repo[sha].data.decode("utf-8")
        except (KeyError, ValueError, AttributeError, UnicodeDecodeError):
            return None

    def changed_paths(self, rev: str) -> list[str]:
        """The files a commit touched (against its first parent)."""
        from dulwich.diff_tree import tree_changes

        commit = self.repo[rev.encode()]
        parent_tree = self.repo[commit.parents[0]].tree if commit.parents else None
        out = []
        for change in tree_changes(self.repo.object_store, parent_tree, commit.tree):
            for side in (change.old, change.new):
                if side is not None and side.path:
                    p = side.path.decode("utf-8", "replace")
                    if p not in out:
                        out.append(p)
        return out

    # ── writing ──

    def apply(self, changes: dict[str, str | None], message: str, author: str) -> str:
        """Write (text) or delete (None) several files as one commit. Returns the commit id."""
        with self.lock:
            paths = []
            for path, text in changes.items():
                path = check_path(path)
                if text is None:
                    file = self.root / path
                    if file.exists():
                        file.unlink()
                        self._prune_dirs(file.parent)
                        paths.append(path)
                else:
                    self._write_file(path, text)
                    paths.append(path)
            if not paths:
                return self.head() or ""
            return self._commit(paths, message, author)

    def _validate_tree(self, tree_sha: bytes, prefix: str = "") -> None:
        """Rejects symlinks, submodules, special modes, and hidden/dot paths inside a git tree
        before checking it out into the working directory (prevents cross-tenant reads & escrow
        bypass via imported git bundles)."""
        import stat
        from dulwich.objects import Tree

        tree = self.repo[tree_sha]
        if not isinstance(tree, Tree):
            raise VaultError("Invalid git tree in bundle.")
        for entry in tree.items():
            name = entry.path.decode("utf-8", "replace")
            # Dotfiles (`.gitignore`, `.obsidian/`) may come along: the vault never serves hidden
            # paths (check_path). A `.git` entry never may: it would plant git internals in the checkout.
            if not name or name in (".", "..") or name.casefold() == ".git" or "/" in name or "\\" in name:
                raise VaultError(f"Bundle contains disallowed path: {prefix}{name}")
            if stat.S_ISLNK(entry.mode):
                raise VaultError(f"Bundle contains a symlink (refused): {prefix}{name}")
            if stat.S_ISDIR(entry.mode):
                self._validate_tree(entry.sha, f"{prefix}{name}/")
            elif entry.mode not in (0o100644, 0o100755):
                raise VaultError(f"Bundle contains unsupported file mode {oct(entry.mode)}: {prefix}{name}")

    def import_bundle(self, data: bytes) -> int:
        """Make a git bundle's history the start of this vault (only while it's still new).

        Used once, to bring agents' 494 commits in. The seed files are put back on top if the
        bundle doesn't have them. Returns how many commits the vault has after it.
        """
        with self.lock:
            if len(self.history(limit=3)) > 1:
                raise VaultError("This brain already has notes; a history can only be imported into a new one.")
            with read_bundle(io.BytesIO(data)) as bundle:
                if bundle.prerequisites:
                    raise VaultError("The bundle depends on commits it doesn't carry; make it with --all.")
                refs = {k: v for k, v in bundle.references.items() if k.startswith(b"refs/heads/")}
                if not refs:
                    raise VaultError("The bundle has no branch.")
                tip = refs.get(BRANCH) or refs.get(b"refs/heads/master") or next(iter(refs.values()))
                bundle.store_objects(self.repo.object_store)
            tip_commit = self.repo[tip]
            self._validate_tree(tip_commit.tree)
            self.repo.refs[BRANCH] = tip
            porcelain.reset(self.repo, "hard", tip)
            # A bundle made in the first layout (agents, `_system/`, `_index.md`) is moved to the current one first.
            from . import layout

            layout.migrate(self)
            missing = {p: t for p, t in defaults.seed_files().items() if not (self.root / p).exists()}
            if missing:
                for path, text in missing.items():
                    self._write_file(path, text)
                self._commit(list(missing), "chore: the brain's rules for ais", SYSTEM_AUTHOR)
            return sum(1 for _ in self.repo.get_walker(include=[self.repo.refs[BRANCH]]))

    # ── internals ──

    def _write_file(self, path: str, text: str) -> None:
        file = self.root / check_path(path)
        root = self.root.resolve()
        if file.is_symlink():
            raise VaultError(f"Refusing to write through symlink: {path}")
        file.parent.mkdir(parents=True, exist_ok=True)
        if not file.parent.resolve().is_relative_to(root):
            raise VaultError(f"Refusing to write outside vault: {path}")
        tmp = file.with_name(f".{file.name}.tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, file)

    def _prune_dirs(self, folder: Path) -> None:
        while folder != self.root and folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
            folder = folder.parent

    def _commit(self, paths: list[str], message: str, author: str) -> str:
        present = [str(self.root / p) for p in paths if (self.root / p).exists()]
        gone = [p for p in paths if not (self.root / p).exists()]
        if present:
            porcelain.add(self.repo, paths=present)
        if gone:
            index = self.repo.open_index()
            for p in gone:
                key = p.encode()
                if key in index:
                    del index[key]
            index.write()
        sha = porcelain.commit(
            self.repo,
            message=message.encode(),
            author=author.encode(),
            committer=SYSTEM_AUTHOR.encode(),
            commit_timestamp=time.time(),
            no_verify=True,
        )
        return sha.decode() if isinstance(sha, bytes) else str(sha)
