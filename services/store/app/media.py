"""Light versions of photos and videos for share pages, the store and the gallery, built once
and kept in CACHE_DIR/media (on the files disk; DATA_DIR/media when there is none).

Phone media is far too heavy to show as-is to someone opening a share link: an iPhone video is
4K 60 fps HEVC 10-bit HDR at 80-100 Mbit/s, which no connection streams smoothly from a home
uplink and most browsers outside Apple's can't even decode, and a HEIC photo doesn't open at all
in Chrome. So each one gets:

- a poster frame (videos), which square thumbnails are cut from instead of loading the video;
- a 2048 px JPEG (photos), for the viewer;
- a 720p H.264 SDR MP4 with faststart (videos), about 30x smaller than the original.

Thumbnails, posters and photo previews take a second and are made on request. Video previews
take about 6x the clip's length on the Pi, so they're made one at a time in the background,
queued when a share folder is listed; until one is ready the original is served instead.
Downloads always get the untouched original.
"""

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import time
from pathlib import Path

from fastapi import HTTPException
from fastapi.concurrency import run_in_threadpool

from app.database import DATA_DIR

log = logging.getLogger(__name__)

# Previews take gigabytes, so the native server keeps them on the files disk instead of the system's
# (often an SD card). Up to 0.11.4 they were in DATA_DIR/media: move_old_cache() brings them over.
OLD_MEDIA_DIR = DATA_DIR / "media"


def _media_dir() -> Path:
    cache = os.getenv("CACHE_DIR", "")
    if not cache:
        return OLD_MEDIA_DIR
    try:
        # Everyone's photos are in here: for Store's eyes only, as in DATA_DIR.
        Path(cache).mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(cache, 0o700)
        folder = Path(cache) / "media"
        folder.mkdir(exist_ok=True)
        with tempfile.TemporaryFile(dir=folder):
            pass
        return folder
    except OSError as error:
        log.warning("Can't keep previews in %s (%s): using %s", cache, error, OLD_MEDIA_DIR)
        return OLD_MEDIA_DIR


MEDIA_DIR = _media_dir()

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tiff", ".heic", ".heif"}
VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm"}

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")

PREVIEW_IMAGE_SIZE = 2048
POSTER_SIZE = 1280

# Posters and photo previews someone is waiting for: a couple at a time, so a burst of requests
# from a gallery can't take every core away from the API.
_image_sem = asyncio.Semaphore(2)
# Warming a folder up goes one file at a time and at low priority, behind those requests: it
# used to start all of a folder's files at once, which kept the Pi's cores busy for minutes and
# left a visitor's own photo waiting behind the whole folder.
_warm_lane = asyncio.Semaphore(1)
_warming: set[Path] = set()
_in_flight: dict[str, asyncio.Future] = {}

_video_queue: list[Path] = []
_video_queued: set[str] = set()
_video_wakeup: asyncio.Event | None = None
_video_worker: asyncio.Task | None = None
_background: set[asyncio.Task] = set()

# Tone-maps HLG/PQ (what iPhones record) down to SDR, after scaling so the float maths runs on
# 720p rather than 4K. Without it HDR clips come out grey and washed out.
_TONEMAP = (
    "zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,"
    "tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv"
)
_HDR_TRANSFERS = {"arib-std-b67", "smpte2084"}


def is_image(path: Path) -> bool:
    return path.suffix.lower() in IMAGE_EXTS


