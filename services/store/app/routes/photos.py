import asyncio
import hashlib
import logging
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from sqlalchemy import and_, or_
from sqlmodel import Session, select

from app import media
from app.auth import get_current_user
from app.database import engine, get_session
from app.models import AlbumPhoto, Photo
from app.utils import check_access, get_base, resolve_path, guess_media_type

router = APIRouter(prefix="/api/photos", tags=["photos"])
log = logging.getLogger(__name__)


def _check_photo_access(location: str, path: str, email: str) -> None:
    """Enforces that `path` stays strictly inside `photos/<email>` even after resolving `..` and
    symlinks (prevents cross-user file deletion or theft via traversal)."""
    check_access(location, path, email, allow_photos=True)
    clean = path.lstrip("/")
    parts = Path(clean).parts
    if len(parts) < 2 or parts[0] != "photos" or parts[1] != email:
        raise HTTPException(403, "Access denied")
    base = get_base(location)
    photos_root = (base / "photos" / email).resolve()
    resolved = resolve_path(base, path)
    if not resolved.is_relative_to(photos_root):
        raise HTTPException(403, "Access denied")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def _parse_iso(value: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _serialize(photo: Photo) -> dict:
    return {
        "id": photo.id,
        "path": photo.path,
        "location": photo.location,
        "checksum": photo.checksum,
        "source_asset_id": photo.source_asset_id,
        "original_filename": photo.original_filename,
        "file_size": photo.file_size,
        "mime_type": photo.mime_type,
        "width": photo.width,
        "height": photo.height,
        "taken_at": photo.taken_at.isoformat() if photo.taken_at else None,
        "is_screenshot": photo.is_screenshot,
        "is_camera_original": photo.is_camera_original,
        "source_type": photo.source_type,
        "camera_make": photo.camera_make,
        "camera_model": photo.camera_model,
        "gps_lat": photo.gps_lat,
        "gps_lon": photo.gps_lon,
        "status": photo.status,
        "uploaded_at": photo.uploaded_at.isoformat(),
        "verified_at": photo.verified_at.isoformat() if photo.verified_at else None,
        # A video's length, once its poster's been made (the grid's badge shows it).
        "duration": _duration(photo),
    }


def _duration(photo: Photo) -> Optional[float]:
    if not (photo.mime_type or "").startswith("video/"):
        return None
    try:
        info = media.cached_video_info(resolve_path(get_base(photo.location), photo.path))
    except Exception:
        return None
    return round(info["duration"], 2) if info and info.get("duration") else None


class PhotoCreateBody(BaseModel):
    path: str
    location: str = "external"
    checksum: str
    original_filename: str
    source_asset_id: Optional[str] = None
    file_size: int
    mime_type: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    taken_at: Optional[str] = None
    is_screenshot: bool = False
    is_camera_original: bool = False
    source_type: str = "unknown"
    camera_make: Optional[str] = None
    camera_model: Optional[str] = None
    gps_lat: Optional[float] = None
    gps_lon: Optional[float] = None


_SQLITE_IN_BATCH = 500


def _batched(items: list, size: int):
    for i in range(0, len(items), size):
        yield items[i:i + size]


class CheckExistingBody(BaseModel):
    source_asset_ids: List[str]


@router.post("")
async def register_photo(
    request: Request,
    body: PhotoCreateBody,
    db: Session = Depends(get_session),
):
    user = await get_current_user(request)
    email = user["email"]
    _check_photo_access(body.location, body.path, email)

    base = get_base(body.location)
    file_path = resolve_path(base, body.path)

    existing = db.exec(
        select(Photo).where(Photo.owner_email == email, Photo.checksum == body.checksum)
    ).first()
    if existing:
        existing_path = resolve_path(base, existing.path)
        if file_path.exists() and file_path.resolve() != existing_path.resolve():
            await run_in_threadpool(file_path.unlink)
        return _serialize(existing)

    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(404, "File not found - upload it via /api/files/upload first")

    actual_checksum = await run_in_threadpool(_sha256_file, file_path)
    if actual_checksum != body.checksum:
        # Don't persist a Photo row under a checksum that doesn't match what's actually on disk:
        # check-existing/metadata-by-asset key purely off source_asset_id, so a row like that
        # would make the client believe this asset was backed up successfully forever, silently
        # hiding a corrupted backup instead of letting the client detect and retry it.
        await run_in_threadpool(file_path.unlink)
        raise HTTPException(422, "Checksum mismatch - uploaded file is corrupt, re-upload it")

    photo = Photo(
        owner_email=email,
        checksum=body.checksum,
        source_asset_id=body.source_asset_id,
        path=body.path,
        location=body.location,
        original_filename=body.original_filename,
        file_size=body.file_size,
        mime_type=body.mime_type,
        width=body.width,
        height=body.height,
        taken_at=_parse_iso(body.taken_at) if body.taken_at else None,
        is_screenshot=body.is_screenshot,
        is_camera_original=body.is_camera_original,
        source_type=body.source_type,
        camera_make=body.camera_make,
        camera_model=body.camera_model,
        gps_lat=body.gps_lat,
        gps_lon=body.gps_lon,
        status="verified",
        verified_at=datetime.now(timezone.utc),
    )
    db.add(photo)
    db.commit()
    db.refresh(photo)
    # The app uploads it named by checksum; now that it has an id it gets its readable name.
    try:
        if await run_in_threadpool(_give_readable_name, photo, base):
            db.add(photo)
            db.commit()
            db.refresh(photo)
    except Exception:
        log.exception("Couldn't rename photo %s", photo.id)
    return _serialize(photo)


@router.post("/check-existing")
async def check_existing(
    request: Request,
    body: CheckExistingBody,
    db: Session = Depends(get_session),
):
    user = await get_current_user(request)
    if not body.source_asset_ids:
        return {"known_asset_ids": []}
    known: list[str] = []
    for batch in _batched(body.source_asset_ids, _SQLITE_IN_BATCH):
        rows = db.exec(
            select(Photo.source_asset_id).where(
                Photo.owner_email == user["email"],
                Photo.status == "verified",
                Photo.source_asset_id.in_(batch),
            )
        ).all()
        known.extend(r for r in rows if r)
    return {"known_asset_ids": known}


class AssetMetadataBody(BaseModel):
    source_asset_ids: List[str]


@router.post("/metadata-by-asset")
async def metadata_by_asset(
    request: Request,
    body: AssetMetadataBody,
    db: Session = Depends(get_session),
):
    user = await get_current_user(request)
    if not body.source_asset_ids:
        return {"items": {}}
    items: dict[str, dict] = {}
    for batch in _batched(body.source_asset_ids, _SQLITE_IN_BATCH):
        rows = db.exec(
            select(Photo).where(
                Photo.owner_email == user["email"],
                Photo.status == "verified",
                Photo.source_asset_id.in_(batch),
            )
        ).all()
        for row in rows:
            if not row.source_asset_id:
                continue
            items[row.source_asset_id] = {
                "checksum": row.checksum,
                "taken_at": row.taken_at.isoformat() if row.taken_at else None,
                "width": row.width,
                "height": row.height,
                "original_filename": row.original_filename,
                "file_size": row.file_size,
            }
    return {"items": items}


class ThumbnailsRequest(BaseModel):
    ids: List[int]


# Thumbnails per bulk request, and the size handed out: the same 320 px tiles the web gallery uses,
# which `media.keep_photo_thumbnails` keeps ready for every photo.
THUMBNAILS_PER_REQUEST = 300
BULK_THUMB_SIZE = 320


@router.post("/thumbnails")
async def bulk_thumbnails(body: ThumbnailsRequest, request: Request, db: Session = Depends(get_session)):
    """Many photos' thumbnails in one response, for the iPhone app to keep every thumbnail on the
    phone like Photos does. One request per tile meant ~12,000 round trips through the tunnel for
    a library; this is a few dozen. Body: for each id asked for, in order, a 4-byte id and a
    4-byte length (big-endian), then that many bytes of JPEG (length 0 if there's none)."""
    from fastapi import Response
    from app.routes.files import _THUMB_DIR, _ensure_thumbnail, _thumb_cache_path

    user = await get_current_user(request)
    # Each id goes back as 4 bytes: anything that doesn't fit is no photo of anyone's.
    ids = [i for i in dict.fromkeys(body.ids) if 0 < i < 2**32][:THUMBNAILS_PER_REQUEST]
    rows = db.exec(select(Photo).where(Photo.id.in_(ids), Photo.owner_email == user["email"])).all()
    by_id = {p.id: p for p in rows}
    base = get_base("external")
    _THUMB_DIR.mkdir(parents=True, exist_ok=True)

    async def thumbnail(photo: Photo) -> bytes:
        try:
            file_path = resolve_path(base, photo.path)
            source = await media.ensure_video_poster(file_path) if media.is_video(file_path) else file_path
            cache_path = _thumb_cache_path(source, BULK_THUMB_SIZE)
            await _ensure_thumbnail(source, cache_path, BULK_THUMB_SIZE)
            return await run_in_threadpool(cache_path.read_bytes)
        except Exception:
            return b""

    datas = await asyncio.gather(*(thumbnail(by_id[i]) if i in by_id else asyncio.sleep(0, b"") for i in ids))
    out = bytearray()
    for photo_id, data in zip(ids, datas):
        out += photo_id.to_bytes(4, "big") + len(data).to_bytes(4, "big") + data
    return Response(content=bytes(out), media_type="application/octet-stream", headers={"Cache-Control": "no-store"})


@router.get("")
async def list_photos(
    request: Request,
    filter: str = Query(default="all"),
    from_date: Optional[str] = Query(default=None),
    to_date: Optional[str] = Query(default=None),
    cursor: Optional[str] = Query(default=None),
    limit: int = Query(default=100),
    album: Optional[int] = Query(default=None),
    db: Session = Depends(get_session),
):
    from app.routes.albums import favorites_album, library_excluded, own_album

    user = await get_current_user(request)
    limit = max(1, min(limit, 200))

    stmt = select(Photo).where(Photo.owner_email == user["email"])
    if album is not None:
        own_album(db, album, user["email"])
        stmt = stmt.where(Photo.id.in_(select(AlbumPhoto.photo_id).where(AlbumPhoto.album_id == album)))
    else:
        # Photos in an album that keeps them out of the library are only seen inside it.
        stmt = stmt.where(Photo.id.not_in(library_excluded(user["email"])))

    if filter == "screenshots":
        stmt = stmt.where(Photo.is_screenshot == True)  # noqa: E712
    elif filter == "camera":
        stmt = stmt.where(Photo.is_camera_original == True)  # noqa: E712
    elif filter == "shared":
        stmt = stmt.where(Photo.source_type == "cloud_shared")
    elif filter != "all":
        raise HTTPException(400, "Invalid filter")

    if from_date:
        parsed = _parse_iso(from_date)
        if parsed is None:
            raise HTTPException(400, "Invalid from_date")
        stmt = stmt.where(Photo.taken_at >= parsed)
    if to_date:
        parsed = _parse_iso(to_date)
        if parsed is None:
            raise HTTPException(400, "Invalid to_date")
        stmt = stmt.where(Photo.taken_at <= parsed)

    if cursor:
        try:
            taken_at_str, id_str = cursor.rsplit("|", 1)
            cursor_id = int(id_str)
        except ValueError:
            raise HTTPException(400, "Invalid cursor")
        if taken_at_str:
            # The cursor's "+00:00" offset reaches us as " 00:00" when a client leaves "+" unescaped
            # in the query string (form-decoding turns it into a space). Restore it rather than
            # rejecting the cursor, which would silently cut every listing off after page one.
            cursor_taken_at = _parse_iso(taken_at_str.replace(" ", "+"))
            if cursor_taken_at is None:
                raise HTTPException(400, "Invalid cursor")
            stmt = stmt.where(
                or_(
                    Photo.taken_at < cursor_taken_at,
                    and_(Photo.taken_at == cursor_taken_at, Photo.id < cursor_id),
                    # NULLs sort last under DESC, so they come after every dated row.
                    Photo.taken_at.is_(None),
                )
            )
        else:
            stmt = stmt.where(Photo.taken_at.is_(None), Photo.id < cursor_id)

    stmt = stmt.order_by(Photo.taken_at.desc(), Photo.id.desc()).limit(limit + 1)
    rows = db.exec(stmt).all()

    has_more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = None
    if has_more and rows:
        last = rows[-1]
        next_cursor = f"{last.taken_at.isoformat() if last.taken_at else ''}|{last.id}"

    # The page's thumbnails and viewer versions start being made now, one at a time in the
    # background, so the web gallery's tiles and photos come up at once like a share page's.
    from app.routes.files import STORE_THUMB_SIZES
    base = get_base("external")
    files = []
    for p in rows:
        try:
            file_path = resolve_path(base, p.path)
        except HTTPException:
            continue
        if media.is_image(file_path) or media.is_video(file_path):
            files.append(file_path)
    # Thumbnails only: a page is 200 photos, and their viewer versions are made when one is
    # opened (with its neighbours), not all at once ahead of time.
    media.warm_up(files, STORE_THUMB_SIZES, key=("photos", user["email"], cursor or ""), previews=False)

    # Which of them are favourites, so the gallery can show the heart without asking per photo.
    favorites = favorites_album(db, user["email"])
    favorite_ids = set(db.exec(
        select(AlbumPhoto.photo_id).where(AlbumPhoto.album_id == favorites.id, AlbumPhoto.photo_id.in_([p.id for p in rows]))
    ).all()) if rows else set()

    return {
        "items": [{**_serialize(p), "favorite": p.id in favorite_ids} for p in rows],
        "next_cursor": next_cursor,
        "favorites_album": favorites.id,
    }


@router.get("/index")
async def photo_index(
    request: Request,
    filter: str = Query(default="all"),
    album: Optional[int] = Query(default=None),
    db: Session = Depends(get_session),
):
    """Every photo of the section in one go, newest first, as compact rows for the web gallery:
    [id, checksum, path, taken_at (ms since epoch or null), mime_type, favourite 0/1]. Knowing the
    whole library up front lets the grid lay itself out once, like the app's photo index, instead
    of growing 200 photos at a time."""
    from app.routes.albums import favorites_album, library_excluded, own_album

    user = await get_current_user(request)
    stmt = select(Photo.id, Photo.checksum, Photo.path, Photo.taken_at, Photo.mime_type).where(
        Photo.owner_email == user["email"]
    )
    if album is not None:
        own_album(db, album, user["email"])
        stmt = stmt.where(Photo.id.in_(select(AlbumPhoto.photo_id).where(AlbumPhoto.album_id == album)))
    else:
        # Photos in an album that keeps them out of the library are only seen inside it.
        stmt = stmt.where(Photo.id.not_in(library_excluded(user["email"])))
    if filter == "screenshots":
        stmt = stmt.where(Photo.is_screenshot == True)  # noqa: E712
    elif filter == "camera":
        stmt = stmt.where(Photo.is_camera_original == True)  # noqa: E712
    elif filter == "shared":
        stmt = stmt.where(Photo.source_type == "cloud_shared")
    elif filter != "all":
        raise HTTPException(400, "Invalid filter")
    rows = db.exec(stmt.order_by(Photo.taken_at.desc(), Photo.id.desc())).all()

    favorites = favorites_album(db, user["email"])
    favorite_ids = set(db.exec(select(AlbumPhoto.photo_id).where(AlbumPhoto.album_id == favorites.id)).all())

    def millis(dt):
        if dt is None:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1000)

    return {
        "favorites_album": favorites.id,
        "items": [
            [r.id, r.checksum, r.path, millis(r.taken_at), r.mime_type, 1 if r.id in favorite_ids else 0]
            for r in rows
        ],
    }


