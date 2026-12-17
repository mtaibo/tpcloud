"""Sources: what the brain reaches live besides its notes.

- **Files** in the owner's Store (their home folder and `shared/`), through store-api on this
  machine, as the owner (a per-boot key only the supervisor's processes know). PDFs and text
  files are read as text, cached by path, size and date.
- **Repos**: mirrors of the owner's git repos, kept up to date here (public ones as they are,
  private ones with a read-only GitHub token the owner gives in the panel), read with dulwich:
  files at any path, search, history.

Grants reach them only through their own allow lists (`files`, `repos`), empty by default.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import mimetypes
import os
import re
import shutil
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import httpx
from dulwich import porcelain
from dulwich.object_store import tree_lookup_path
from dulwich.objects import Blob, Tree
from dulwich.repo import Repo

STORE_SERVICE_URL = os.getenv("STORE_SERVICE_URL", "")
INTERNAL_KEY = os.getenv("TPCLOUD_INTERNAL_KEY", "")
FETCH_EVERY = 15 * 60
MAX_FILE = 40 * 1024 * 1024
MAX_UPLOAD = 50 * 1024 * 1024
MAX_MCP_UPLOAD = 10 * 1024 * 1024
MAX_DOWNLOAD = 50 * 1024 * 1024
TEXT_EXT = {".txt", ".md", ".c", ".h", ".py", ".java", ".s", ".ml", ".hs", ".js", ".ts", ".rs", ".go", ".sh", ".nix",
            ".json", ".yaml", ".yml", ".toml", ".csv", ".html", ".css", ".xml", ".tex", ".sql", ".kt", ".swift", ".cpp",
            ".hpp", ".lua", ".vue", ".ini", ".cfg", ".conf", ".log", ".org", ".rst"}

SCHEMA = """
create table if not exists repo_sources (
    owner text not null,
    name text not null,
    url text not null,
    added real not null,
    last_fetch real,
    last_error text,
    head text,
    branch text,
    primary key (owner, name)
);
create table if not exists source_settings (
    owner text not null,
    key text not null,
    value text not null,
    primary key (owner, key)
);
"""


IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".heif", ".tif", ".tiff", ".bmp"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm"}


class SourceError(Exception):
    pass


class SourceConflict(SourceError):
    pass


class SourceTooBig(SourceError):
    def __init__(self, message: str, *, size: int | None = None, limit: int | None = None):
        super().__init__(message)
        self.size = size
        self.limit = limit


def fmt_limit(n: int) -> str:
    if n >= 1024 * 1024 and n % (1024 * 1024) == 0:
        return f"{n // (1024 * 1024)} MB"
    if n >= 1024 and n % 1024 == 0:
        return f"{n // 1024} KB"
    return f"{n} B"


def clean_store_file_path(path: str) -> tuple[str, str, str]:
    """Validate and split a Store file path into `(clean_path, folder, filename)`.

    Rejects empty paths, traversal (`..`, `.`), backslashes, control characters, empty segments
    and dot-prefixed names (which Store hides from listings).
    """
    raw = (path or "").strip()
    if raw.startswith("store:"):
        raw = raw[len("store:"):].strip()
    clean = raw.strip("/")
    if not clean:
        raise SourceError("Give a file path in Store, e.g. 'UDC/Q3/SO/Teoria/Tema1.pdf'.")
    if "\\" in clean or any(ord(c) < 32 for c in clean):
        raise SourceError("Invalid Store file path.")
    parts = clean.split("/")
    if any(not p or p in (".", "..") or p.startswith(".") for p in parts):
        raise SourceError("Invalid Store file path (no empty segments, '..' or hidden '.' names).")
    if clean.casefold() in ("shared", "photos") or parts[0].casefold() == "photos":
        raise SourceError("Cannot access that Store path directly.")
    folder, _, name = clean.rpartition("/")
    if not name or len(clean) > 500:
        raise SourceError("Invalid Store file path.")
    return clean, folder, name


def allowed(path: str, patterns: list[str]) -> bool:
    """The same pattern rules as branches (`UDC/**`, `udc-*`, `*`)."""
    from .access import matches

    return bool(patterns) and matches(path.strip("/"), [p if p != "*" else "**" for p in patterns])


# ── files (Store) ──

def _text_of(name: str, data: bytes) -> str | None:
    ext = Path(name).suffix.lower()
    if ext == ".pdf":
        try:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(data))
            pages = []
            for i, page in enumerate(reader.pages):
                pages.append(f"--- page {i + 1} ---\n{(page.extract_text() or '').strip()}")
            return "\n\n".join(pages)
        except Exception as e:  # a broken or encrypted PDF: say so instead of failing
            return f"(couldn't read this PDF: {e})"
    if ext in TEXT_EXT or Path(name).name in ("Makefile", "README", "Dockerfile"):
        if b"\0" in data[:4096]:
            return None
        return data.decode("utf-8", "replace")
    return None


class Files:
    def __init__(self, cache_dir: Path):
        self.cache = cache_dir
        self.cache.mkdir(parents=True, exist_ok=True)
        self.client = httpx.AsyncClient(timeout=60)

    @property
    def available(self) -> bool:
        return bool(STORE_SERVICE_URL and INTERNAL_KEY)

    def _headers(self, owner: str) -> dict:
        return {"X-TPCloud-Internal-Key": INTERNAL_KEY, "X-TPCloud-Internal-User": owner}

    @staticmethod
    def store_path(owner: str, path: str) -> str:
        """A path as the owner sees it («UDC/SO/p3.pdf», «shared/x») → Store's («users/<email>/…»)."""
        path = path.strip().strip("/")
        if ".." in path.split("/"):
            raise SourceError("Invalid path.")
        if path == "shared" or path.startswith("shared/"):
            return path
        return f"users/{owner}" + (f"/{path}" if path else "")

    @staticmethod
    def own_path(owner: str, store_path: str) -> str:
        prefix = f"users/{owner}"
        if store_path == prefix:
            return ""
        if store_path.startswith(prefix + "/"):
            return store_path[len(prefix) + 1:]
        return store_path

    async def _get(self, owner: str, route: str, **params):
        if not self.available:
            raise SourceError("Files aren't available: Store isn't on in this network.")
        r = await self.client.get(f"{STORE_SERVICE_URL}{route}", params=params, headers=self._headers(owner))
        if r.status_code == 404:
            raise SourceError("Not found.")
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail")
            except ValueError:
                detail = r.text[:200]
            raise SourceError(f"Store answered {r.status_code}: {detail}")
        return r

    async def list(self, owner: str, path: str = "") -> list[dict]:
        r = await self._get(owner, "/api/files/list", path=self.store_path(owner, path))
        out = []
        for e in r.json().get("entries", []):
            out.append({"name": e.get("name"), "type": e.get("type"), "size": e.get("size"),
                        "modified": e.get("modified") or e.get("mtime"),
                        "path": (path.strip("/") + "/" if path.strip("/") else "") + str(e.get("name"))})
        return out

    async def search(self, owner: str, query: str, path: str = "", limit: int = 30) -> list[dict]:
        r = await self._get(owner, "/api/files/search", q=query, path=self.store_path(owner, path), limit=limit)
        out = []
        for e in r.json().get("results", []):
            folder = self.own_path(owner, e.get("dir") or "")
            out.append({"name": e["name"], "type": e["type"], "size": e.get("size"), "modified": e.get("modified"),
                        "path": (folder + "/" if folder else "") + e["name"]})
        return out

    async def walk(self, owner: str, folder: str, depth: int = 4, limit: int = 500) -> list[dict]:
        """Every file under a folder (a few levels down, bounded), for a branch's file list."""
        out: list[dict] = []
        todo = [(folder.strip("/"), 0)]
        while todo and len(out) < limit:
            path, level = todo.pop(0)
            try:
                entries = await self.list(owner, path)
            except SourceError:
                continue
            for e in entries:
                if e["type"] == "directory":
                    if level + 1 < depth:
                        todo.append((e["path"], level + 1))
                else:
                    out.append(e)
        return out[:limit]

    async def read(self, owner: str, path: str) -> tuple[str | None, dict]:
        """A file's text (cached) and its facts. None when it isn't text or a PDF."""
        path = path.strip("/")
        folder, _, name = path.rpartition("/")
        facts = next((e for e in await self.list(owner, folder) if e["name"] == name), None)
        if facts is None:
            raise SourceError(f"No file {path!r}.")
        if facts["type"] != "file":
            raise SourceError(f"{path!r} is a folder: use files_list.")
        key = hashlib.sha256(f"{owner}|{path}|{facts['size']}|{facts['modified']}".encode()).hexdigest()
        cached = self.cache / f"{key}.txt"
        if cached.exists():
            return cached.read_text(encoding="utf-8"), facts
        if (facts.get("size") or 0) > MAX_FILE:
            raise SourceError(f"The file is too big to read here (over {MAX_FILE >> 20} MB). To get it onto a disk: `download_file`, or `tpcloud brain download` on a computer with the TPCloud CLI.")
        r = await self._get(owner, "/api/files/download", path=self.store_path(owner, path))
        text = await asyncio.to_thread(_text_of, name, r.content)
        if text is not None:
            cached.write_text(text, encoding="utf-8")
        return text, facts

    async def download(self, owner: str, path: str, *, max_bytes: int = MAX_DOWNLOAD) -> tuple[bytes, dict]:
        """Download a Store file's exact raw bytes, enforcing `max_bytes` before and during streaming."""
        if not self.available:
            raise SourceError("Files aren't available: Store isn't on in this network.")
        clean, folder, name = clean_store_file_path(path)
        existing = await self._entry(owner, clean)
        if existing is None:
            raise SourceError(f"Not found: `store:{clean}`.")
        if existing.get("type") == "directory":
            raise SourceError(f"`store:{clean}` is a folder, not a file.")
        reported = existing.get("size")
        if reported is not None and reported > max_bytes:
            raise SourceTooBig(f"File is too big (max {fmt_limit(max_bytes)}).", size=reported, limit=max_bytes)

        buf = bytearray()
        async with self.client.stream(
            "GET",
            f"{STORE_SERVICE_URL}/api/files/download",
            params={"path": self.store_path(owner, clean)},
            headers=self._headers(owner),
            timeout=120,
        ) as r:
            if r.status_code == 404:
                raise SourceError(f"Not found: `store:{clean}`.")
            if r.status_code >= 400:
                await r.aread()
                try:
                    detail = r.json().get("detail")
                except ValueError:
                    detail = r.text[:200]
                raise SourceError(f"Store answered {r.status_code}: {detail}")
            raw_cl = r.headers.get("content-length")
            if raw_cl and raw_cl.isdigit() and int(raw_cl) > max_bytes:
                raise SourceTooBig(f"File is too big (max {fmt_limit(max_bytes)}).", size=int(raw_cl), limit=max_bytes)
            async for chunk in r.aiter_bytes(1024 * 1024):
                if len(buf) + len(chunk) > max_bytes:
                    raise SourceTooBig(f"File is too big (max {fmt_limit(max_bytes)}).", limit=max_bytes)
                buf.extend(chunk)

        data = bytes(buf)
        info = {
            "path": clean,
            "folder": folder,
            "name": name,
            "size": len(data),
            "modified": existing.get("modified"),
            "mime_type": mimetypes.guess_type(name)[0] or "application/octet-stream",
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        return data, info

    async def upload(self, owner: str, path: str, data: bytes, *, mtime: float | None = None,
                     overwrite: bool = False) -> dict:
        """Upload one file into the owner's Store (auto-creating missing subfolders).

        Refuses to overwrite an existing file unless `overwrite=True`, and never overwrites a folder.
        """
        if not self.available:
            raise SourceError("Files aren't available: Store isn't on in this network.")
        clean, folder, name = clean_store_file_path(path)
        if len(data) > MAX_UPLOAD:
            raise SourceError(f"File is too big (max {MAX_UPLOAD // (1024 * 1024)} MB).")
        try:
            entries = await self.list(owner, folder)
        except SourceError as e:
            if str(e) == "Not found.":
                entries = []
            else:
                raise
        existing = next((e for e in entries if e["name"] == name), None)
        if existing is not None:
            if existing.get("type") == "directory":
                raise SourceError(f"`store:{clean}` is a folder, not a file.")
            if not overwrite:
                raise SourceConflict(f"`store:{clean}` already exists. Pass overwrite=true to replace it.")
        params: dict = {"path": self.store_path(owner, folder)}
        if mtime is not None:
            params["mtime"] = float(mtime)
        r = await self.client.post(
            f"{STORE_SERVICE_URL}/api/files/upload",
            params=params,
            files={"files": (name, data, "application/octet-stream")},
            headers=self._headers(owner),
            timeout=120,
        )
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail")
            except ValueError:
                detail = r.text[:200]
            raise SourceError(f"Store answered {r.status_code}: {detail}")
        return {"path": clean, "folder": folder, "name": name, "size": len(data), "overwritten": existing is not None}

    async def _post_json(self, owner: str, route: str, payload: dict) -> dict:
        if not self.available:
            raise SourceError("Files aren't available: Store isn't on in this network.")
        r = await self.client.post(f"{STORE_SERVICE_URL}{route}", json=payload, headers=self._headers(owner), timeout=120)
        if r.status_code == 404:
            raise SourceError("Not found.")
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail")
            except ValueError:
                detail = r.text[:200]
            raise SourceError(f"Store answered {r.status_code}: {detail}")
        return r.json()

    async def _entry(self, owner: str, clean: str) -> dict | None:
        folder, _, name = clean.rpartition("/")
        try:
            entries = await self.list(owner, folder)
        except SourceError as e:
            if str(e) == "Not found.":
                return None
            raise
        return next((e for e in entries if e["name"] == name), None)

    async def mkdir(self, owner: str, folder: str) -> None:
        """Ensure a Store folder exists (parents created; already existing is fine)."""
        folder = folder.strip("/")
        if not folder:
            return
        try:
            await self._post_json(owner, "/api/files/mkdir", {"path": self.store_path(owner, folder)})
        except SourceError as e:
            if "Already exists" not in str(e):
                raise

    async def move(self, owner: str, src: str, dst: str) -> dict:
        """Move or rename a Store file or folder from `src` to `dst`. Never overwrites an existing target."""
        if not self.available:
            raise SourceError("Files aren't available: Store isn't on in this network.")
        src_clean, src_folder, src_name = clean_store_file_path(src)
        dst_clean, dst_folder, dst_name = clean_store_file_path(dst)
        if src_clean == dst_clean:
            raise SourceError("Source and destination are the same.")
        if dst_clean.startswith(src_clean + "/"):
            raise SourceError("Cannot move a folder into itself.")
        existing_src = await self._entry(owner, src_clean)
        if existing_src is None:
            raise SourceError(f"Not found: `store:{src_clean}`.")
        if await self._entry(owner, dst_clean) is not None:
            raise SourceConflict(f"`store:{dst_clean}` already exists.")

        if src_folder == dst_folder:
            await self._post_json(owner, "/api/files/rename",
                                  {"path": self.store_path(owner, src_clean), "new_name": dst_name})
        else:
            if dst_folder:
                await self.mkdir(owner, dst_folder)
            if src_name == dst_name:
                await self._post_json(owner, "/api/files/move",
                                      {"path": self.store_path(owner, src_clean), "dest_dir": self.store_path(owner, dst_folder)})
            else:
                # Moving to another folder AND renaming: avoid colliding with an unrelated item of the same name.
                mid_dst = f"{dst_folder}/{src_name}" if dst_folder else src_name
                if await self._entry(owner, mid_dst) is None:
                    await self._post_json(owner, "/api/files/move",
                                          {"path": self.store_path(owner, src_clean), "dest_dir": self.store_path(owner, dst_folder)})
                    await self._post_json(owner, "/api/files/rename",
                                          {"path": self.store_path(owner, mid_dst), "new_name": dst_name})
                else:
                    mid_src = f"{src_folder}/{dst_name}" if src_folder else dst_name
                    if await self._entry(owner, mid_src) is not None:
                        raise SourceConflict(f"Name collision moving `store:{src_clean}` to `store:{dst_clean}`: rename first.")
                    await self._post_json(owner, "/api/files/rename",
                                          {"path": self.store_path(owner, src_clean), "new_name": dst_name})
                    await self._post_json(owner, "/api/files/move",
                                          {"path": self.store_path(owner, mid_src), "dest_dir": self.store_path(owner, dst_folder)})
        return {"from": src_clean, "to": dst_clean, "type": existing_src.get("type") or "file"}

    async def delete(self, owner: str, path: str) -> dict:
        """Permanently delete a Store file or folder (recursive for folders)."""
        if not self.available:
            raise SourceError("Files aren't available: Store isn't on in this network.")
        clean, _, _ = clean_store_file_path(path)
        existing = await self._entry(owner, clean)
        if existing is None:
            raise SourceError(f"Not found: `store:{clean}`.")
        r = await self.client.delete(
            f"{STORE_SERVICE_URL}/api/files",
            params={"path": self.store_path(owner, clean)},
            headers=self._headers(owner),
            timeout=120,
        )
        if r.status_code == 404:
            raise SourceError(f"Not found: `store:{clean}`.")
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail")
            except ValueError:
                detail = r.text[:200]
            raise SourceError(f"Store answered {r.status_code}: {detail}")
        return {"path": clean, "type": existing.get("type") or "file"}


    # ── photos: the library's last hours and albums, for an AI given an album (see Grant.albums) ──

    async def recent_photos(self, owner: str, hours: float = 24, limit: int = 200) -> list[dict]:
        """The photos taken in the last `hours`, newest first, as the library shows them (photos kept in
        an album that hides them from the library aren't there: already sorted)."""
        from datetime import datetime, timedelta, timezone

        since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
        r = await self._get(owner, "/api/photos", from_date=since, limit=limit)
        out = []
        for p in r.json().get("items", []):
            if not str(p.get("mime_type") or "").startswith("image/"):
                continue
            out.append({"id": p["id"], "path": p["path"], "location": p.get("location") or "external",
                        "taken_at": p.get("taken_at"), "name": p.get("original_filename") or p["path"].rsplit("/", 1)[-1],
                        "screenshot": bool(p.get("is_screenshot"))})
        return out

    async def photo_thumb(self, owner: str, photo: dict, size: int = 400) -> bytes:
        r = await self._get(owner, "/api/files/thumbnail", path=photo["path"], location=photo["location"], size=size)
        return r.content

    async def albums(self, owner: str) -> list[dict]:
        return (await self._get(owner, "/api/albums")).json()

    async def add_to_album(self, owner: str, album_id: int, ids: list[int]) -> dict:
        if not self.available:
            raise SourceError("Photos aren't available: Store isn't on in this network.")
        r = await self.client.post(f"{STORE_SERVICE_URL}/api/albums/{album_id}/photos", json={"ids": ids},
                                   headers=self._headers(owner))
        if r.status_code >= 400:
            raise SourceError(f"Store answered {r.status_code}: {r.text[:200]}")
        return r.json()

    async def image(self, owner: str, path: str) -> bytes:
        """A photo as a JPEG an AI can look at: Store's 2048 px preview (HEIC included), never the original."""
        path = path.strip("/")
        if Path(path).suffix.lower() not in IMAGE_EXT:
            raise SourceError(f"{path!r} isn't a photo.")
        r = await self._get(owner, "/api/files/preview", path=self.store_path(owner, path))
        return r.content

    async def frames(self, owner: str, path: str, start: float = 0, end: float | None = None,
                     count: int = 8, size: int = 768) -> dict:
        """Frames of a video, which Store cuts with ffmpeg where the video is: only JPEGs travel,
        never the video. Each `{"time", "jpeg"}` (bytes), plus duration, fps, width, height."""
        path = path.strip("/")
        if Path(path).suffix.lower() not in VIDEO_EXT:
            raise SourceError(f"{path!r} isn't a video.")
        params = {"path": self.store_path(owner, path), "start": max(start, 0), "count": count, "size": size}
        if end is not None:
            params["end"] = max(end, 0)
        if not self.available:
            raise SourceError("Files aren't available: Store isn't on in this network.")
        # A 4K clip takes a while to seek through on the Pi: more time than the other calls.
        r = await self.client.get(f"{STORE_SERVICE_URL}/api/files/frames", params=params,
                                  headers=self._headers(owner), timeout=300)
        if r.status_code == 404:
            raise SourceError("Not found.")
        if r.status_code >= 400:
            raise SourceError(f"Store answered {r.status_code}: couldn't read the video's frames.")
        data = r.json()
        data["frames"] = [{"time": f["time"], "jpeg": base64.b64decode(f["jpeg"])} for f in data.get("frames", [])]
        return data


# ── repos ──

@dataclass
class RepoInfo:
    name: str
    url: str
    head: str | None
    branch: str | None
    last_fetch: float | None
    last_error: str | None


def _safe(name: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", name):
        raise SourceError("A repo is named owner/name, like mtaibo/udc-so.")
    return name.replace("/", "__")


class Repos:
    def __init__(self, root: Path, db: sqlite3.Connection, lock: threading.RLock):
        self.root = root
        self.db = db
        self.lock = lock
        root.mkdir(parents=True, exist_ok=True)
        with lock:
            db.executescript(SCHEMA)
            db.commit()
        self._fetch_locks: dict[tuple[str, str], threading.Lock] = {}

    # settings (the GitHub token never leaves this database)
    def set_token(self, owner: str, token: str | None) -> None:
        with self.lock:
            if token:
                self.db.execute("insert or replace into source_settings values (?, 'github_token', ?)", (owner, token.strip()))
            else:
                self.db.execute("delete from source_settings where owner = ? and key = 'github_token'", (owner,))
            self.db.commit()

    def token(self, owner: str) -> str | None:
        with self.lock:
            r = self.db.execute("select value from source_settings where owner = ? and key = 'github_token'", (owner,)).fetchone()
        return r[0] if r else None

    def list(self, owner: str) -> list[RepoInfo]:
        with self.lock:
            rows = self.db.execute("select * from repo_sources where owner = ? order by name", (owner,)).fetchall()
        return [RepoInfo(r["name"], r["url"], r["head"], r["branch"], r["last_fetch"], r["last_error"]) for r in rows]

    def _local_allowed(self, url: str) -> bool:
        """A repo on this machine, but never inside Brain's own data (every account's vault and
        mirrors live there, under the same system user: one account would read another's brain) nor
        TPCloud's state (databases, keys). Also rejects `.git` pointer files (`gitdir:`) and
        `objects/info/alternates` that could redirect git reads into forbidden directories."""
        target = Path(url).resolve()
        forbidden = [self.root.parent.resolve()]
        if os.getenv("TPCLOUD_STATE_DIR"):
            forbidden.append(Path(os.environ["TPCLOUD_STATE_DIR"]).resolve())
        if any(target == f or target.is_relative_to(f) for f in forbidden):
            return False
        dot_git = target / ".git"
        if dot_git.is_file() or dot_git.is_symlink():
            return False
        git_dir = dot_git if dot_git.is_dir() else target
        alternates = git_dir / "objects" / "info" / "alternates"
        if alternates.exists() or alternates.is_symlink():
            return False
        return True

    def add(self, owner: str, name: str, url: str | None = None) -> None:
        _safe(name)
        url = url or f"https://github.com/{name}.git"
        if not url.startswith(("https://", "/")):
            raise SourceError("Only https (or local) repos.")
        if url.startswith("/") and not self._local_allowed(url):
            raise SourceError("That folder holds TPCloud's own data: not a repo to read.")
        with self.lock:
            self.db.execute("insert or ignore into repo_sources (owner, name, url, added) values (?,?,?,?)",
                            (owner, name, url, time.time()))
            self.db.commit()

    def remove(self, owner: str, name: str) -> None:
        with self.lock:
            self.db.execute("delete from repo_sources where owner = ? and name = ?", (owner, name))
            self.db.commit()
        shutil.rmtree(self._path(owner, name), ignore_errors=True)

    def _path(self, owner: str, name: str) -> Path:
        return self.root / hashlib.sha256(owner.encode()).hexdigest()[:16] / f"{_safe(name)}.git"

    def fetch(self, owner: str, name: str) -> None:
        """Clone or update one mirror (blocking; run it in a thread)."""
        # One fetch per repo at a time; a second one waits for the first and then runs (cheap).
        with self.lock:
            fetch_lock = self._fetch_locks.setdefault((owner, name), threading.Lock())
        with fetch_lock:
            with self.lock:
                r = self.db.execute("select url from repo_sources where owner = ? and name = ?", (owner, name)).fetchone()
            if not r:
                return
            url = r["url"]
            if url.startswith("/") and not self._local_allowed(url):
                raise SourceError("That folder holds TPCloud's own data: not a repo to read.")
            # The GitHub token only ever goes to GitHub.
            token = self.token(owner) if url.startswith("https://github.com/") else None
            auth = {"username": "x-access-token", "password": token} if token else {}
            path = self._path(owner, name)
            err = None
            try:
                sink = io.BytesIO()
                if not (path / "HEAD").exists():
                    path.parent.mkdir(parents=True, exist_ok=True)
                    porcelain.clone(url, str(path), bare=True, errstream=sink, **auth)
                else:
                    with Repo(str(path)) as repo:
                        # Fetching from a URL (not a named remote) brings the objects but moves no
                        # refs: the mirror's branches and tags are set from what the remote has.
                        result = porcelain.fetch(repo, url, errstream=sink, quiet=True, force=True,
                                                 outstream=io.StringIO(), **auth)
                        self._update_heads(repo, getattr(result, "refs", None) or {})
            except Exception as e:  # network, auth, a deleted repo: recorded, shown in the panel
                err = str(e)[:300].replace(token or "\0", "***")
            head, branch = self._head(owner, name)
            with self.lock:
                self.db.execute("update repo_sources set last_fetch = ?, last_error = ?, head = ?, branch = ? where owner = ? and name = ?",
                                (time.time(), err, head, branch, owner, name))
                self.db.commit()

    @staticmethod
    def _update_heads(repo: Repo, remote: dict) -> None:
        for ref, sha in remote.items():
            if sha and ref.startswith((b"refs/heads/", b"refs/tags/")) and not ref.endswith(b"^{}"):
                try:
                    repo.refs[ref] = sha
                except Exception:  # a ref the object store doesn't have (shouldn't happen): skip it
                    continue

    def _open(self, owner: str, name: str) -> Repo:
        path = self._path(owner, name)
        if not (path / "HEAD").exists():
            raise SourceError(f"{name} isn't mirrored yet (or failed: see the panel).")
        return Repo(str(path))

    def _head(self, owner: str, name: str) -> tuple[str | None, str | None]:
        try:
            with self._open(owner, name) as repo:
                for branch in (b"main", b"master"):
                    ref = b"refs/heads/" + branch
                    if ref in repo.refs:
                        return repo.refs[ref].decode(), branch.decode()
                try:
                    return repo.head().decode(), None
                except KeyError:
                    return None, None
        except SourceError:
            return None, None

    def _commit(self, repo: Repo, ref: str | None):
        if ref:
            for candidate in (ref.encode(), b"refs/heads/" + ref.encode(), b"refs/tags/" + ref.encode()):
                try:
                    obj = repo[repo.refs[candidate]] if candidate in repo.refs else repo[candidate]
                    return obj
                except (KeyError, ValueError):
                    continue
            raise SourceError(f"No ref {ref!r}.")
        for branch in (b"refs/heads/main", b"refs/heads/master"):
            if branch in repo.refs:
                return repo[repo.refs[branch]]
        return repo[repo.head()]

    def browse(self, owner: str, name: str, path: str = "", ref: str | None = None) -> dict:
        """A folder's entries, or a file's text."""
        path = path.strip("/")
        with self._open(owner, name) as repo:
            commit = self._commit(repo, ref)
            if path:
                try:
                    mode, sha = tree_lookup_path(repo.__getitem__, commit.tree, path.encode())
                except KeyError:
                    raise SourceError(f"No {path!r} in {name}.")
                obj = repo[sha]
            else:
                obj = repo[commit.tree]
            if isinstance(obj, Tree):
                entries = []
                for item in obj.items():
                    child = repo[item.sha]
                    entries.append({"name": item.path.decode("utf-8", "replace"), "type": "dir" if isinstance(child, Tree) else "file",
                                    "size": len(child.data) if isinstance(child, Blob) else None})
                entries.sort(key=lambda e: (e["type"] != "dir", e["name"].lower()))
                return {"kind": "dir", "path": path, "entries": entries, "commit": commit.id.decode()[:10]}
            data = obj.data
            text = _text_of(path, data)
            if text is None and b"\0" not in data[:4096]:
                text = data.decode("utf-8", "replace")
            return {"kind": "file", "path": path, "size": len(data), "text": text, "commit": commit.id.decode()[:10]}

    def log(self, owner: str, name: str, path: str | None = None, limit: int = 30) -> list[dict]:
        with self._open(owner, name) as repo:
            commit = self._commit(repo, None)
            kwargs = {"include": [commit.id], "max_entries": max(1, min(limit, 500))}
            if path:
                kwargs["paths"] = [path.strip("/").encode()]
            out = []
            for entry in repo.get_walker(**kwargs):
                c = entry.commit
                out.append({"commit": c.id.decode()[:10], "date": time.strftime("%Y-%m-%d", time.gmtime(c.author_time)),
                            "ts": c.author_time,
                            "author": c.author.decode("utf-8", "replace").split(" <")[0],
                            "message": c.message.decode("utf-8", "replace").strip().split("\n")[0]})
            return out

    def daily(self, owner: str, name: str, since: float) -> dict:
        """Commits per day (UTC dates) since `since` (a timestamp), and the last one: the activity screen's
        year of work. Walks the default branch's whole history back to `since`, unlike `log`."""
        days: dict[str, int] = {}
        last = None
        total = 0
        with self._open(owner, name) as repo:
            commit = self._commit(repo, None)
            for entry in repo.get_walker(include=[commit.id]):
                c = entry.commit
                total += 1
                if last is None:
                    last = {"date": time.strftime("%Y-%m-%d", time.gmtime(c.author_time)), "ts": c.author_time,
                            "message": c.message.decode("utf-8", "replace").strip().split("\n")[0]}
                if c.author_time >= since:
                    d = time.strftime("%Y-%m-%d", time.gmtime(c.author_time))
                    days[d] = days.get(d, 0) + 1
        return {"days": days, "last": last, "total": total}

    def search(self, owner: str, name: str, query: str, path: str = "", limit: int = 40) -> list[dict]:
        """Lines matching `query` (case-insensitive) in the text files at HEAD."""
        needle = query.lower()
        if not needle:
            raise SourceError("Say what to look for.")
        results = []
        with self._open(owner, name) as repo:
            commit = self._commit(repo, None)
            stack = [(repo[commit.tree], "")]
            while stack and len(results) < limit:
                tree, prefix = stack.pop()
                for item in tree.items():
                    p = f"{prefix}{item.path.decode('utf-8', 'replace')}"
                    obj = repo[item.sha]
                    if isinstance(obj, Tree):
                        stack.append((obj, p + "/"))
                        continue
                    if path and not p.startswith(path.strip("/")):
                        continue
                    data = obj.data
                    if len(data) > 400_000 or b"\0" in data[:4096]:
                        continue
                    for n, line in enumerate(data.decode("utf-8", "replace").splitlines(), 1):
                        if needle in line.lower():
                            results.append({"path": p, "line": n, "text": line.strip()[:200]})
                            if len(results) >= limit:
                                break
        return results

    async def keep_fresh(self) -> None:
        """Every few minutes, update every mirror (one at a time, in a thread)."""
        await asyncio.sleep(20)
        while True:
            with self.lock:
                rows = self.db.execute("select owner, name, last_fetch from repo_sources").fetchall()
            for r in rows:
                if not r["last_fetch"] or time.time() - r["last_fetch"] > FETCH_EVERY:
                    await asyncio.to_thread(self.fetch, r["owner"], r["name"])
            await asyncio.sleep(60)

    async def discover(self, owner: str) -> list[str]:
        """The repos the GitHub token can read (to add them all at once)."""
        token = self.token(owner)
        if not token:
            raise SourceError("Add a GitHub token first.")
        names, page = [], 1
        async with httpx.AsyncClient(timeout=30, headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                                                          "User-Agent": "tpcloud-brain"}) as http:
            while page < 10:
                r = await http.get("https://api.github.com/user/repos", params={"per_page": 100, "page": page, "affiliation": "owner"})
                if r.status_code != 200:
                    raise SourceError(f"GitHub answered {r.status_code}: {r.text[:200]}")
                batch = r.json()
                names += [x["full_name"] for x in batch]
                if len(batch) < 100:
                    break
                page += 1
        return names


__all__ = ["Files", "Repos", "SourceError", "SourceConflict", "SourceTooBig", "allowed",
           "MAX_UPLOAD", "MAX_MCP_UPLOAD", "MAX_DOWNLOAD", "fmt_limit", "clean_store_file_path"]
