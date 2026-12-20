import asyncio
import base64
import hashlib
import io
import json
import re
import os
import secrets
import shutil
import threading
import time
import unicodedata
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List

import aiofiles
from fastapi import APIRouter, Depends, HTTPException, Query, Request, UploadFile, File
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from sqlmodel import Session, select

from app import media
from app.auth import get_current_user
from app.database import engine, get_session, DATA_DIR
from app.models import FileViewToken, FolderIcon, PendingUpload, Photo
from app.utils import (
    allowed_root,
    file_headers,
    get_base as _base,
    resolve_path as _resolve,
    check_access as _check_access,
    protected_root,
    safe_content_disposition,
    unresolved_leaf,
    list_directory_entries as _list_entries,
    guess_media_type as _guess_media_type,
    inline_response,
)

_THUMB_DIR = DATA_DIR / "thumbs"
_thumb_sem = asyncio.Semaphore(4)

# Per-upload-id lock guarding the read-modify-write of PendingUpload.received_chunks, so two
# chunks of the same upload landing concurrently (parallel connections, or a client retry racing
# the original request) can't lose one or the other's update to the received-chunk set.
_upload_locks_guard = threading.Lock()
_upload_locks: dict[str, threading.Lock] = {}


def _lock_for_upload(upload_id: str) -> threading.Lock:
    with _upload_locks_guard:
        lock = _upload_locks.get(upload_id)
        if lock is None:
            lock = threading.Lock()
            _upload_locks[upload_id] = lock
        return lock


def _release_upload_lock(upload_id: str) -> None:
    with _upload_locks_guard:
        _upload_locks.pop(upload_id, None)


# Upload ids are a UUID (web, app) or a photo's SHA-256 (the app's backup), and they name the
# `.{id}.part` file beside the upload: anything else could point that file outside the folder.
_UPLOAD_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")


def _check_upload_id(upload_id: str) -> None:
    if not _UPLOAD_ID.fullmatch(upload_id):
        raise HTTPException(400, "Invalid upload id")


def _inside(path: Path, folder: Path) -> bool:
    """Whether `path` (resolved) is `folder` or under it; a string prefix would let a sibling
    such as `docs-old` pass for `docs`."""
    return path.resolve().is_relative_to(folder.resolve())


