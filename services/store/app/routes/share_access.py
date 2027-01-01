import io
import os
import queue
import secrets
import shutil
import threading
import time
import zipfile
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import List, Optional

import aiofiles
import bcrypt
from fastapi import APIRouter, Depends, HTTPException, Query, Request, UploadFile, File
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from sqlmodel import Session, select

from app import media
from app.database import get_session
from app.models import ShareLink, ShareSession, ShareFileToken, FolderIcon
from app.utils import (
    get_base,
    resolve_path,
    safe_content_disposition,
    unresolved_leaf,
    list_directory_entries as _list_entries,
    guess_media_type as _guess_media_type,
    inline_response,
    file_headers,
    PUBLIC_URL,
)

router = APIRouter(prefix="/api/share", tags=["share-access"])



SESSION_TTL_HOURS = 24

_share_cache: dict[str, tuple[ShareLink, float]] = {}
_SHARE_CACHE_TTL = 60.0


def _get_share(token: str, db: Session) -> ShareLink:
    now = time.monotonic()
    cached = _share_cache.get(token)
    if cached and cached[1] > now:
        return cached[0]
    share = db.exec(select(ShareLink).where(ShareLink.token == token)).first()
    if not share:
        raise HTTPException(404, "Share not found")
    db.expunge(share)
    _share_cache[token] = (share, now + _SHARE_CACHE_TTL)
    return share


def _invalidate_share_cache(token: str):
    _share_cache.pop(token, None)


def _verify_session(share: ShareLink, request: Request, db: Session):
    if not share.password_hash:
        return
    session_token = (
        request.headers.get("X-Share-Session")
        or request.query_params.get("session")
    )
    if not session_token:
        raise HTTPException(401, "Password required")
    sess = db.exec(
        select(ShareSession)
        .where(ShareSession.session_token == session_token)
        .where(ShareSession.share_token == share.token)
    ).first()
    if not sess:
        raise HTTPException(401, "Session expired or invalid")
    expires = sess.expires_at if sess.expires_at.tzinfo is not None else sess.expires_at.replace(tzinfo=timezone.utc)
    if expires < datetime.now(timezone.utc):
        raise HTTPException(401, "Session expired or invalid")


def _require_editable(share: ShareLink):
    if not share.editable:
        raise HTTPException(403, "This share is read-only")


def _share_resolve(share: ShareLink, subpath: str) -> Path:
    base = get_base(share.location)
    share_root = (base / share.path).resolve()
    if not share_root.resolve().is_relative_to(base.resolve()):
        raise HTTPException(400, "Invalid share path")
    return resolve_path(share_root, subpath)


def _require_not_root(share: ShareLink, item: Path) -> None:
    """Whoever has an editable link changes what's inside the shared folder, never the folder
    itself: deleting or renaming it would take the owner's whole folder with it."""
    if item.resolve() == _share_resolve(share, "").resolve():
        raise HTTPException(403, "The shared folder itself can't be changed")


def drop_share_sessions(db: Session, token: str) -> None:
    """Signs out everyone who opened a password-protected link (its password changed or it's gone)."""
    for sess in db.exec(select(ShareSession).where(ShareSession.share_token == token)).all():
        db.delete(sess)
    for ft in db.exec(select(ShareFileToken).where(ShareFileToken.share_token == token)).all():
        db.delete(ft)


def _share_is_file(share: ShareLink) -> bool:
    try:
        return _share_resolve(share, "").is_file()
    except HTTPException:
        return False


def _file_facts(share: ShareLink) -> dict:
    """Whether the share is a single file and, if so, its type, size and modification time."""
    facts = {"is_file": False, "content_type": None, "size": None, "modified": None}
    try:
        target = _share_resolve(share, "")
        if target.is_file():
            stat = target.stat()
            facts.update(
                is_file=True,
                content_type=_guess_media_type(target),
                size=stat.st_size,
                modified=int(stat.st_mtime),
            )
    except (HTTPException, OSError):
        pass
    return facts


# ── Metadata & auth ──────────────────────────────────────────────────────────

@router.get("")
def list_public_shares(db: Session = Depends(get_session)):
    shares = db.exec(select(ShareLink).where(ShareLink.public == True)).all()
    return [
        {
            "token": s.token,
            "label": s.path.split("/")[-1] or s.token,
            "has_password": s.password_hash is not None,
            "url": f"{PUBLIC_URL}/share/{s.token}",
            **_file_facts(s),
        }
        for s in shares
    ]


