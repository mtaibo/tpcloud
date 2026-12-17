import mimetypes
import os
from pathlib import Path, PurePosixPath

from fastapi import HTTPException
from fastapi.responses import FileResponse

EXTERNAL_BASE = Path(os.getenv("EXTERNAL_DISK_PATH", "/mnt/external"))

# Where tpcloud is served from; share links are <this>/share/<token>.
PUBLIC_URL = os.getenv("TPCLOUD_URL", "").rstrip("/")

# mimetypes.guess_type() depends on mime.types files that may or may not be present on
# the host/container (e.g. python:3.12-slim has none), so common photo formats like HEIC/HEIF
# - the default capture format on iPhone - can silently fail to resolve there even though they
# resolve fine on a dev machine that happens to have an old Apache mime.types lying around.
# Keep the extensions this app actually needs to recognize as images independent of that.
_IMAGE_EXTENSIONS = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".heic": "image/heic",
    ".heif": "image/heif",
}


def guess_media_type(path: Path) -> str:
    media_type = _IMAGE_EXTENSIONS.get(path.suffix.lower())
    if media_type:
        return media_type
    media_type, _ = mimetypes.guess_type(str(path))
    return media_type or "application/octet-stream"


# Anyone with an editable share link can upload files, and they're served from the same origin as
# everything else, so a file shown in the browser must never run scripts there: the sandbox gives
# it an opaque origin of its own with scripts off. PDFs are left out because browsers refuse to
# show them sandboxed, and their viewer doesn't run page scripts anyway.
_SANDBOX = "sandbox; default-src 'none'; img-src 'self' data: blob:; media-src 'self' blob:; style-src 'unsafe-inline'"


def file_headers(media_type: str) -> dict[str, str]:
    return {} if media_type == "application/pdf" else {"Content-Security-Policy": _SANDBOX}


def inline_response(path: Path, media_type: str, headers: dict[str, str] | None = None) -> FileResponse:
    """A user's file, to be shown in the browser rather than downloaded."""
    return FileResponse(
        path=str(path),
        media_type=media_type,
        filename=path.name,
        content_disposition_type="inline",
        headers={**file_headers(media_type), **(headers or {})},
    )


def get_base(location: str) -> Path:
    # The Pi's own filesystem ("server") used to be browsable here by admins; it no longer is.
    if location == "external":
        return EXTERNAL_BASE
    raise HTTPException(400, "Invalid location. Use 'external'.")


def resolve_path(base: Path, user_path: str) -> Path:
    clean = user_path.lstrip("/")
    root = base.resolve()
    target = (root / clean).resolve() if clean else root
    # A real containment check: comparing the strings let "/disk/shared/a" + "../ab" through,
    # since "/disk/shared/ab" starts with "/disk/shared/a".
    if not target.is_relative_to(root):
        raise HTTPException(400, "Invalid path")
    return target


def allowed_root(base: Path, path: str, email: str, allow_photos: bool = False) -> Path:
    """The authorized subtree root for `path` (shared, users/<email>, or photos/<email>)."""
    clean = path.lstrip("/")
    if not clean:
        raise HTTPException(403, "Access denied")
    parts = PurePosixPath(clean).parts
    if any(p in ("..", ".") for p in parts):
        raise HTTPException(403, "Access denied")
    root = base.resolve()
    first = parts[0]
    if first == "shared":
        return (root / "shared").resolve()
    if first == "users" and len(parts) >= 2 and parts[1] == email:
        return (root / "users" / email).resolve()
    if allow_photos and first == "photos" and len(parts) >= 2 and parts[1] == email:
        return (root / "photos" / email).resolve()
    raise HTTPException(403, "Access denied")


def check_access(location: str, path: str, email: str, allow_photos: bool = False):
    """Everyone, admins included, gets only their own folder and the shared one: neither the
    disk root nor the Pi's own filesystem can be browsed anymore. `photos/<email>` is reachable
    only from the endpoints the Photos section needs (upload, thumbnail, view), never from the
    file browser. Also rejects symlinks that escape the authorized subtree."""
    if location != "external":
        raise HTTPException(403, "Access denied")
    base = get_base(location)
    subtree = allowed_root(base, path, email, allow_photos=allow_photos)
    resolved = resolve_path(base, path)
    if not resolved.is_relative_to(subtree):
        raise HTTPException(403, "Access denied")


def unresolved_leaf(base: Path, user_path: str, allowed_subtree: Path) -> Path:
    """Resolves the parent directory inside `allowed_subtree` without dereferencing the leaf
    itself, so deleting a symlink unlinks the symlink rather than its target."""
    clean = user_path.lstrip("/")
    if not clean:
        raise HTTPException(400, "Invalid path")
    parts = PurePosixPath(clean).parts
    if any(p in ("..", ".") for p in parts):
        raise HTTPException(403, "Access denied")
    parent = (base.resolve() / PurePosixPath(*parts[:-1])).resolve() if len(parts) > 1 else base.resolve()
    if not parent.is_relative_to(allowed_subtree):
        raise HTTPException(403, "Access denied")
    return parent / parts[-1]


def safe_content_disposition(filename: str) -> str:
    """RFC-5987 safe attachment header (prevents header parameter injection and Unicode 500s)."""
    from urllib.parse import quote
    clean = "".join(c for c in filename if ord(c) >= 0x20 and c != "\x7f").strip() or "download"
    ascii_name = "".join(c if (0x20 <= ord(c) < 0x7F and c not in '"\\;') else "_" for c in clean)
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(clean)}"


def protected_root(target: Path, base: Path, email: str) -> bool:
    """Folders that hold other folders' worth of everyone's things: the disk itself, `shared`, `users`,
    `photos`, and the caller's own `users/<email>` and `photos/<email>`. Their contents can be
    changed, never the folders themselves: moving `shared` into one's own folder would take
    everybody's shared files, renaming `users/<me>` could take a future account's place."""
    root = base.resolve()
    target = target.resolve()
    return target in {
        root,
        root / "shared",
        root / "users",
        root / "photos",
        root / "users" / email,
        root / "photos" / email,
    }


def list_directory_entries(dir_path: Path) -> list[dict]:
    try:
        items = sorted(dir_path.iterdir(), key=lambda x: (x.is_file(), x.name.lower()))
    except PermissionError:
        raise HTTPException(403, "Permission denied")
    entries = []
    for item in items:
        if item.name.startswith('.'):
            continue
        try:
            stat = item.stat()
            entries.append({
                "name": item.name,
                "type": "file" if item.is_file() else "directory",
                "size": stat.st_size if item.is_file() else None,
                "modified": stat.st_mtime,
            })
        except (PermissionError, OSError):
            continue
    return entries