@router.get("/{photo_id}")
async def get_photo(
    photo_id: int,
    request: Request,
    db: Session = Depends(get_session),
):
    user = await get_current_user(request)
    photo = db.get(Photo, photo_id)
    if not photo or photo.owner_email != user["email"]:
        raise HTTPException(404, "Photo not found")
    return _serialize(photo)


# Names and month folders follow the time the photo was taken where it was taken (dates are
# stored in UTC); a server elsewhere can change it with PHOTO_TIMEZONE.
PHOTO_TZ = ZoneInfo(os.getenv("PHOTO_TIMEZONE", "Europe/Madrid"))


def _local(taken_at: Optional[datetime]) -> datetime:
    date = taken_at or datetime.now(timezone.utc)
    if date.tzinfo is None:
        date = date.replace(tzinfo=timezone.utc)
    return date.astimezone(PHOTO_TZ)


def _canonical_relative_path(owner_email: str, taken_at: Optional[datetime], photo_id: int, ext: str) -> str:
    """photos/<email>/2024/02/ID123_20240229_1755.heic: its id, then the date and time it was
    taken, so the files read in order and say what they are (they used to be named by checksum)."""
    date = _local(taken_at)
    return f"photos/{owner_email}/{date.year}/{date.month:02d}/ID{photo_id}_{date:%Y%m%d_%H%M}{ext.lower()}"