@router.get("/{token}")
def get_share_info(token: str, db: Session = Depends(get_session)):
    share = _get_share(token, db)
    return {
        "token": share.token,
        "label": share.path.split("/")[-1] or share.token,
        "has_password": share.password_hash is not None,
        "locked": bool(share.locked) and share.password_hash is not None,
        "editable": share.editable,
        **_file_facts(share),
    }


class AuthBody(BaseModel):
    password: str


# Wrong share passwords. A link takes three in a row (`share_links.failed_attempts`, kept in the
# database), and the third locks it until its owner sets a new password: a link's password can't
# be guessed, only changed. Per visitor address too, in memory. Guesses are counted as they start,
# under one lock, so a burst sent at once gets three checks between them.
LINK_MAX_FAILURES = 3
_PASSWORD_WINDOW = 15 * 60
_IP_LIMIT = 10
_PASSWORD_MAX_KEYS = 10_000
_password_failures: dict[str, list[float]] = {}
# Guesses let through and still being checked (bcrypt takes a while), by key.
_password_pending: dict[str, int] = {}
_password_lock = threading.Lock()

LINK_LOCKED = ("This link locked itself after three wrong passwords. Ask whoever shared it to set a "
               "new password.")


def _recent_failures(key: str, now: float) -> list[float]:
    times = [t for t in _password_failures.get(key, []) if now - t < _PASSWORD_WINDOW]
    if times:
        _password_failures[key] = times
    else:
        _password_failures.pop(key, None)
    return times


def _release(key: str) -> None:
    left = _password_pending.get(key, 0) - 1
    if left > 0:
        _password_pending[key] = left
    else:
        _password_pending.pop(key, None)


@router.post("/{token}/auth")
def authenticate_share(token: str, body: AuthBody, request: Request, db: Session = Depends(get_session)):
    share = _get_share(token, db)
    if not share.password_hash:
        raise HTTPException(400, "Share has no password")
    # Set by the gateway for every request (a client's own X-Real-IP never gets through it).
    ip = request.headers.get("X-Real-IP") or (request.client.host if request.client else "?")
    ip_key, link_key = f"ip:{ip}", f"share:{token}"
    now = time.time()

    def live() -> ShareLink:
        # The row itself, never the few-seconds cache: the count and the lock must be the latest.
        row = db.exec(select(ShareLink).where(ShareLink.token == token)).first()
        if not row or not row.password_hash:
            raise HTTPException(404, "Share not found")
        return row

    with _password_lock:
        share = live()
        if share.locked or (share.failed_attempts or 0) + _password_pending.get(link_key, 0) >= LINK_MAX_FAILURES:
            raise HTTPException(423, LINK_LOCKED)
        if len(_recent_failures(ip_key, now)) + _password_pending.get(ip_key, 0) >= _IP_LIMIT:
            raise HTTPException(429, "Too many wrong passwords. Try again in a few minutes.")
        for k in (ip_key, link_key):
            _password_pending[k] = _password_pending.get(k, 0) + 1
    ok = False
    locked_now = False
    try:
        encoded = body.password.encode("utf-8")
        ok = len(encoded) <= 72 and bcrypt.checkpw(encoded, share.password_hash.encode())
    finally:
        # Done being checked and, if wrong, counted in the same step: never a moment where a guess
        # counts as neither.
        with _password_lock:
            _release(ip_key)
            _release(link_key)
            share = live()
            if ok:
                share.failed_attempts = 0
            else:
                if len(_password_failures) >= _PASSWORD_MAX_KEYS:
                    for existing_key in list(_password_failures):
                        _recent_failures(existing_key, now)
                    while len(_password_failures) >= _PASSWORD_MAX_KEYS:
                        del _password_failures[next(iter(_password_failures))]
                _password_failures.setdefault(ip_key, []).append(now)
                share.failed_attempts = (share.failed_attempts or 0) + 1
                if share.failed_attempts >= LINK_MAX_FAILURES:
                    share.locked = locked_now = True
            db.add(share)
            db.commit()
            _invalidate_share_cache(token)
    if locked_now:
        raise HTTPException(423, LINK_LOCKED)
    if not ok:
        raise HTTPException(401, "Incorrect password")

    session_token = secrets.token_urlsafe(32)
    expires_at = datetime.now(timezone.utc) + timedelta(hours=SESSION_TTL_HOURS)
    sess = ShareSession(session_token=session_token, share_token=token, expires_at=expires_at)
    db.add(sess)
    db.commit()
    return {"session_token": session_token}