# Formats whose rotation is an EXIF tag the picture's pixels don't follow (HEIC's is applied when
# it's decoded). Cached by path and mtime: reading a header costs a file open per tile otherwise.
_EXIF_ROTATED = {".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".png"}
_orientations: dict[tuple[str, int], int] = {}


def _orientation(file_path: Path, mtime: int) -> int:
    if file_path.suffix.lower() not in _EXIF_ROTATED:
        return 1
    key = (str(file_path), mtime)
    cached = _orientations.get(key)
    if cached is None:
        from PIL import Image
        try:
            with Image.open(file_path) as img:
                cached = int(img.getexif().get(0x0112, 1) or 1)
        except Exception:
            cached = 1
        if len(_orientations) > 200_000:
            _orientations.clear()
        _orientations[key] = cached
    return cached


def _thumb_cache_path(file_path: Path, size: int) -> Path:
    mtime = int(file_path.stat().st_mtime)
    key = f"{media.cache_key_path(file_path)}|{mtime}|{size}"
    # Thumbnails of photos turned by their EXIF tag used to come out sideways (the preview was
    # right): those get a key of their own, so the wrong ones already cached are made again,
    # and every other thumbnail keeps its cache.
    orientation = _orientation(file_path, mtime)
    if orientation != 1:
        key += f"|o{orientation}"
    h = hashlib.sha256(key.encode()).hexdigest()[:24]
    return _THUMB_DIR / f"{h}.jpg"


def _build_thumbnail(file_path: Path, cache_path: Path, size: int) -> None:
    from PIL import Image, ImageOps
    with Image.open(file_path) as img:
        # A JPEG decodes straight at 1/2, 1/4 or 1/8 scale (still at least `size` each way),
        # several times faster than decoding a 12 MP photo whole just to shrink it.
        img.draft("RGB", (size, size))
        # Upright, as the preview and every viewer show it.
        img = ImageOps.exif_transpose(img).convert("RGB")
        w, h = img.size
        min_dim = min(w, h)
        left = (w - min_dim) // 2
        top = (h - min_dim) // 2
        img = img.crop((left, top, left + min_dim, top + min_dim))
        img = img.resize((size, size), Image.LANCZOS)
        tmp = cache_path.with_suffix(".tmp")
        img.save(str(tmp), format="JPEG", quality=75, optimize=True)
        tmp.replace(cache_path)


_thumbs_in_flight: dict[Path, asyncio.Task] = {}


async def _ensure_thumbnail(file_path: Path, cache_path: Path, size: int) -> None:
    if cache_path.exists():
        return
    # Two requests for the same thumbnail (a gallery tile, and the share page warming its folder
    # up) share one build: two at once wrote the same temp file and one of them failed.
    task = _thumbs_in_flight.get(cache_path)
    if task is None:
        task = asyncio.create_task(_build_thumbnail_once(file_path, cache_path, size))
        _thumbs_in_flight[cache_path] = task
        task.add_done_callback(lambda _: _thumbs_in_flight.pop(cache_path, None))
    await asyncio.shield(task)


async def _build_thumbnail_once(file_path: Path, cache_path: Path, size: int) -> None:
    async with _thumb_sem:
        if not cache_path.exists():
            await run_in_threadpool(_build_thumbnail, file_path, cache_path, size)

router = APIRouter(prefix="/api/files", tags=["files"])

# The tile size the store and the gallery ask for, warmed up ahead of the requests for it.
STORE_THUMB_SIZES = [320]


def _media_headers(v: str | None) -> dict:
    """URLs that carry the file's version (`v=`) never go stale, so they're cached for good."""
    return media.cache_headers(private=True) if v else {"Cache-Control": "private, max-age=604800"}




@router.get("/list")
async def list_directory(
    request: Request,
    path: str = Query(default=""),
    location: str = Query(default="external"),
    db: Session = Depends(get_session),
):
    user = await get_current_user(request)
    _check_access(location, path, user["email"])
    base = _base(location)
    dir_path = _resolve(base, path)

    def _check_and_list() -> list[dict]:
        if not dir_path.exists():
            clean = path.lstrip("/")
            parts = Path(clean).parts if clean else ()
            if (
                location == "external"
                and len(parts) == 2
                and parts[0] == "users"
                and parts[1] == user["email"]
            ):
                dir_path.mkdir(parents=True, exist_ok=True)
            else:
                raise HTTPException(404, "Directory not found")
        if not dir_path.is_dir():
            raise HTTPException(400, "Path is not a directory")
        return _list_entries(dir_path)

    entries = await run_in_threadpool(_check_and_list)

    dir_names = [e["name"] for e in entries if e["type"] == "directory"]
    if dir_names:
        prefix = (path.rstrip("/") + "/") if path else ""
        paths_to_check = [f"{prefix}{name}" for name in dir_names]
        icons = db.exec(
            select(FolderIcon).where(
                FolderIcon.owner_email == user["email"],
                FolderIcon.location == location,
                FolderIcon.path.in_(paths_to_check),
            )
        ).all()
        icon_map = {i.path: i.icon_name for i in icons}
        for e in entries:
            if e["type"] == "directory":
                full_path = f"{prefix}{e['name']}"
                if full_path in icon_map:
                    e["icon_name"] = icon_map[full_path]

    existing_names = {e["name"] for e in entries}
    pending_uploads = db.exec(
        select(PendingUpload).where(
            PendingUpload.owner_email == user["email"],
            PendingUpload.location == location,
            PendingUpload.path == path,
        )
    ).all()
    for p in pending_uploads:
        if p.filename not in existing_names:
            entries.append({
                "name": p.filename,
                "type": "upload-pending",
                "size": p.file_size,
                "modified": p.created_at.timestamp(),
                "upload_id": p.upload_id,
                "bytes_received": p.bytes_received,
            })

    # Thumbnails, posters and the viewer's light versions start being made now, like a share
    # page's, so photos and videos open at once instead of loading their originals.
    media_files = []
    for e in entries:
        if e["type"] != "file":
            continue
        file_path = dir_path / e["name"]
        if media.is_video(file_path):
            media_files.append(file_path)
            info = media.cached_video_info(file_path)
            if info:
                e["duration"] = info["duration"]
        elif media.is_image(file_path):
            media_files.append(file_path)
    media.warm_up(media_files, STORE_THUMB_SIZES)

    return {"path": path, "entries": entries}


def _fold(text: str) -> str:
    """Lowercase without accents, so «cancion» finds «Canción.mp3»."""
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)).casefold()


@router.get("/search")
async def search(
    request: Request,
    q: str = Query(min_length=1, max_length=200),
    path: str = Query(default=""),
    location: str = Query(default="external"),
    limit: int = Query(default=200, ge=1, le=500),
):
    """Files and folders whose name contains `q`, anywhere under `path`. Each result carries the
    folder it's in (`dir`, a path like the ones /list takes), so the browser can open or reveal it."""
    user = await get_current_user(request)
    _check_access(location, path, user["email"])
    base = _base(location)
    start = _resolve(base, path)
    needle = _fold(q.strip())
    base_root = base.resolve()

    def _walk() -> dict:
        if not start.is_dir():
            raise HTTPException(404, "Directory not found")
        results: list[dict] = []
        deadline = time.monotonic() + 4  # a huge tree answers with what it found so far
        truncated = False
        for root, dirs, files in os.walk(start, followlinks=False):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            rel = Path(root).relative_to(base_root).as_posix()
            for name, kind in [(d, "directory") for d in dirs] + [(f, "file") for f in sorted(files) if not f.startswith(".")]:
                if needle not in _fold(name):
                    continue
                try:
                    st = (Path(root) / name).stat()
                except OSError:
                    continue
                results.append({
                    "name": name,
                    "type": kind,
                    "dir": "" if rel == "." else rel,
                    "size": st.st_size if kind == "file" else None,
                    "modified": st.st_mtime,
                })
                if len(results) >= limit:
                    return {"results": results, "truncated": True}
            if time.monotonic() > deadline:
                truncated = True
                break
        return {"results": results, "truncated": truncated}

    return await run_in_threadpool(_walk)