def _give_readable_name(photo: Photo, base: Path) -> bool:
    """Moves a photo's file to its canonical name, carrying its thumbnails and previews along so
    they don't have to be made again. False if the file isn't there to move."""
    src = resolve_path(base, photo.path)
    canonical = _canonical_relative_path(photo.owner_email, photo.taken_at, photo.id, Path(photo.path).suffix or ".jpg")
    if photo.path == canonical:
        return True
    if not src.exists():
        return False
    dest = resolve_path(base, canonical)
    if dest.exists() and dest.resolve() != src.resolve():
        raise RuntimeError(f"{canonical} is already taken")
    mtime = int(src.stat().st_mtime)
    dest.parent.mkdir(parents=True, exist_ok=True)
    src.rename(dest)
    media.move_caches(src, dest, mtime)
    photo.path = canonical
    return True


def rename_photos_to_readable_names() -> int:
    """Gives every backed-up photo still named by checksum its readable name. Runs at startup;
    a photo whose file is missing is left alone (the admin's sanitize deals with those)."""
    base = get_base("external")
    renamed = 0
    with Session(engine) as db:
        for photo in db.exec(select(Photo)).all():
            ext = Path(photo.path).suffix or ".jpg"
            if photo.path == _canonical_relative_path(photo.owner_email, photo.taken_at, photo.id, ext):
                continue
            try:
                if _give_readable_name(photo, base):
                    db.add(photo)
                    renamed += 1
                    if renamed % 200 == 0:
                        db.commit()
            except Exception:
                log.exception("Couldn't rename photo %s", photo.id)
        db.commit()
    return renamed