# ── Share file token ─────────────────────────────────────────────────────────

class ShareFileTokenBody(BaseModel):
    path: str


@router.post("/{token}/files/token")
def create_share_file_token(
    token: str,
    request: Request,
    body: ShareFileTokenBody,
    db: Session = Depends(get_session),
):
    share = _get_share(token, db)
    _verify_session(share, request, db)
    base = get_base(share.location)
    share_root = (base / share.path).resolve()
    file_path = resolve_path(share_root, body.path)
    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(404, "File not found")
    session_tok = (
        request.headers.get("X-Share-Session")
        or request.query_params.get("session")
    )
    # The same file asked again (the viewer opens it on every visit) gets the token it was given an
    # hour ago at most, and tokens past their day are dropped: a link with no password can't be used
    # to fill the database with them.
    now = datetime.now(timezone.utc)
    for old in db.exec(select(ShareFileToken).where(ShareFileToken.share_token == token)
                       .where(ShareFileToken.created_at < now - timedelta(hours=24))).all():
        db.delete(old)
    recent = db.exec(
        select(ShareFileToken)
        .where(ShareFileToken.share_token == token)
        .where(ShareFileToken.path == body.path)
        .where(ShareFileToken.session_token == session_tok)
        .where(ShareFileToken.created_at > now - timedelta(hours=1))
    ).first()
    if recent:
        db.commit()
        return {"token": recent.token}
    while True:
        file_token = secrets.token_urlsafe(8)
        if not db.exec(select(ShareFileToken).where(ShareFileToken.token == file_token)).first():
            break
    db.add(ShareFileToken(
        token=file_token,
        share_token=token,
        path=body.path,
        session_token=session_tok,
    ))
    db.commit()
    return {"token": file_token}


# ── File access ───────────────────────────────────────────────────────────────

# The gallery's tile sizes, warmed up ahead of the requests for them.
_GALLERY_THUMB_SIZES = [320]


@router.get("/{token}/files/list")
async def list_files(
    token: str,
    request: Request,
    path: str = Query(default=""),
    db: Session = Depends(get_session),
):
    share = _get_share(token, db)
    _verify_session(share, request, db)
    dir_path = _share_resolve(share, path)

    if not dir_path.exists() or not dir_path.is_dir():
        raise HTTPException(404, "Directory not found")

    entries = _list_entries(dir_path)

    dir_names = [e["name"] for e in entries if e["type"] == "directory"]
    if dir_names:
        share_base = share.path.rstrip("/")
        sub = path.strip("/")
        prefix = f"{share_base}/{sub}/" if sub else f"{share_base}/"
        paths_to_check = [f"{prefix}{name}" for name in dir_names]
        icons = db.exec(
            select(FolderIcon).where(
                FolderIcon.owner_email == share.owner_email,
                FolderIcon.location == share.location,
                FolderIcon.path.in_(paths_to_check),
            )
        ).all()
        icon_map = {i.path: i.icon_name for i in icons}
        for e in entries:
            if e["type"] == "directory":
                full_path = f"{prefix}{e['name']}"
                if full_path in icon_map:
                    e["icon_name"] = icon_map[full_path]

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
    # Thumbnails, posters, photo previews and the 720p videos start being made now, so they're
    # ready (or close) by the time the page asks for them.
    media.warm_up(media_files, _GALLERY_THUMB_SIZES)

    return {"path": path, "entries": entries}


@router.get("/{token}/files/view")
def view_file(
    token: str,
    request: Request,
    path: str = Query(default=""),
    db: Session = Depends(get_session),
):
    share = _get_share(token, db)
    _verify_session(share, request, db)
    file_path = _share_resolve(share, path)

    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(404, "File not found")

    media_type = _guess_media_type(file_path)
    return inline_response(file_path, media_type)