@router.get("/tree")
async def tree(
    request: Request,
    path: str = Query(...),
    location: str = Query(default="external"),
):
    """Every file and folder under `path` at once, each with its size and modification time: what
    a folder synced to a computer compares against. Hidden names are left out, like /list does,
    and nothing is warmed up (no thumbnails), so it stays cheap however big the tree is."""
    user = await get_current_user(request)
    _check_access(location, path, user["email"])
    base = _base(location)
    root = _resolve(base, path)

    def _walk() -> dict:
        if not root.exists():
            parts = Path(path.lstrip("/")).parts
            if len(parts) == 2 and parts[0] == "users" and parts[1] == user["email"]:
                root.mkdir(parents=True, exist_ok=True)
            else:
                raise HTTPException(404, "Directory not found")
        if not root.is_dir():
            raise HTTPException(400, "Path is not a directory")
        files: list[dict] = []
        dirs: list[str] = []
        # Folders' dates, apart from `dirs` so clients that read it as a list of names keep working.
        dir_modified: dict[str, float] = {}
        for current, subdirs, names in os.walk(root, followlinks=False):
            subdirs[:] = sorted(d for d in subdirs if not d.startswith("."))
            rel = Path(current).relative_to(root).as_posix()
            prefix = "" if rel == "." else rel + "/"
            dirs.extend(prefix + d for d in subdirs)
            for d in subdirs:
                try:
                    dir_modified[prefix + d] = (Path(current) / d).stat().st_mtime
                except OSError:
                    pass
            for name in sorted(names):
                if name.startswith("."):
                    continue
                try:
                    st = (Path(current) / name).stat()
                except OSError:
                    continue
                files.append({"path": prefix + name, "size": st.st_size, "modified": st.st_mtime})
        try:
            modified = root.stat().st_mtime
        except OSError:
            modified = None
        return {"path": path, "files": files, "dirs": dirs, "dir_modified": dir_modified, "modified": modified}

    return await run_in_threadpool(_walk)


@router.post("/upload")
async def upload_files(
    request: Request,
    path: str = Query(default=""),
    location: str = Query(default="external"),
    mtime: float | None = Query(default=None),
    files: List[UploadFile] = File(...),
):
    user = await get_current_user(request)
    _check_access(location, path, user["email"], allow_photos=True)
    base = _base(location)
    dir_path = _resolve(base, path)

    # Auto-create the destination directory (within the caller's already-checked-access subtree)
    # rather than 404-ing: a photo backup uploading into a fresh photos/<email>/YYYY/MM folder
    # has no other way to create it first without an extra, redundant round trip.
    dir_path.mkdir(parents=True, exist_ok=True)
    if not dir_path.is_dir():
        raise HTTPException(400, "Path is not a directory")

    uploaded = []
    for file in files:
        if not file.filename:
            continue
        filename = Path(file.filename).name
        if not filename or filename.startswith("."):
            continue
        dest = (dir_path / filename).resolve()
        if not _inside(dest, dir_path):
            continue
        async with aiofiles.open(dest, "wb") as f:
            while chunk := await file.read(1024 * 1024):
                await f.write(chunk)
        if mtime is not None and -62135596800 <= mtime <= 253402300799:
            # A synced folder sends the file's own time, so both copies read the same afterwards.
            os.utime(dest, (mtime, mtime))
        uploaded.append(filename)

    return {"uploaded": uploaded}


# The apps send 8–16 MB chunks; anything far bigger is refused before it's read.
MAX_CHUNK = 64 * 1024 * 1024
MAX_UPLOAD_FILE_SIZE = 50 * 1024 * 1024 * 1024  # 50 GB
MAX_UPLOAD_CHUNKS = 100_000


def _write_chunk_at_offset(part_file: Path, offset: int, data: bytes) -> None:
    if part_file.is_symlink():
        raise HTTPException(400, "Invalid upload part file")
    # "r+b" requires the file to already exist; create it empty first if this is chunk 0 (or any
    # chunk arriving before chunk 0, since chunks may arrive out of order over parallel connections).
    if not part_file.exists():
        part_file.touch()
    with open(part_file, "r+b") as f:
        f.seek(offset)
        f.write(data)