class ImportBody(BaseModel):
    path: str
    location: str = "external"


@router.post("/import")
async def import_folder(request: Request, body: ImportBody, db: Session = Depends(get_session)):
    """Puts the photos and videos of a folder of the user's files (or of the shared folder) into
    their gallery: each one is copied to its place under photos/ — the folder stays as it is —
    with its date from EXIF (photos) or the video's own creation time, else the file's date.
    Ones the gallery already has (same content) are skipped, so it can be run again."""
    user = await get_current_user(request)
    email = user["email"]
    check_access(body.location, body.path, email)
    base = get_base(body.location)
    folder = resolve_path(base, body.path)
    if not folder.is_dir():
        raise HTTPException(404, "Folder not found")

    # A link inside the folder would copy whatever it points to (another user's files, the
    # server's) into the gallery, so only the folder's own files are taken, as the zips do.
    root = folder.resolve()
    files = await run_in_threadpool(lambda: sorted(
        p for p in folder.rglob("*")
        if not p.is_symlink() and p.is_file() and not p.name.startswith(".")
        and p.resolve().is_relative_to(root) and (media.is_image(p) or media.is_video(p))
    ))
    added = skipped = failed = 0
    photos_base = get_base("external")
    for src in files:
        try:
            checksum = await run_in_threadpool(_sha256_file, src)
            if db.exec(select(Photo.id).where(Photo.owner_email == email, Photo.checksum == checksum)).first():
                skipped += 1
                continue
            is_video = media.is_video(src)
            taken_at, width, height = None, None, None
            if is_video:
                taken_at = await _video_created_at(src)
                try:
                    info = await media.video_info(src)
                    width, height = info.get("width") or None, info.get("height") or None
                except Exception:
                    pass
            else:
                taken_at = await run_in_threadpool(_exif_taken_at, src)
                width, height = await run_in_threadpool(_image_size, src)
            if taken_at is None:
                taken_at = datetime.fromtimestamp(src.stat().st_mtime, timezone.utc)
            ext = src.suffix.lower() or (".mov" if is_video else ".jpg")
            # Named by checksum first, like an upload from the app; registered, it gets its
            # readable name.
            rel = f"photos/{email}/{_local(taken_at):%Y/%m}/{checksum}{ext}"
            dest = resolve_path(photos_base, rel)
            await run_in_threadpool(_copy_file, src, dest)
            photo = Photo(
                owner_email=email,
                checksum=checksum,
                path=rel,
                location="external",
                original_filename=src.name,
                file_size=dest.stat().st_size,
                mime_type=guess_media_type(src),
                width=width,
                height=height,
                taken_at=taken_at,
                is_screenshot=False,
                is_camera_original=False,
                source_type="imported",
                status="verified",
                verified_at=datetime.now(timezone.utc),
            )
            db.add(photo)
            db.commit()
            db.refresh(photo)
            if await run_in_threadpool(_give_readable_name, photo, photos_base):
                db.add(photo)
                db.commit()
            added += 1
        except Exception:
            log.exception("Couldn't import %s", src)
            failed += 1
    return {"added": added, "skipped": skipped, "failed": failed}


