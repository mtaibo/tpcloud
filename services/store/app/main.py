import asyncio
import logging
import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from urllib.parse import urlsplit

from app import access_log, body_limit, media
from app.database import init_db
from app.routes.files import keep_pending_uploads_clean, router as files_router
from app.routes.admin import router as admin_router
from app.routes.shares import router as shares_router
from app.routes.share_access import router as share_access_router
from app.routes.open import router as open_router
from app.routes.compression import router as compression_router
from app.routes.backup import router as backup_router
from app.routes.photos import router as photos_router
from app.routes.albums import router as albums_router
from app.routes.favorites import router as favorites_router


def _move_old_cache() -> None:
    try:
        media.move_old_cache()
    except Exception:
        logging.getLogger(__name__).exception("Couldn't move the old previews; trying again at the next start")


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        from pillow_heif import register_heif_opener
        register_heif_opener()
    except Exception:
        pass

    external_base = Path(os.getenv("EXTERNAL_DISK_PATH", "/mnt/external"))
    try:
        (external_base / "shared").mkdir(parents=True, exist_ok=True)
        (external_base / "users").mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    init_db()
    # In a thread of its own: it can take minutes, and stopping the service doesn't wait for it.
    threading.Thread(target=_move_old_cache, name="move-old-cache", daemon=True).start()
    # The gallery's thumbnails are made ahead of time in the background (see media.py).
    thumbnails = asyncio.create_task(media.keep_photo_thumbnails())
    # Uploads that will never finish (late duplicate chunks, abandoned ones) are cleared out.
    pending_cleanup = asyncio.create_task(keep_pending_uploads_clean())
    yield
    thumbnails.cancel()
    pending_cleanup.cancel()


access_log.install()
app = FastAPI(title="TPStore API", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
# Bodies read whole before any check (a link's password, every JSON one): 1 MB at most. Files come
# as multipart (spooled to disk) or as upload chunks streamed once the caller is known.
app.add_middleware(
    body_limit.BodyLimit, limit=1024 * 1024,
    applies=lambda scope: not scope["path"].endswith("/upload-chunk")
    and not dict(scope.get("headers") or []).get(b"content-type", b"").lower().startswith(b"multipart/"),
)

_UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _allowed_origin(request: Request, origin: str) -> bool:
    """Accepts the request's own Host origin (including local/tailscale addresses) or TPCLOUD_URL."""
    origin = origin.rstrip("/").lower()
    allowed: set[str] = set()
    public = os.getenv("TPCLOUD_URL", "").strip()
    if public:
        p = urlsplit(public)
        if p.scheme and p.netloc:
            allowed.add(f"{p.scheme}://{p.netloc}".lower())
    host = (request.headers.get("host") or "").strip().lower()
    if host:
        allowed.add(f"https://{host}")
        allowed.add(f"http://{host}")
    return origin in allowed


@app.middleware("http")
async def refuse_cross_site_writes(request: Request, call_next):
    """Defense-in-depth CSRF protection matching auth's middleware: blocks cross-site and
    same-site-subdomain state-changing browser requests even if `Sec-Fetch-Site` is omitted."""
    if request.method in _UNSAFE_METHODS:
        origin = request.headers.get("origin")
        if origin is not None:
            if not _allowed_origin(request, origin):
                return JSONResponse({"detail": "Cross-site request refused"}, status_code=403)
        elif request.headers.get("sec-fetch-site", "").lower() in ("cross-site", "same-site"):
            return JSONResponse({"detail": "Cross-site request refused"}, status_code=403)
    return await call_next(request)

app.include_router(files_router)
app.include_router(admin_router)
app.include_router(shares_router)
app.include_router(share_access_router)
app.include_router(open_router)
app.include_router(compression_router)
app.include_router(backup_router)
app.include_router(photos_router)
app.include_router(albums_router)
app.include_router(favorites_router)