@router.post("/upload-chunk")
async def upload_chunk(
    request: Request,
    upload_id: str = Query(...),
    chunk_index: int = Query(...),
    total_chunks: int = Query(...),
    chunk_size: int = Query(...),
    filename: str = Query(...),
    file_size: int = Query(...),
    path: str = Query(default=""),
    location: str = Query(default="external"),
    mtime: float | None = Query(default=None),
    db: Session = Depends(get_session),
):
    user = await get_current_user(request)
    _check_upload_id(upload_id)
    _check_access(location, path, user["email"], allow_photos=True)
    base = _base(location)
    dir_path = _resolve(base, path)

    dir_path.mkdir(parents=True, exist_ok=True)
    if not dir_path.is_dir():
        raise HTTPException(400, "Path is not a directory")

    safe_name = Path(filename).name
    if not safe_name or safe_name.startswith("."):
        raise HTTPException(400, "Invalid filename")
    if (
        total_chunks <= 0
        or total_chunks > MAX_UPLOAD_CHUNKS
        or chunk_index < 0
        or chunk_index >= total_chunks
        or chunk_size <= 0
        or chunk_size > MAX_CHUNK
        or file_size <= 0
        or file_size > MAX_UPLOAD_FILE_SIZE
    ):
        raise HTTPException(400, "Invalid chunk parameters")
    # Quick pre-check before reading the body; re-checked atomically under the per-upload lock.
    existing = db.get(PendingUpload, upload_id)
    if existing is not None and (
        existing.owner_email != user["email"]
        or existing.path != path
        or existing.location != location
        or existing.filename != safe_name
        or existing.file_size != file_size
        or existing.chunk_size != chunk_size
        or existing.total_chunks != total_chunks
    ):
        raise HTTPException(409, "That upload id is in use")

    dest = (dir_path / safe_name).resolve()
    if not _inside(dest, dir_path):
        raise HTTPException(400, "Invalid path")

    # Read the request body before taking the lock - streaming it in is the slow part and
    # doesn't need to be serialized against other chunks of the same upload.
    parts, received_bytes = [], 0
    async for piece in request.stream():
        received_bytes += len(piece)
        # Never more than the chunk it says it is: nobody can make the server hold gigabytes.
        if received_bytes > chunk_size:
            raise HTTPException(413, "Chunk larger than its declared size")
        parts.append(piece)
    body = b"".join(parts)
    if len(body) == 0:
        raise HTTPException(400, "Empty chunk")

    # The app's photo backup names uploads by checksum, and iOS can deliver a late copy of a chunk
    # after that photo was already put together and registered. Starting a new pending upload for
    # it would leave a "paused" upload that never finishes (or a stray copy of the photo if every
    # copy arrives), so a chunk of a photo the user already has is acknowledged and dropped.
    if db.get(PendingUpload, upload_id) is None and _is_backed_up_photo(db, user["email"], upload_id):
        return {"status": "complete", "filename": safe_name, "duplicate": True}

    offset = chunk_index * chunk_size
    if offset + len(body) > file_size:
        raise HTTPException(400, "Chunk extends past declared file_size")

    part_file = dir_path / f".{upload_id}.part"
    lock = _lock_for_upload(upload_id)
    # Claim/verify ownership atomically BEFORE writing a single byte to disk (prevents TOCTOU
    # collisions between two users racing on the same upload_id in `shared/`).
    with lock:
        db.expire_all()
        pending = db.get(PendingUpload, upload_id)
        if pending is None:
            pending = PendingUpload(
                upload_id=upload_id,
                filename=safe_name,
                path=path,
                location=location,
                owner_email=user["email"],
                file_size=file_size,
                chunk_size=chunk_size,
                total_chunks=total_chunks,
            )
            db.add(pending)
            db.commit()
        elif (
            pending.owner_email != user["email"]
            or pending.path != path
            or pending.location != location
            or pending.filename != safe_name
            or pending.file_size != file_size
            or pending.chunk_size != chunk_size
            or pending.total_chunks != total_chunks
        ):
            raise HTTPException(409, "That upload id is in use")

    await run_in_threadpool(_write_chunk_at_offset, part_file, offset, body)

    with lock:
        db.expire_all()
        pending = db.get(PendingUpload, upload_id)
        if pending is None:
            return {"status": "complete", "filename": safe_name}
        received = set(json.loads(pending.received_chunks)) if pending.received_chunks else set()
        received.add(chunk_index)
        pending.received_chunks = json.dumps(sorted(received))
        pending.bytes_received = min(len(received) * chunk_size, file_size)
        db.add(pending)
        db.commit()
        is_complete = len(received) >= pending.total_chunks
        if not is_complete:
            return {"status": "ok", "received_chunks": len(received), "total_chunks": pending.total_chunks}
        actual_size = part_file.stat().st_size
        if actual_size != pending.file_size:
            raise HTTPException(409, "Upload incomplete: assembled size does not match file_size")
        part_file.replace(dest)
        if mtime is not None and -62135596800 <= mtime <= 253402300799:
            os.utime(dest, (mtime, mtime))
        db.delete(pending)
        db.commit()
    # Done with this id: its lock goes too (one per upload would otherwise pile up for good).
    _release_upload_lock(upload_id)
    return {"status": "complete", "filename": safe_name}


def _is_backed_up_photo(db: Session, email: str, checksum: str) -> bool:
    return db.exec(
        select(Photo.id).where(
            Photo.owner_email == email,
            Photo.checksum == checksum,
            Photo.status == "verified",
        )
    ).first() is not None


STALE_PENDING_UPLOAD_AGE = timedelta(days=7)


