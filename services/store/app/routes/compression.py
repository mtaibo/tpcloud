import os
import shutil
import threading
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlmodel import Session, select

from app.auth import get_current_user
from app.database import engine, get_session
from app.models import CompressionJob
from app.utils import check_access, get_base, resolve_path

router = APIRouter(prefix="/api/compression", tags=["compression"])

_executor = ThreadPoolExecutor(max_workers=2)
_cancel_events: dict[str, threading.Event] = {}

MAX_ZIP_MEMBERS = 50_000
ALLOWED_ZIP_METHODS = {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
FREE_SPACE_RESERVE = 1024 * 1024 * 1024  # 1 GB


def extract_zip_safely(
    zip_path: Path,
    dest_dir: Path,
    *,
    cancel: threading.Event | None = None,
    on_progress=None,
) -> tuple[bool, int]:
    """Extracts a zip archive with path containment, member count cap, method allowlist, and a
    runtime byte ceiling (never trusting header `file_size` alone against zip bombs).
    Returns `(completed, extracted_bytes)`."""
    dest_root = dest_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        members = zf.infolist()
        if len(members) > MAX_ZIP_MEMBERS:
            raise ValueError("Zip contains too many files")
        for m in members:
            if m.compress_type not in ALLOWED_ZIP_METHODS:
                raise ValueError(f"Unsupported compression method in zip: {m.filename}")
            member_path = (dest_dir / m.filename).resolve()
            if not member_path.is_relative_to(dest_root):
                raise ValueError(f"Unsafe path in zip: {m.filename}")

        max_bytes = max(0, shutil.disk_usage(dest_root).free - FREE_SPACE_RESERVE)
        declared_total = sum(m.file_size for m in members)
        if declared_total > max_bytes:
            raise ValueError("Not enough free space to unpack it")

        extracted = 0
        for member in members:
            if cancel and cancel.is_set():
                return False, extracted
            target = (dest_dir / member.filename).resolve()
            if not target.is_relative_to(dest_root):
                raise ValueError(f"Unsafe path in zip: {member.filename}")
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(member, "r") as src, open(target, "wb") as dst:
                while chunk := src.read(65536):
                    extracted += len(chunk)
                    if extracted > max_bytes:
                        dst.close()
                        try:
                            target.unlink()
                        except OSError:
                            pass
                        raise ValueError("Not enough free space to unpack it")
                    dst.write(chunk)
            if on_progress:
                on_progress(extracted, declared_total)
        return True, extracted


def _do_extract(job_id: str, zip_path: Path, dest_dir: Path) -> None:
    cancel = _cancel_events.get(job_id)
    with Session(engine) as db:
        job = db.get(CompressionJob, job_id)
        if not job:
            return
        try:
            last_commit = time.monotonic()

            def _progress(extracted: int, total: int) -> None:
                nonlocal last_commit
                now = time.monotonic()
                if now - last_commit >= 0.5:
                    j = db.get(CompressionJob, job_id)
                    if j:
                        j.total_bytes = max(total, extracted)
                        j.extracted_bytes = extracted
                        db.add(j)
                        db.commit()
                    last_commit = now

            done, extracted = extract_zip_safely(zip_path, dest_dir, cancel=cancel, on_progress=_progress)
            job = db.get(CompressionJob, job_id)
            if job:
                job.status = "done" if done else "cancelled"
                job.extracted_bytes = extracted
                job.total_bytes = max(job.total_bytes or 0, extracted)
                db.add(job)
                db.commit()
        except Exception as e:
            job = db.get(CompressionJob, job_id)
            if job and job.status == "active":
                job.status = "error"
                job.error = str(e)[:500]
                db.add(job)
                db.commit()
        finally:
            _cancel_events.pop(job_id, None)


@router.post("/jobs")
async def start_decompress(
    request: Request,
    path: str = Query(default=""),
    location: str = Query(default="external"),
    filename: str = Query(...),
    db: Session = Depends(get_session),
):
    user = await get_current_user(request)
    check_access(location, path, user["email"])
    base = get_base(location)
    dir_path = resolve_path(base, path)
    safe_name = Path(filename).name
    zip_path = (dir_path / safe_name).resolve()

    if not zip_path.resolve().is_relative_to(dir_path.resolve()):
        raise HTTPException(400, "Invalid path")
    if not zip_path.exists() or not zip_path.is_file():
        raise HTTPException(404, "File not found")
    if not zipfile.is_zipfile(zip_path):
        raise HTTPException(400, "Not a valid ZIP file")

    job_id = str(uuid.uuid4())
    cancel_event = threading.Event()
    _cancel_events[job_id] = cancel_event

    job = CompressionJob(
        job_id=job_id,
        owner_email=user["email"],
        filename=safe_name,
        path=path,
        location=location,
    )
    db.add(job)
    db.commit()

    _executor.submit(_do_extract, job_id, zip_path, dir_path)
    return {"job_id": job_id}


@router.get("/jobs")
async def list_jobs(request: Request, db: Session = Depends(get_session)):
    user = await get_current_user(request)
    jobs = db.exec(
        select(CompressionJob)
        .where(CompressionJob.owner_email == user["email"])
        .order_by(CompressionJob.created_at.desc())
    ).all()
    return [
        {
            "job_id": j.job_id,
            "filename": j.filename,
            "status": j.status,
            "total_bytes": j.total_bytes,
            "extracted_bytes": j.extracted_bytes,
            "error": j.error,
        }
        for j in jobs
        if j.status in ("active", "done", "error")
    ]


@router.delete("/jobs/{job_id}")
async def cancel_or_dismiss_job(
    job_id: str,
    request: Request,
    db: Session = Depends(get_session),
):
    user = await get_current_user(request)
    job = db.get(CompressionJob, job_id)
    if not job or job.owner_email != user["email"]:
        raise HTTPException(404, "Job not found")

    cancel = _cancel_events.get(job_id)
    if cancel:
        cancel.set()

    if job.status in ("done", "error", "cancelled"):
        db.delete(job)
    else:
        job.status = "cancelled"
        db.add(job)
    db.commit()
    return {"ok": True}