@router.get("/{token}/files/thumbnail")
async def share_thumbnail(
    token: str,
    request: Request,
    path: str = Query(default=""),
    size: int = Query(default=160),
    db: Session = Depends(get_session),
):
    from app.routes.files import _THUMB_DIR, _thumb_cache_path, _ensure_thumbnail

    share = _get_share(token, db)
    _verify_session(share, request, db)
    file_path = _share_resolve(share, path)

    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(404, "File not found")

    media_type = _guess_media_type(file_path)
    is_video = media.is_video(file_path)
    if not media_type.startswith("image/") and not is_video:
        return inline_response(file_path, media_type)

    size = media.thumb_size(size)
    _THUMB_DIR.mkdir(parents=True, exist_ok=True)
    try:
        # A video's thumbnail is cut from its poster frame, rather than the page loading the
        # video itself into every tile.
        source = await media.ensure_video_poster(file_path) if is_video else file_path
        cache_path = _thumb_cache_path(source, size)
        await _ensure_thumbnail(source, cache_path, size)
        return FileResponse(
            path=str(cache_path),
            media_type="image/jpeg",
            headers={**media.cache_headers(share.password_hash is not None), "Content-Disposition": "inline"},
        )
    except Exception:
        raise HTTPException(500, "Failed to build thumbnail")


@router.get("/{token}/files/poster")
async def share_poster(
    token: str,
    request: Request,
    path: str = Query(default=""),
    db: Session = Depends(get_session),
):
    """A video's poster frame, shown while it starts playing."""
    share = _get_share(token, db)
    _verify_session(share, request, db)
    file_path = _share_resolve(share, path)
    if not file_path.is_file() or not media.is_video(file_path):
        raise HTTPException(404, "Video not found")
    try:
        poster = await media.ensure_video_poster(file_path)
    except Exception:
        raise HTTPException(500, "Failed to build poster")
    return FileResponse(path=str(poster), media_type="image/jpeg", headers=media.cache_headers(share.password_hash is not None))


@router.get("/{token}/files/preview")
async def share_preview(
    token: str,
    request: Request,
    path: str = Query(default=""),
    db: Session = Depends(get_session),
):
    """What the viewer shows: a 2048 px JPEG of a photo, or a 720p MP4 of a video.

    A video whose 720p version isn't ready yet gets the original, moved to the front of the
    queue, and is sent without caching so the next visit picks up the light version.
    """
    share = _get_share(token, db)
    _verify_session(share, request, db)
    file_path = _share_resolve(share, path)
    if not file_path.is_file():
        raise HTTPException(404, "File not found")
    private = share.password_hash is not None

    if media.is_video(file_path):
        preview = media.ready_video_preview(file_path)
        if preview:
            return FileResponse(path=str(preview), media_type="video/mp4", headers=media.cache_headers(private))
        media.queue_video_preview(file_path, first=True)
        media_type = _guess_media_type(file_path)
        return FileResponse(
            path=str(file_path),
            media_type=media_type,
            headers={**file_headers(media_type), "Cache-Control": "no-store"},
        )
    if media.is_image(file_path):
        try:
            preview = await media.ensure_image_preview(file_path)
        except Exception:
            raise HTTPException(500, "Failed to build preview")
        return FileResponse(path=str(preview), media_type="image/jpeg", headers=media.cache_headers(private))
    return inline_response(file_path, _guess_media_type(file_path))


@router.get("/{token}/files/download")
def download_file(
    token: str,
    request: Request,
    path: str = Query(default=""),
    db: Session = Depends(get_session),
):
    share = _get_share(token, db)
    _verify_session(share, request, db)
    file_path = _share_resolve(share, path)

    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(404, "File not found")

    return FileResponse(path=file_path, filename=file_path.name, media_type="application/octet-stream")


@router.get("/{token}/files/download-zip")
def download_folder_zip(
    token: str,
    request: Request,
    path: str = Query(...),
    db: Session = Depends(get_session),
):
    share = _get_share(token, db)
    _verify_session(share, request, db)
    dir_path = _share_resolve(share, path)

    if not dir_path.exists() or not dir_path.is_dir():
        raise HTTPException(400, "Path is not a directory")

    return StreamingResponse(
        _stream_zip(dir_path),
        media_type="application/zip",
        headers={"Content-Disposition": safe_content_disposition(f"{dir_path.name}.zip")},
    )


class _QueueWriter(io.RawIOBase):
    """A write-only, unseekable file that hands every write to a queue (zipfile copes with that).
    Gives up once `cancelled` is set, so a download dropped halfway doesn't leave it blocked."""

    def __init__(self, chunks: queue.Queue, cancelled: threading.Event):
        self._chunks = chunks
        self._cancelled = cancelled

    def writable(self):
        return True

    def write(self, data):
        while True:
            if self._cancelled.is_set():
                raise OSError("Download cancelled")
            try:
                self._chunks.put(bytes(data), timeout=1)
                return len(data)
            except queue.Full:
                continue