def purge_stale_pending_uploads() -> int:
    """Drops pending uploads that will never finish: ones for photos the owner already has (late
    duplicate chunks from the app's background backup) and anything untouched for a week. The web
    can resume an upload only by picking the same file again, so a week-old one is abandoned."""
    cutoff = datetime.now(timezone.utc) - STALE_PENDING_UPLOAD_AGE
    removed = 0
    with Session(engine) as db:
        for pending in db.exec(select(PendingUpload)).all():
            created = pending.created_at
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            if created >= cutoff and not _is_backed_up_photo(db, pending.owner_email, pending.upload_id):
                continue
            try:
                part_file = _resolve(_base(pending.location), pending.path) / f".{pending.upload_id}.part"
                part_file.unlink(missing_ok=True)
            except Exception:
                pass
            db.delete(pending)
            removed += 1
        db.commit()
    return removed


async def keep_pending_uploads_clean() -> None:
    while True:
        try:
            await run_in_threadpool(purge_stale_pending_uploads)
        except Exception:
            pass
        await asyncio.sleep(6 * 3600)


@router.get("/pending-uploads")
async def list_pending_uploads(request: Request, db: Session = Depends(get_session)):
    user = await get_current_user(request)
    pending = db.exec(
        select(PendingUpload).where(PendingUpload.owner_email == user["email"])
    ).all()
    return [
        {
            "upload_id": p.upload_id,
            "filename": p.filename,
            "path": p.path,
            "location": p.location,
            "file_size": p.file_size,
            "bytes_received": p.bytes_received,
            "total_chunks": p.total_chunks,
        }
        for p in pending
    ]


@router.delete("/cancel-upload/{upload_id}")
async def cancel_upload(upload_id: str, request: Request, db: Session = Depends(get_session)):
    user = await get_current_user(request)
    _check_upload_id(upload_id)
    pending = db.get(PendingUpload, upload_id)
    if not pending or pending.owner_email != user["email"]:
        raise HTTPException(404, "Upload not found")
    base = _base(pending.location)
    dir_path = _resolve(base, pending.path)
    part_file = dir_path / f".{upload_id}.part"
    if part_file.exists():
        await run_in_threadpool(part_file.unlink)
    db.delete(pending)
    db.commit()
    _release_upload_lock(upload_id)
    return {"status": "cancelled"}


class TokenBody(BaseModel):
    path: str
    location: str = "external"


@router.post("/token")
async def create_file_token(
    request: Request,
    body: TokenBody,
    db: Session = Depends(get_session),
):
    user = await get_current_user(request)
    _check_access(body.location, body.path, user["email"])
    while True:
        token = secrets.token_urlsafe(8)
        if not db.exec(select(FileViewToken).where(FileViewToken.token == token)).first():
            break
    db.add(FileViewToken(
        token=token,
        path=body.path,
        location=body.location,
        owner_email=user["email"],
    ))
    db.commit()
    return {"token": token}


@router.get("/open/{token}/info")
async def get_file_token_info(
    token: str,
    request: Request,
    db: Session = Depends(get_session),
):
    user = await get_current_user(request)
    file_token = db.exec(select(FileViewToken).where(FileViewToken.token == token)).first()
    if not file_token:
        raise HTTPException(404, "Token not found")
    if file_token.first_accessed_at:
        expiry = file_token.first_accessed_at.replace(tzinfo=timezone.utc) + timedelta(hours=24)
        if datetime.now(timezone.utc) > expiry:
            raise HTTPException(410, "Token expired")
    _check_access(file_token.location, file_token.path, user["email"])
    base = _base(file_token.location)
    file_path = _resolve(base, file_token.path)
    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(404, "File not found")
    return {"filename": file_path.name, "content_type": _guess_media_type(file_path)}


@router.get("/open/{token}")
async def open_file_by_token(
    token: str,
    request: Request,
    db: Session = Depends(get_session),
):
    user = await get_current_user(request)
    file_token = db.exec(select(FileViewToken).where(FileViewToken.token == token)).first()
    if not file_token:
        raise HTTPException(404, "Token not found")
    if file_token.first_accessed_at:
        expiry = file_token.first_accessed_at.replace(tzinfo=timezone.utc) + timedelta(hours=24)
        if datetime.now(timezone.utc) > expiry:
            raise HTTPException(410, "Token expired")
    if not file_token.first_accessed_at:
        file_token.first_accessed_at = datetime.now(timezone.utc)
        db.add(file_token)
        db.commit()
    _check_access(file_token.location, file_token.path, user["email"])
    base = _base(file_token.location)
    file_path = _resolve(base, file_token.path)
    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(404, "File not found")
    media_type = _guess_media_type(file_path)
    return inline_response(file_path, media_type)


async def _media_file(request: Request, path: str, location: str) -> Path:
    user = await get_current_user(request)
    _check_access(location, path, user["email"], allow_photos=True)
    file_path = _resolve(_base(location), path)
    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(404, "File not found")
    return file_path