def thumb_size(size: int) -> int:
    """A thumbnail's size, rounded up to a step of 80 px between 80 and 400: each size asked is a
    file kept on disk, so a page (or anyone with a link) can't ask for hundreds of them per picture."""
    return min(400, max(80, -(-size // 80) * 80))


def is_video(path: Path) -> bool:
    return path.suffix.lower() in VIDEO_EXTS


# Cache names hash a file's path. They hash it as it was seen in the Docker container, whose two
# roots never moved (the files at /mnt/external, Store's data at /app/data), wherever those really
# are: the native install has them at /mnt/storage and /var/lib/tpcloud/data/store, and keying
# by the real path there made every thumbnail and preview of a library that moved over count as
# missing, so the Pi spent hours making them all again.
_KEY_ROOTS = []
for _real, _keyed in (
    (Path(os.getenv("EXTERNAL_DISK_PATH", "/mnt/external")), "/mnt/external"),
    (DATA_DIR, "/app/data"),
    (MEDIA_DIR, "/app/data/media"),  # thumbnails of videos are keyed by their poster's path
):
    for _root in dict.fromkeys((_real, _real.resolve())):
        _KEY_ROOTS.append((_root, _keyed))
_KEY_ROOTS.sort(key=lambda r: len(r[0].parts), reverse=True)  # a root inside the other wins


def cache_key_path(path: Path) -> str:
    """`path` under the roots the cache has always been keyed by (see above)."""
    for root, keyed in _KEY_ROOTS:
        try:
            rel = path.relative_to(root)
        except ValueError:
            continue
        return f"{keyed}/{rel}" if rel.parts else keyed
    return str(path)


def _cache_path(file_path: Path, kind: str, ext: str) -> Path:
    mtime = int(file_path.stat().st_mtime)
    key = hashlib.sha256(f"{cache_key_path(file_path)}|{mtime}|{kind}".encode()).hexdigest()[:24]
    path = MEDIA_DIR / f"{key}.{ext}"
    if MEDIA_DIR != OLD_MEDIA_DIR and not path.exists():
        old = OLD_MEDIA_DIR / path.name
        if old.exists():  # not moved yet
            return old
    return path


def move_old_cache(grace: float = 60) -> None:
    """Moves the previews made before CACHE_DIR to it. Everything is copied first (with its mtime,
    which thumbnails of posters are keyed by) and only then deleted, after a moment, so a request
    that already chose the old file still finds it. Stopped halfway, it goes on at the next start."""
    if MEDIA_DIR == OLD_MEDIA_DIR or not OLD_MEDIA_DIR.is_dir():
        return
    files = [f for f in OLD_MEDIA_DIR.iterdir() if f.is_file() and not f.is_symlink()]
    pending = [f for f in files if ".tmp" not in f.name and not (MEDIA_DIR / f.name).exists()]
    size = sum(f.stat().st_size for f in pending)
    if shutil.disk_usage(MEDIA_DIR).free < size + 2 * 1024**3:
        log.warning("Not enough room in %s for the old previews (%d MB): left in %s", MEDIA_DIR, size >> 20, OLD_MEDIA_DIR)
        return
    if files:
        log.warning("Moving %d previews (%d MB) to %s", len(pending), size >> 20, MEDIA_DIR)
    for old in pending:
        tmp = MEDIA_DIR / f"{old.name}.moving"
        shutil.copy2(old, tmp)
        tmp.replace(MEDIA_DIR / old.name)
    if files:
        time.sleep(grace)
    for old in files:
        old.unlink(missing_ok=True)
    try:
        OLD_MEDIA_DIR.rmdir()
    except OSError:
        pass
    if files:
        log.warning("Previews moved to %s", MEDIA_DIR)


async def _once(target: Path, build) -> Path:
    """Builds `target` with `build()` unless it exists, sharing a build already running for it."""
    if target.exists():
        return target
    key = str(target)
    if key in _in_flight:
        await _in_flight[key]
        return target
    future = asyncio.get_running_loop().create_future()
    _in_flight[key] = future
    try:
        MEDIA_DIR.mkdir(parents=True, exist_ok=True)
        await build()
        future.set_result(None)
    except Exception as error:
        future.set_exception(error)
        future.exception()  # marks it retrieved when nobody else was waiting on it
        raise
    finally:
        _in_flight.pop(key, None)
    return target


def _assert_not_playlist(file_path: Path) -> None:
    """Refuses playlist/concat manifests disguised with a video extension (e.g. .mp4 containing
    #EXTM3U or ffconcat), which would otherwise make FFmpeg read arbitrary local files."""
    try:
        head = file_path.read_bytes()[:64].lstrip()
    except OSError:
        return
    if head.startswith((b"#EXTM3U", b"ffconcat", b"<?xml", b"<MPD", b"<smil")):
        raise RuntimeError("Unsupported media container")


async def _run(*args: str, timeout: float = 120.0) -> bytes:
    process = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        raise RuntimeError(f"{Path(args[0]).name} timed out after {timeout:.0f}s")
    if process.returncode != 0:
        raise RuntimeError(f"{Path(args[0]).name} failed: {stderr.decode(errors='replace')[-500:]}")
    return stdout


# ── Video info ────────────────────────────────────────────────────────────────

async def video_info(file_path: Path) -> dict:
    """Duration, display size and whether it's HDR, from ffprobe; cached next to the poster."""
    _assert_not_playlist(file_path)
    info_path = _cache_path(file_path, "info", "json")

    async def build():
        out = await _run(
            FFPROBE, "-protocol_whitelist", "file", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=width,height,color_transfer:stream_side_data=rotation:format=duration",
            "-of", "json", str(file_path),
            timeout=30.0,
        )
        data = json.loads(out)
        stream = (data.get("streams") or [{}])[0]
        width, height = stream.get("width") or 0, stream.get("height") or 0
        rotation = next((int(s.get("rotation", 0)) for s in stream.get("side_data_list", []) if "rotation" in s), 0)
        if abs(rotation) % 180 == 90:
            width, height = height, width
        info = {
            "duration": float(data.get("format", {}).get("duration") or 0),
            "width": width,
            "height": height,
            "hdr": stream.get("color_transfer") in _HDR_TRANSFERS,
        }
        tmp = info_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(info))
        tmp.replace(info_path)

    await _once(info_path, build)
    return json.loads(info_path.read_text())


def cached_video_info(file_path: Path) -> dict | None:
    """The info if it's been worked out already, without probing (for listings)."""
    try:
        return json.loads(_cache_path(file_path, "info", "json").read_text())
    except (OSError, ValueError):
        return None


# ── Posters and photo previews ────────────────────────────────────────────────

async def ensure_video_poster(file_path: Path, background: bool = False) -> Path:
    if not FFMPEG:
        raise RuntimeError("ffmpeg isn't installed")
    poster = _cache_path(file_path, f"poster{POSTER_SIZE}", "jpg")

    async def build():
        info = await video_info(file_path)
        # A second in skips the black first frame many clips start with; short ones use their middle.
        at = min(1.0, info["duration"] / 2) if info["duration"] else 0
        scale = f"scale=w={POSTER_SIZE}:h={POSTER_SIZE}:force_original_aspect_ratio=decrease"
        vf = f"{scale},{_TONEMAP},format=yuvj420p" if info["hdr"] else f"{scale},format=yuvj420p"
        tmp = poster.with_suffix(".tmp.jpg")
        nice = ["nice", "-n", "10"] if background else []
        async with _warm_lane if background else _image_sem:
            await _run(*nice, FFMPEG, "-protocol_whitelist", "file", "-v", "error", "-threads", "2", "-ss", f"{at:.2f}", "-i", str(file_path),
                       "-frames:v", "1", "-vf", vf, "-q:v", "3", "-y", str(tmp), timeout=60.0)
        tmp.replace(poster)

    return await _once(poster, build)


def _build_image_preview(file_path: Path, target: Path) -> None:
    from PIL import Image, ImageOps
    with Image.open(file_path) as img:
        img.draft("RGB", (PREVIEW_IMAGE_SIZE, PREVIEW_IMAGE_SIZE))  # JPEGs decode at a reduced scale
        img = ImageOps.exif_transpose(img).convert("RGB")
        img.thumbnail((PREVIEW_IMAGE_SIZE, PREVIEW_IMAGE_SIZE), Image.LANCZOS)
        tmp = target.with_suffix(".tmp.jpg")
        img.save(str(tmp), format="JPEG", quality=82, optimize=True, progressive=True)
        tmp.replace(target)


async def ensure_image_preview(file_path: Path, background: bool = False) -> Path:
    target = _cache_path(file_path, f"preview{PREVIEW_IMAGE_SIZE}", "jpg")

    async def build():
        async with _warm_lane if background else _image_sem:
            await run_in_threadpool(_build_image_preview, file_path, target)

    return await _once(target, build)


# ── Frames, for an AI to watch a video ────────────────────────────────────────

MAX_FRAMES = 30
_SHOWINFO_TIME = re.compile(r"pts_time:\s*(-?[\d.]+)")


async def _frame_rate(file_path: Path) -> float:
    _assert_not_playlist(file_path)
    out = await _run(FFPROBE, "-protocol_whitelist", "file", "-v", "error", "-select_streams", "v:0",
                     "-show_entries", "stream=avg_frame_rate,r_frame_rate", "-of", "json", str(file_path), timeout=30.0)
    stream = (json.loads(out).get("streams") or [{}])[0]
    for key in ("avg_frame_rate", "r_frame_rate"):
        num, _, den = str(stream.get(key) or "0/0").partition("/")
        try:
            rate = float(num) / float(den or 1)
        except (ValueError, ZeroDivisionError):
            continue
        if rate > 0:
            return rate
    return 0.0


async def video_frames(file_path: Path, start: float = 0, end: float | None = None,
                       count: int = 8, size: int = 768) -> dict:
    """`count` frames from `start` to `end` (seconds, both included), as JPEGs whose long side
    is `size`, each with the time it really shows, plus the clip's duration, frame rate and size.

    A long span (an overview) seeks to each time on its own, so a three-minute clip isn't
    decoded whole; a short one (an animation, frame by frame) is decoded once from `start` and
    the frames picked as they go by, which is faster and gives each frame's exact time. Seeking
    is accurate either way: a frame is the first one at or after its time."""
    if not FFMPEG or not FFPROBE:
        raise RuntimeError("ffmpeg isn't installed")
    info = await video_info(file_path)
    fps = await _frame_rate(file_path)
    duration = info["duration"]
    count = max(1, min(int(count), MAX_FRAMES))
    size = max(160, min(int(size), POSTER_SIZE))
    last = max(duration - (1 / fps if fps else 0.05), 0) if duration else 0
    start = min(max(float(start), 0), last)
    end = last if end is None else min(max(float(end), start), last)
    span = end - start
    if span <= 0:
        count = 1
    scale = f"scale=w={size}:h={size}:force_original_aspect_ratio=decrease"
    out_vf = f"{scale},{_TONEMAP},format=yuvj420p" if info["hdr"] else f"{scale},format=yuvj420p"

    frames: list[dict] = []
    with tempfile.TemporaryDirectory(dir=MEDIA_DIR if MEDIA_DIR.exists() else None) as tmp:
        folder = Path(tmp)
        async with _image_sem:
            if count > 1 and span <= count * 1.0:
                # One pass: the first frame of each `step` slice from `start` on (every frame
                # when the slices are shorter than a frame).
                step = span / (count - 1)
                pick = f"select='isnan(prev_selected_t)+gt(floor((t+0.0005)/{step:.6f}),floor((prev_selected_t+0.0005)/{step:.6f}))'"
                process = await asyncio.create_subprocess_exec(
                    FFMPEG, "-protocol_whitelist", "file", "-v", "info", "-nostats", "-threads", "2", "-ss", f"{start:.4f}", "-i", str(file_path),
                    "-t", f"{span + step / 2 + (1 / fps if fps else 0.05):.4f}", "-map", "0:v:0",
                    "-vf", f"{pick},showinfo,{out_vf}", "-fps_mode", "passthrough", "-frames:v", str(count),
                    "-q:v", "4", "-y", str(folder / "%03d.jpg"),
                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
                )
                try:
                    _, stderr = await asyncio.wait_for(process.communicate(), timeout=60.0)
                except asyncio.TimeoutError:
                    process.kill()
                    await process.wait()
                    raise RuntimeError("ffmpeg timed out")
                if process.returncode != 0:
                    raise RuntimeError(f"ffmpeg failed: {stderr.decode(errors='replace')[-500:]}")
                times = []
                for line in stderr.decode(errors="replace").splitlines():
                    found = _SHOWINFO_TIME.search(line) if "showinfo" in line else None
                    if found:
                        times.append(float(found.group(1)))
                for i, jpg in enumerate(sorted(folder.glob("*.jpg"))):
                    rel = times[i] if i < len(times) else i * step
                    if (rel + 0.0005) // step > count - 1:
                        break  # past `end`: decoding ran on a little to catch the last frame
                    frames.append({"time": round(start + rel, 3), "jpeg": jpg.read_bytes()})
            else:
                times = [start + i * span / (count - 1) for i in range(count)] if count > 1 else [start]
                for i, at in enumerate(times):
                    jpg = folder / f"{i:03d}.jpg"
                    await _run(FFMPEG, "-protocol_whitelist", "file", "-v", "error", "-threads", "2", "-ss", f"{at:.4f}", "-i", str(file_path),
                               "-map", "0:v:0", "-frames:v", "1", "-vf", out_vf, "-q:v", "4", "-y", str(jpg), timeout=60.0)
                    if jpg.exists():
                        frames.append({"time": round(at, 3), "jpeg": jpg.read_bytes()})
    return {"duration": duration, "fps": round(fps, 3), "width": info["width"], "height": info["height"],
            "frames": frames}


# ── Video previews ────────────────────────────────────────────────────────────

def video_preview_path(file_path: Path) -> Path:
    return _cache_path(file_path, "preview720", "mp4")


def ready_video_preview(file_path: Path) -> Path | None:
    path = video_preview_path(file_path)
    return path if path.exists() else None


def queue_video_preview(file_path: Path, first: bool = False) -> None:
    """Queues the 720p version; `first` moves it to the front (someone is waiting to watch it)."""
    global _video_worker, _video_wakeup
    if not FFMPEG or video_preview_path(file_path).exists():
        return
    key = str(file_path)
    if key in _video_queued:
        if first and file_path in _video_queue:
            _video_queue.remove(file_path)
            _video_queue.insert(0, file_path)
        return
    _video_queued.add(key)
    if first:
        _video_queue.insert(0, file_path)
    else:
        _video_queue.append(file_path)
    if _video_wakeup is None:
        _video_wakeup = asyncio.Event()
    if _video_worker is None or _video_worker.done():
        _video_worker = asyncio.get_running_loop().create_task(_video_loop())
    _video_wakeup.set()


async def _video_loop() -> None:
    while True:
        if not _video_queue:
            _video_wakeup.clear()
            await _video_wakeup.wait()
            continue
        file_path = _video_queue.pop(0)
        try:
            if file_path.exists():
                await _transcode(file_path)
        except Exception:
            log.exception("Couldn't make a preview of %s", file_path)
        finally:
            _video_queued.discard(str(file_path))


async def _transcode(file_path: Path) -> None:
    target = video_preview_path(file_path)
    if target.exists():
        return
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    info = await video_info(file_path)
    scale = "fps=30,scale=w=1280:h=1280:force_original_aspect_ratio=decrease:force_divisible_by=2"
    vf = f"{scale},{_TONEMAP},format=yuv420p" if info["hdr"] else f"{scale},format=yuv420p"
    tmp = target.with_suffix(".tmp.mp4")
    # Lowest priority and three of the four cores, so the API and everything else on the Pi stay
    # responsive while a batch of clips is converted.
    await _run(
        "nice", "-n", "19", FFMPEG, "-protocol_whitelist", "file", "-v", "error", "-threads", "3", "-i", str(file_path),
        "-map", "0:v:0", "-map", "0:a:0?", "-vf", vf,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-threads", "3",
        "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", "-y", str(tmp),
        timeout=900.0,
    )
    tmp.replace(target)


# ── Warming up a folder ───────────────────────────────────────────────────────

def warm_up(files: list[Path], thumbnail_sizes: list[int], key=None, previews: bool = True) -> None:
    """Starts making everything a page will ask for (a share or store folder, a page of the
    gallery), so it's ready by the time it does. The same folder or page already warming up
    isn't started again when it's opened twice."""
    if not files:
        return
    key = key or files[0].parent
    if key in _warming:
        return
    _warming.add(key)
    task = asyncio.get_running_loop().create_task(_warm_up(files, thumbnail_sizes, previews))
    _background.add(task)
    task.add_done_callback(lambda t: (_background.discard(t), _warming.discard(key)))


async def _warm_up(files: list[Path], thumbnail_sizes: list[int], previews: bool = True) -> None:
    from app.routes.files import _thumb_cache_path, _ensure_thumbnail, _THUMB_DIR
    _THUMB_DIR.mkdir(parents=True, exist_ok=True)

    # In page order, one file at a time: every thumbnail first (what the page shows straight
    # away), then the photos' viewer versions. Videos join the transcode queue as they go.
    for file_path in files:
        try:
            if is_video(file_path) and FFMPEG:
                poster = await ensure_video_poster(file_path, background=True)
                for size in thumbnail_sizes:
                    async with _warm_lane:
                        await _ensure_thumbnail(poster, _thumb_cache_path(poster, size), size)
                if previews:
                    queue_video_preview(file_path)
            elif is_image(file_path):
                for size in thumbnail_sizes:
                    async with _warm_lane:
                        await _ensure_thumbnail(file_path, _thumb_cache_path(file_path, size), size)
        except Exception:
            log.exception("Couldn't prepare %s", file_path)
    for file_path in files:
        if previews and is_image(file_path):
            try:
                await ensure_image_preview(file_path, background=True)
            except Exception:
                log.exception("Couldn't prepare %s", file_path)


# ── Keeping the gallery's thumbnails ready ────────────────────────────────────

async def keep_photo_thumbnails(interval: float = 600) -> None:
    """Makes the thumbnail of every backed-up photo ahead of time, newest first, then checks
    again every few minutes for new ones. A share folder is fast because it's been warmed up by
    the time it's opened; the gallery is the whole library (thousands of photos, 0.3-0.8 s each
    on the Pi), so it's prepared once in the background instead of while someone scrolls."""
    await asyncio.sleep(30)  # let the API finish starting up first
    try:
        from app.routes.photos import rename_photos_to_readable_names
        renamed = await run_in_threadpool(rename_photos_to_readable_names)
        if renamed:
            log.warning("Gave %d photos their readable names", renamed)
    except Exception:
        log.exception("Couldn't rename the photos")
    while True:
        try:
            await _make_missing_photo_thumbnails()
        except Exception:
            log.exception("Couldn't prepare the gallery's thumbnails")
        try:
            await _make_missing_photo_previews()
        except Exception:
            log.exception("Couldn't prepare the gallery's previews")
        await asyncio.sleep(interval)


def _missing_photo_thumbnails(sizes: list[int]) -> list[Path]:
    from sqlmodel import Session, select
    from app.database import engine
    from app.models import Photo
    from app.routes.files import _thumb_cache_path
    from app.utils import get_base, resolve_path

    with Session(engine) as db:
        paths = db.exec(select(Photo.path).order_by(Photo.taken_at.desc(), Photo.id.desc())).all()
    base = get_base("external")
    missing = []
    for rel in paths:
        try:
            # Resolved like the thumbnail endpoint does, since the cache is keyed by the path.
            file_path = resolve_path(base, rel)
            if is_image(file_path):
                if any(not _thumb_cache_path(file_path, s).exists() for s in sizes):
                    missing.append(file_path)
            elif is_video(file_path) and FFMPEG:
                poster = _cache_path(file_path, f"poster{POSTER_SIZE}", "jpg")
                if not poster.exists() or any(not _thumb_cache_path(poster, s).exists() for s in sizes):
                    missing.append(file_path)
        except (OSError, HTTPException):
            continue  # gone from disk
    return missing


# When someone last asked for a thumbnail or preview that wasn't made yet. The backfill stands
# aside while that's recent, so whoever is scrolling gets every core.
_interactive_at = 0.0
BACKFILL_WORKERS = 3


def note_interactive() -> None:
    global _interactive_at
    _interactive_at = asyncio.get_running_loop().time()


async def _wait_for_quiet() -> None:
    loop = asyncio.get_running_loop()
    while loop.time() - _interactive_at < 2:
        await asyncio.sleep(0.5)


async def _make_missing_photo_thumbnails() -> None:
    from app.routes.files import STORE_THUMB_SIZES, _THUMB_DIR, _ensure_thumbnail, _thumb_cache_path

    missing = await run_in_threadpool(_missing_photo_thumbnails, STORE_THUMB_SIZES)
    if not missing:
        return
    log.warning("Preparing %d gallery thumbnails", len(missing))
    _THUMB_DIR.mkdir(parents=True, exist_ok=True)
    queue = list(reversed(missing))  # pop() from the end = newest first

    # A few at a time while nobody is browsing (the Pi has four cores), none while someone is.
    async def worker():
        while queue:
            await _wait_for_quiet()
            if not queue:  # another worker took the last one while this one waited
                break
            file_path = queue.pop()
            try:
                source = await ensure_video_poster(file_path, background=True) if is_video(file_path) else file_path
                for size in STORE_THUMB_SIZES:
                    await _ensure_thumbnail(source, _thumb_cache_path(source, size), size)
            except Exception:
                log.warning("Couldn't make a thumbnail of %s", file_path)

    await asyncio.gather(*(worker() for _ in range(BACKFILL_WORKERS)))


def _missing_photo_previews() -> list[Path]:
    from sqlmodel import Session, select
    from app.database import engine
    from app.models import Photo
    from app.utils import get_base, resolve_path

    with Session(engine) as db:
        paths = db.exec(select(Photo.path).order_by(Photo.taken_at.desc(), Photo.id.desc())).all()
    base = get_base("external")
    missing = []
    for rel in paths:
        try:
            file_path = resolve_path(base, rel)
            if is_image(file_path) and not _cache_path(file_path, f"preview{PREVIEW_IMAGE_SIZE}", "jpg").exists():
                missing.append(file_path)
        except (OSError, HTTPException):
            continue
    return missing


async def _make_missing_photo_previews() -> None:
    """After the thumbnails: the 2048 px preview of every photo, newest first, so opening one in
    the app or the web gallery is a cached file instead of a 0.5-1.5 s build from the original
    (HEIC slowest). ~550 KB each. Same manners as the thumbnails: stands aside while anyone
    is browsing."""
    missing = await run_in_threadpool(_missing_photo_previews)
    if not missing:
        return
    log.warning("Preparing %d gallery previews", len(missing))
    queue = list(reversed(missing))

    async def worker():
        while queue:
            await _wait_for_quiet()
            if not queue:
                break
            file_path = queue.pop()
            target = _cache_path(file_path, f"preview{PREVIEW_IMAGE_SIZE}", "jpg")
            try:
                await _once(target, lambda: run_in_threadpool(_build_image_preview, file_path, target))
            except Exception:
                log.warning("Couldn't make a preview of %s", file_path)

    await asyncio.gather(*(worker() for _ in range(BACKFILL_WORKERS)))


def move_caches(old: Path, new: Path, mtime: int) -> None:
    """Moves the thumbnails, posters and previews made for `old` to the names they'd have for
    `new` (the same file, renamed with its mtime kept), so a rename doesn't mean making them all
    again. Thumbnails of a video hang off its poster, so they follow the poster."""
    from app.routes.files import _THUMB_DIR

    def thumb(path: Path, path_mtime: int, size: int) -> Path:
        return _THUMB_DIR / f"{hashlib.sha256(f'{cache_key_path(path)}|{path_mtime}|{size}'.encode()).hexdigest()[:24]}.jpg"

    def media_file(path: Path, kind: str, ext: str) -> Path:
        return MEDIA_DIR / f"{hashlib.sha256(f'{cache_key_path(path)}|{mtime}|{kind}'.encode()).hexdigest()[:24]}.{ext}"

    def move(a: Path, b: Path) -> bool:
        try:
            a.rename(b)
            return True
        except OSError:
            return False

    for size in range(40, 401):
        move(thumb(old, mtime, size), thumb(new, mtime, size))
    for kind, ext in (("info", "json"), (f"preview{PREVIEW_IMAGE_SIZE}", "jpg"), ("preview720", "mp4")):
        move(media_file(old, kind, ext), media_file(new, kind, ext))
    old_poster = media_file(old, f"poster{POSTER_SIZE}", "jpg")
    new_poster = media_file(new, f"poster{POSTER_SIZE}", "jpg")
    if old_poster.exists():
        poster_mtime = int(old_poster.stat().st_mtime)
        if move(old_poster, new_poster):
            for size in range(40, 401):
                move(thumb(old_poster, poster_mtime, size), thumb(new_poster, poster_mtime, size))


def cache_headers(private: bool) -> dict:
    """For responses whose URL carries the file's version (`v=`), so they never go stale."""
    return {"Cache-Control": f"{'private' if private else 'public'}, max-age=2592000, immutable"}