def _stream_zip(dir_path: Path):
    """Zips the folder as it's sent instead of in memory first, which for a folder of phone
    videos meant gigabytes of RAM and nothing reaching the browser until the whole zip was done.
    Stored, not deflated: photos and videos don't shrink, and deflating them only costs CPU."""
    chunks: queue.Queue = queue.Queue(maxsize=16)
    cancelled = threading.Event()
    done = object()

    def write():
        root_resolved = dir_path.resolve()
        try:
            with zipfile.ZipFile(_QueueWriter(chunks, cancelled), "w", zipfile.ZIP_STORED, allowZip64=True) as zf:
                for f in sorted(dir_path.rglob("*")):
                    if f.is_symlink() or not f.is_file() or f.name.startswith("."):
                        continue
                    if not f.resolve().is_relative_to(root_resolved):
                        continue
                    zf.write(f, Path(dir_path.name) / f.relative_to(dir_path))
        except OSError:
            pass
        finally:
            # Unblocks the reader even when the queue is full and nobody is reading any more.
            while not cancelled.is_set():
                try:
                    chunks.put(done, timeout=1)
                    break
                except queue.Full:
                    continue

    threading.Thread(target=write, daemon=True).start()
    try:
        while (chunk := chunks.get()) is not done:
            yield chunk
    finally:
        cancelled.set()


# ── Write operations (editable shares only) ───────────────────────────────────

@router.post("/{token}/files/upload")
async def upload_files(
    token: str,
    request: Request,
    path: str = Query(default=""),
    files: List[UploadFile] = File(...),
    db: Session = Depends(get_session),
):
    share = _get_share(token, db)
    _verify_session(share, request, db)
    _require_editable(share)
    dir_path = _share_resolve(share, path)

    if not dir_path.exists() or not dir_path.is_dir():
        raise HTTPException(404, "Directory not found")

    uploaded = []
    for file in files:
        if not file.filename:
            continue
        filename = Path(file.filename).name
        if not filename or filename.startswith("."):
            continue
        dest = (dir_path / filename).resolve()
        if not dest.resolve().is_relative_to(dir_path.resolve()):
            continue
        async with aiofiles.open(dest, "wb") as f:
            while chunk := await file.read(1024 * 1024):
                await f.write(chunk)
        uploaded.append(filename)

    return {"uploaded": uploaded}


class MkdirBody(BaseModel):
    path: str


@router.post("/{token}/files/mkdir")
def create_directory(
    token: str,
    request: Request,
    body: MkdirBody,
    db: Session = Depends(get_session),
):
    share = _get_share(token, db)
    _verify_session(share, request, db)
    _require_editable(share)
    new_dir = _share_resolve(share, body.path)

    if new_dir.exists():
        raise HTTPException(400, "Already exists")
    try:
        new_dir.mkdir(parents=True)
    except PermissionError:
        raise HTTPException(403, "Permission denied")
    return {"created": body.path}


class RenameBody(BaseModel):
    path: str
    new_name: str


@router.post("/{token}/files/rename")
def rename_item(
    token: str,
    request: Request,
    body: RenameBody,
    db: Session = Depends(get_session),
):
    share = _get_share(token, db)
    _verify_session(share, request, db)
    _require_editable(share)
    item = _share_resolve(share, body.path)

    if not item.exists():
        raise HTTPException(404, "Not found")
    _require_not_root(share, item)
    new_name = Path(body.new_name).name
    if not new_name or new_name.startswith("."):
        raise HTTPException(400, "Invalid name")
    dest = item.parent / new_name
    if dest.exists():
        raise HTTPException(400, "Already exists")
    try:
        item.rename(dest)
    except OSError:
        raise HTTPException(500, "Could not rename item")
    return {"renamed": body.path}


@router.delete("/{token}/files")
def delete_item(
    token: str,
    request: Request,
    path: str = Query(...),
    db: Session = Depends(get_session),
):
    share = _get_share(token, db)
    _verify_session(share, request, db)
    _require_editable(share)
    share_root = _share_resolve(share, "").resolve()
    if path.lstrip("/"):
        leaf = unresolved_leaf(share_root, path, share_root)
        if leaf.is_symlink():
            leaf.unlink()
            return {"deleted": path}
    item = _share_resolve(share, path)

    if not item.exists():
        raise HTTPException(404, "Not found")
    _require_not_root(share, item)
    if item.is_file():
        item.unlink()
    else:
        shutil.rmtree(item)
    return {"deleted": path}