@router.get("/thumbnail")
async def thumbnail_file(
    request: Request,
    path: str = Query(...),
    location: str = Query(default="external"),
    size: int = Query(default=160),
    v: str | None = Query(default=None),
):
    file_path = await _media_file(request, path, location)

    media_type = _guess_media_type(file_path)
    is_video = media.is_video(file_path)
    if not media_type.startswith("image/") and not is_video:
        return inline_response(file_path, media_type)

    size = max(40, min(size, 400))
    _THUMB_DIR.mkdir(parents=True, exist_ok=True)
    try:
        # Always wait for (and serve) the actual resized thumbnail - never fall back to the full
        # original, since that's precisely the multi-MB download per photo this endpoint exists
        # to avoid for a device populating a gallery grid. A video's is cut from its poster frame
        # instead of the page loading the video itself into every tile.
        source = await media.ensure_video_poster(file_path) if is_video else file_path
        cache_path = _thumb_cache_path(source, size)
        if not cache_path.exists():
            media.note_interactive()
        await _ensure_thumbnail(source, cache_path, size)
        return FileResponse(
            path=str(cache_path),
            media_type="image/jpeg",
            headers={**_media_headers(v), "Content-Disposition": "inline"},
        )
    except Exception:
        raise HTTPException(500, "Failed to build thumbnail")


@router.get("/poster")
async def poster_file(
    request: Request,
    path: str = Query(...),
    location: str = Query(default="external"),
    v: str | None = Query(default=None),
):
    """A video's poster frame, shown while it starts playing."""
    file_path = await _media_file(request, path, location)
    if not media.is_video(file_path):
        raise HTTPException(404, "Video not found")
    try:
        poster = await media.ensure_video_poster(file_path)
    except Exception:
        raise HTTPException(500, "Failed to build poster")
    return FileResponse(path=str(poster), media_type="image/jpeg", headers=_media_headers(v))


@router.get("/frames")
async def video_frames(
    request: Request,
    path: str = Query(...),
    location: str = Query(default="external"),
    start: float = Query(default=0, ge=0),
    end: float | None = Query(default=None, ge=0),
    count: int = Query(default=8, ge=1, le=media.MAX_FRAMES),
    size: int = Query(default=768, ge=160, le=media.POSTER_SIZE),
):
    """Frames of a video for an AI to look at (the brain's `video_frames`): `count` JPEGs from
    `start` to `end` seconds, each with the time it shows, base64 in JSON, never the video."""
    file_path = await _media_file(request, path, location)
    if not media.is_video(file_path):
        raise HTTPException(404, "Video not found")
    try:
        result = await media.video_frames(file_path, start, end, count, size)
    except Exception:
        raise HTTPException(500, "Failed to read the video's frames")
    result["frames"] = [{"time": f["time"], "jpeg": base64.b64encode(f["jpeg"]).decode()} for f in result["frames"]]
    return result


@router.get("/preview")
async def preview_file(
    request: Request,
    path: str = Query(...),
    location: str = Query(default="external"),
    v: str | None = Query(default=None),
):
    """What Quick Look and the gallery show: a 2048 px JPEG of a photo (HEIC included, which
    most browsers can't open), or a 720p MP4 of a video. A video whose light version isn't ready
    yet gets the original, jumps the queue, and isn't cached so the next look picks it up."""
    file_path = await _media_file(request, path, location)
    if media.is_video(file_path):
        preview = media.ready_video_preview(file_path)
        if preview:
            return FileResponse(path=str(preview), media_type="video/mp4", headers=_media_headers(v))
        media.queue_video_preview(file_path, first=True)
        media_type = _guess_media_type(file_path)
        return FileResponse(
            path=str(file_path),
            media_type=media_type,
            headers={**file_headers(media_type), "Cache-Control": "no-store"},
        )
    if media.is_image(file_path):
        media.note_interactive()
        try:
            preview = await media.ensure_image_preview(file_path)
        except Exception:
            raise HTTPException(500, "Failed to build preview")
        return FileResponse(path=str(preview), media_type="image/jpeg", headers=_media_headers(v))
    return inline_response(file_path, _guess_media_type(file_path))


@router.get("/view")
async def view_file(
    request: Request,
    path: str = Query(...),
    location: str = Query(default="external"),
):
    user = await get_current_user(request)
    _check_access(location, path, user["email"], allow_photos=True)
    base = _base(location)
    file_path = _resolve(base, path)

    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(404, "File not found")

    media_type = _guess_media_type(file_path)
    return inline_response(file_path, media_type)


@router.get("/disk")
async def disk_usage(request: Request):
    import shutil
    await get_current_user(request)
    usage = await run_in_threadpool(shutil.disk_usage, str(_base("external")))
    return {"total": usage.total, "used": usage.used, "free": usage.free}


class IconBody(BaseModel):
    path: str
    location: str = "external"
    icon_name: str


@router.put("/icon")
async def set_folder_icon(
    request: Request,
    body: IconBody,
    db: Session = Depends(get_session),
):
    user = await get_current_user(request)
    _check_access(body.location, body.path, user["email"])
    existing = db.exec(
        select(FolderIcon).where(
            FolderIcon.owner_email == user["email"],
            FolderIcon.location == body.location,
            FolderIcon.path == body.path,
        )
    ).first()
    if existing:
        existing.icon_name = body.icon_name
        db.add(existing)
    else:
        db.add(FolderIcon(
            owner_email=user["email"],
            location=body.location,
            path=body.path,
            icon_name=body.icon_name,
        ))
    db.commit()
    return {"ok": True}