def _copy_file(src: Path, dest: Path) -> None:
    import shutil
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.importing")
    shutil.copy2(src, tmp)
    tmp.replace(dest)


def _image_size(file_path: Path) -> tuple[Optional[int], Optional[int]]:
    """The size it's seen at (EXIF-turned photos swap width and height)."""
    try:
        from PIL import Image, ImageOps
        with Image.open(file_path) as img:
            width, height = img.size
            if img.getexif().get(0x0112, 1) in (5, 6, 7, 8):
                width, height = height, width
            return width, height
    except Exception:
        return None, None


async def _video_created_at(file_path: Path) -> Optional[datetime]:
    """The creation time a camera writes into a video (QuickTime/MP4 `creation_time`)."""
    if not media.FFPROBE:
        return None
    try:
        import json
        out = await media._run(media.FFPROBE, "-v", "error", "-show_entries", "format_tags=creation_time", "-of", "json", str(file_path))
        raw = (json.loads(out).get("format", {}).get("tags") or {}).get("creation_time")
        if raw:
            return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except Exception:
        pass
    return None


def _exif_taken_at(file_path: Path) -> Optional[datetime]:
    try:
        from PIL import Image
        with Image.open(file_path) as img:
            exif = img.getexif()
            raw = exif.get(0x9003) or exif.get(0x0132)  # DateTimeOriginal, else DateTime
        if raw:
            return datetime.strptime(raw, "%Y:%m:%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except Exception:
        pass
    return None


def _move_file(src: Path, dest: Path, dry_run: bool) -> None:
    if dry_run:
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    src.rename(dest)


def _run_sanitize(base: Path, dry_run: bool, db: Session) -> dict:
    report = {
        "dry_run": dry_run,
        "moved": 0,
        "recovered_orphans": 0,
        "duplicates_removed": 0,
        "removed_missing": 0,
        "errors": [],
    }

    photos = db.exec(select(Photo)).all()
    known_checksums: set[tuple[str, str]] = {(p.owner_email, p.checksum) for p in photos}
    # Tracks the file each (owner, checksum) now lives at, so step 2 can tell a correctly
    # placed registered photo apart from a stray duplicate copy left behind on disk.
    canonical_file_of: dict[tuple[str, str], Path] = {}

    # 1. Move every registered photo to its canonical photos/<email>/YYYY/MM path.
    for photo in photos:
        try:
            ext = Path(photo.path).suffix or ".jpg"
            canonical = _canonical_relative_path(photo.owner_email, photo.taken_at, photo.id, ext)
            key = (photo.owner_email, photo.checksum)
            src = resolve_path(base, photo.path)
            # Checked unconditionally, even when photo.path already equals canonical — files
            # removed directly from disk (outside the app) left their row's path untouched, so a
            # path-equality fast path here would never notice the file was gone, and the row
            # (plus its source_asset_id) would linger forever, permanently blocking a fresh
            # backup/check from ever re-uploading it.
            if not src.exists():
                if not dry_run:
                    for link in db.exec(select(AlbumPhoto).where(AlbumPhoto.photo_id == photo.id)).all():
                        db.delete(link)
                    db.delete(photo)
                    known_checksums.discard(key)
                report["removed_missing"] += 1
                continue
            if photo.path == canonical:
                canonical_file_of[key] = src
                continue
            dest = resolve_path(base, canonical)
            if dest.exists() and dest.resolve() != src.resolve():
                report["errors"].append(f"canonical path already occupied for photo {photo.id}: {canonical}")
                continue
            _move_file(src, dest, dry_run)
            if not dry_run:
                photo.path = canonical
                db.add(photo)
            canonical_file_of[key] = dest if not dry_run else src
            report["moved"] += 1
        except Exception as exc:
            report["errors"].append(f"photo {photo.id}: {exc}")

    if not dry_run:
        db.commit()

    # 2. Walk legacy and current photo trees for files with no matching Photo row. Files already
    # sitting at a known-canonical location were just accounted for in step 1 (either confirmed
    # correctly placed or moved there) — skipping the hash for those turns every run after the
    # first into an incremental one that only reads files it hasn't classified yet, instead of
    # re-hashing the entire library (which is what made a large library's sanitize pass slow
    # enough to blow past the app's HTTP request timeout).
    canonical_paths = {p.resolve() for p in canonical_file_of.values()}
    legacy_roots = sorted((base / "users").glob("*/Photos")) if (base / "users").exists() else []
    current_roots = sorted((base / "photos").glob("*")) if (base / "photos").exists() else []
    for root in legacy_roots + current_roots:
        owner_email = root.parent.name if root.name == "Photos" else root.name
        for file_path in sorted(root.rglob("*")):
            if file_path.is_symlink() or not file_path.is_file() or file_path.name.startswith("."):
                continue
            if file_path.resolve() in canonical_paths:
                continue
            try:
                checksum = _sha256_file(file_path)
                key = (owner_email, checksum)
                if key in known_checksums:
                    canonical = canonical_file_of.get(key)
                    if canonical is None or file_path.resolve() != canonical.resolve():
                        # The registered copy of this photo already lives elsewhere (or this
                        # scan hasn't recorded its canonical location yet, e.g. a leftover
                        # from a previous partial run) — this on-disk copy is a stray duplicate.
                        if not dry_run:
                            file_path.unlink()
                        report["duplicates_removed"] += 1
                    continue

                taken_at = _exif_taken_at(file_path) or datetime.fromtimestamp(
                    file_path.stat().st_mtime, tz=timezone.utc
                )
                if not dry_run:
                    mime_type = guess_media_type(file_path)
                    width = height = None
                    try:
                        from PIL import Image
                        with Image.open(file_path) as img:
                            width, height = img.size
                    except Exception:
                        pass
                    # The row comes first: its id is part of the file's canonical name.
                    photo = Photo(
                        owner_email=owner_email,
                        checksum=checksum,
                        path=file_path.resolve().relative_to(base.resolve()).as_posix(),
                        original_filename=file_path.name,
                        file_size=file_path.stat().st_size,
                        mime_type=mime_type,
                        width=width,
                        height=height,
                        taken_at=taken_at,
                        source_type="recovered_orphan",
                        status="verified",
                        verified_at=datetime.now(timezone.utc),
                    )
                    db.add(photo)
                    db.commit()
                    db.refresh(photo)
                    _give_readable_name(photo, base)
                    db.add(photo)
                    db.commit()
                    dest = resolve_path(base, photo.path)
                    known_checksums.add(key)
                    # Without this, a root scanned later in this same run (e.g. `photos/<email>`
                    # overlapping the directory this file was just moved into) would see the file
                    # again, find no recorded canonical location for it, and delete it as a
                    # supposed stray duplicate of the row we just created.
                    canonical_file_of[key] = dest
                report["recovered_orphans"] += 1
            except Exception as exc:
                report["errors"].append(f"{file_path}: {exc}")

    # 3. Clean up now-empty legacy Photos/<year>/<month> directories (never touch users/<email> itself).
    if not dry_run:
        for root in legacy_roots:
            if not root.exists():
                continue
            for dirpath in sorted(root.rglob("*"), key=lambda p: len(p.parts), reverse=True):
                if dirpath.is_dir():
                    try:
                        dirpath.rmdir()
                    except OSError:
                        pass
            try:
                root.rmdir()
            except OSError:
                pass

    return report


def _run_sanitize_job(base: Path, dry_run: bool) -> dict:
    # Runs on its own session rather than the request-scoped one from `get_session`, since that
    # session's lifetime ends when the HTTP handler returns — which now happens immediately,
    # well before this (possibly many-minutes-long) job finishes.
    with Session(engine) as db:
        return _run_sanitize(base, dry_run, db)


# A full sanitize pass over a large library can take minutes (every not-yet-classified file is
# SHA-256 hashed). Blocking the HTTP request for that long routinely exceeded the app's request
# timeout while the pass kept running server-side regardless, silently mutating the DB in the
# background with no way for the client to know. Sanitize now starts the pass in a background
# task and returns immediately; `_sanitize_lock` stops a second tap from starting a redundant
# concurrent pass, and `/sanitize/status` lets the app poll for the report.
_sanitize_lock = threading.Lock()
_sanitize_state: dict = {"running": False, "last_report": None}


@router.post("/sanitize")
async def sanitize_photos(
    request: Request,
    dry_run: bool = Query(default=True),
):
    user = await get_current_user(request)
    if not user["is_admin"]:
        raise HTTPException(403, "Admin access required")

    if not _sanitize_lock.acquire(blocking=False):
        return {"started": False, "already_running": True}

    _sanitize_state["running"] = True
    base = get_base("external")

    async def runner():
        try:
            report = await run_in_threadpool(_run_sanitize_job, base, dry_run)
            _sanitize_state["last_report"] = report
        finally:
            _sanitize_state["running"] = False
            _sanitize_lock.release()

    asyncio.create_task(runner())
    return {"started": True, "already_running": False}


@router.get("/sanitize/status")
async def sanitize_status(request: Request):
    user = await get_current_user(request)
    if not user["is_admin"]:
        raise HTTPException(403, "Admin access required")
    return _sanitize_state


@router.delete("/{photo_id}")
async def delete_photo(
    photo_id: int,
    request: Request,
    db: Session = Depends(get_session),
):
    user = await get_current_user(request)
    photo = db.get(Photo, photo_id)
    if not photo or photo.owner_email != user["email"]:
        raise HTTPException(404, "Photo not found")

    base = get_base(photo.location)
    file_path = resolve_path(base, photo.path)
    if file_path.exists():
        await run_in_threadpool(file_path.unlink)

    for link in db.exec(select(AlbumPhoto).where(AlbumPhoto.photo_id == photo_id)).all():
        db.delete(link)
    db.delete(photo)
    db.commit()
    return {"deleted": photo_id}