@router.delete("/icon")
async def delete_folder_icon(
    request: Request,
    path: str = Query(...),
    location: str = Query(default="external"),
    db: Session = Depends(get_session),
):
    user = await get_current_user(request)
    existing = db.exec(
        select(FolderIcon).where(
            FolderIcon.owner_email == user["email"],
            FolderIcon.location == location,
            FolderIcon.path == path,
        )
    ).first()
    if existing:
        db.delete(existing)
        db.commit()
    return {"ok": True}


@router.get("/download")
async def download_file(
    request: Request,
    path: str = Query(...),
    location: str = Query(default="external"),
):
    user = await get_current_user(request)
    # Your own backed-up photos too, so the gallery can download originals.
    _check_access(location, path, user["email"], allow_photos=True)
    base = _base(location)
    file_path = _resolve(base, path)

    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(404, "File not found")

    return FileResponse(
        path=str(file_path),
        filename=file_path.name,
        media_type="application/octet-stream",
    )


@router.delete("")
async def delete_item(
    request: Request,
    path: str = Query(...),
    location: str = Query(default="external"),
):
    user = await get_current_user(request)
    base = _base(location)
    subtree = allowed_root(base, path, user["email"])
    # Check the unresolved leaf first so deleting a symlink unlinks it rather than rmtree-ing its target.
    leaf = unresolved_leaf(base, path, subtree)
    if leaf.is_symlink():
        leaf.unlink()
        return {"deleted": path}

    _check_access(location, path, user["email"])
    item_path = _resolve(base, path)

    if protected_root(item_path, base, user["email"]):
        raise HTTPException(403, "This folder can't be deleted")

    if not item_path.exists():
        raise HTTPException(404, "Not found")

    if item_path.is_file():
        item_path.unlink()
    else:
        shutil.rmtree(item_path)

    return {"deleted": path}


class MkdirBody(BaseModel):
    path: str
    location: str = "external"


@router.post("/mkdir")
async def create_directory(request: Request, body: MkdirBody):
    user = await get_current_user(request)
    _check_access(body.location, body.path, user["email"])
    base = _base(body.location)
    new_dir = _resolve(base, body.path)

    if new_dir.exists():
        raise HTTPException(400, "Already exists")

    try:
        new_dir.mkdir(parents=True)
    except PermissionError:
        raise HTTPException(403, "Permission denied")

    return {"created": body.path}


class TouchBody(BaseModel):
    path: str
    location: str = "external"


@router.post("/touch")
async def create_file(request: Request, body: TouchBody):
    user = await get_current_user(request)
    _check_access(body.location, body.path, user["email"])
    base = _base(body.location)
    file_path = _resolve(base, body.path)

    if file_path.exists():
        raise HTTPException(400, "Already exists")

    try:
        file_path.touch()
    except PermissionError:
        raise HTTPException(403, "Permission denied")

    return {"created": body.path}


class RenameBody(BaseModel):
    path: str
    new_name: str
    location: str = "external"


@router.post("/rename")
async def rename_item(request: Request, body: RenameBody):
    user = await get_current_user(request)
    _check_access(body.location, body.path, user["email"])
    base = _base(body.location)
    item = _resolve(base, body.path)

    if not item.exists():
        raise HTTPException(404, "Not found")
    if protected_root(item, base, user["email"]):
        raise HTTPException(403, "This folder can't be renamed")

    new_name = Path(body.new_name).name
    if not new_name or new_name.startswith("."):
        raise HTTPException(400, "Invalid name")

    dest = item.parent / new_name
    if dest.exists():
        raise HTTPException(400, "Already exists")

    try:
        item.rename(dest)
    except PermissionError:
        raise HTTPException(403, "Permission denied")

    return {"renamed": body.path}


def _copy_name(parent: Path, name: str) -> Path:
    if '.' in name and not name.startswith('.'):
        stem, ext = name.rsplit('.', 1)
        ext = f'.{ext}'
    else:
        stem, ext = name, ''
    candidate = parent / f'{stem} copy{ext}'
    n = 2
    while candidate.exists():
        candidate = parent / f'{stem} copy {n}{ext}'
        n += 1
    return candidate


class CopyBody(BaseModel):
    path: str
    dest_dir: str
    location: str = "external"


def _skip_symlinks(directory: str, names: list[str]) -> set[str]:
    base = Path(directory)
    return {n for n in names if (base / n).is_symlink()}


@router.post("/copy")
async def copy_item(request: Request, body: CopyBody):
    user = await get_current_user(request)
    _check_access(body.location, body.path, user["email"])
    _check_access(body.location, body.dest_dir, user["email"])
    base = _base(body.location)
    item = _resolve(base, body.path)
    dest_dir = _resolve(base, body.dest_dir)

    if not item.exists():
        raise HTTPException(404, "Source not found")
    if not dest_dir.is_dir():
        raise HTTPException(400, "Destination is not a directory")
    if item.is_dir() and dest_dir.is_relative_to(item):
        raise HTTPException(400, "Cannot copy a folder into itself")

    dest = dest_dir / item.name
    if dest.exists():
        raise HTTPException(400, "Item already exists at destination")

    try:
        if item.is_dir():
            await run_in_threadpool(shutil.copytree, str(item), str(dest), False, _skip_symlinks)
        else:
            await run_in_threadpool(shutil.copy2, str(item), str(dest))
    except PermissionError:
        raise HTTPException(403, "Permission denied")

    return {"copied": str(dest.relative_to(base))}


class DuplicateBody(BaseModel):
    path: str
    location: str = "external"


@router.post("/duplicate")
async def duplicate_item(request: Request, body: DuplicateBody):
    user = await get_current_user(request)
    _check_access(body.location, body.path, user["email"])
    base = _base(body.location)
    item = _resolve(base, body.path)

    if not item.exists():
        raise HTTPException(404, "Not found")
    if protected_root(item, base, user["email"]):
        raise HTTPException(403, "This folder can't be duplicated")

    dest = _copy_name(item.parent, item.name)

    try:
        if item.is_dir():
            await run_in_threadpool(shutil.copytree, str(item), str(dest), False, _skip_symlinks)
        else:
            await run_in_threadpool(shutil.copy2, str(item), str(dest))
    except PermissionError:
        raise HTTPException(403, "Permission denied")

    return {"duplicated": str(dest.relative_to(base))}


class MoveBody(BaseModel):
    path: str
    dest_dir: str
    location: str = "external"


@router.post("/move")
async def move_item(request: Request, body: MoveBody):
    user = await get_current_user(request)
    _check_access(body.location, body.path, user["email"])
    _check_access(body.location, body.dest_dir, user["email"])
    base = _base(body.location)
    item = _resolve(base, body.path)
    dest_dir = _resolve(base, body.dest_dir)

    if not item.exists():
        raise HTTPException(404, "Source not found")
    if not dest_dir.is_dir():
        raise HTTPException(400, "Destination is not a directory")
    if protected_root(item, base, user["email"]):
        raise HTTPException(403, "This folder can't be moved")

    if item.is_dir() and dest_dir.is_relative_to(item):
        raise HTTPException(400, "Cannot move a folder into itself")

    dest = dest_dir / item.name
    if dest.exists():
        raise HTTPException(400, "Item already exists at destination")

    try:
        shutil.move(str(item), str(dest))
    except PermissionError:
        raise HTTPException(403, "Permission denied")

    return {"moved": str(dest.relative_to(base))}


@router.get("/download-zip")
async def download_folder_zip(
    request: Request,
    path: str = Query(...),
    location: str = Query(default="external"),
):
    from app.routes.share_access import _stream_zip

    user = await get_current_user(request)
    _check_access(location, path, user["email"])
    base = _base(location)
    dir_path = _resolve(base, path)

    if not dir_path.exists() or not dir_path.is_dir():
        raise HTTPException(400, "Path is not a directory")

    return StreamingResponse(
        _stream_zip(dir_path),
        media_type="application/zip",
        headers={"Content-Disposition": safe_content_disposition(f"{dir_path.name}.zip")},
    )


class CompressBody(BaseModel):
    path: str
    location: str = "external"


@router.post("/compress")
async def compress_item(request: Request, body: CompressBody):
    user = await get_current_user(request)
    _check_access(body.location, body.path, user["email"])
    base = _base(body.location)
    item = _resolve(base, body.path)

    if not item.exists():
        raise HTTPException(404, "Not found")
    if protected_root(item, base, user["email"]):
        raise HTTPException(403, "This folder can't be compressed")

    zip_path = item.parent / f"{item.name}.zip"
    if zip_path.exists():
        raise HTTPException(400, "Zip file already exists")

    def _do_compress():
        item_root = item.resolve()
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            if item.is_dir():
                for f in sorted(item.rglob("*")):
                    if f.is_symlink() or not f.is_file():
                        continue
                    if not f.resolve().is_relative_to(item_root):
                        continue
                    zf.write(f, Path(item.name) / f.relative_to(item))
            elif not item.is_symlink():
                zf.write(item, item.name)

    try:
        await run_in_threadpool(_do_compress)
    except PermissionError:
        raise HTTPException(403, "Permission denied")

    return {"compressed": str(zip_path.relative_to(base))}


class DecompressBody(BaseModel):
    path: str
    location: str = "external"


@router.post("/decompress")
async def decompress_item(request: Request, body: DecompressBody):
    from app.routes.compression import extract_zip_safely

    user = await get_current_user(request)
    _check_access(body.location, body.path, user["email"])
    base = _base(body.location)
    file_path = _resolve(base, body.path)

    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(404, "File not found")

    if file_path.suffix.lower() != ".zip":
        raise HTTPException(400, "Not a zip file")

    dest_dir = file_path.parent.resolve()

    try:
        await run_in_threadpool(extract_zip_safely, file_path, dest_dir)
    except zipfile.BadZipFile:
        raise HTTPException(400, "Invalid or corrupted zip file")
    except ValueError as e:
        msg = str(e)
        raise HTTPException(507 if "free space" in msg.lower() else 400, msg)
    except PermissionError:
        raise HTTPException(403, "Permission denied")

    return {"decompressed": body.path}
