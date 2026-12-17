from datetime import datetime, timezone, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlmodel import Session, select

from app.database import get_session
from app.models import ShareFileToken, ShareLink, ShareSession
from app.utils import get_base, resolve_path, guess_media_type, inline_response

router = APIRouter(prefix="/api/open", tags=["open"])

TOKEN_TTL_HOURS = 24


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _resolve_token(token_str: str, db: Session):
    rec = db.exec(select(ShareFileToken).where(ShareFileToken.token == token_str)).first()
    if not rec:
        raise HTTPException(404, "Token not found")
    now = datetime.now(timezone.utc)
    if rec.created_at and now > _as_utc(rec.created_at) + timedelta(hours=TOKEN_TTL_HOURS):
        raise HTTPException(410, "Token expired")
    if rec.first_accessed_at and now > _as_utc(rec.first_accessed_at) + timedelta(hours=TOKEN_TTL_HOURS):
        raise HTTPException(410, "Token expired")
    share = db.exec(select(ShareLink).where(ShareLink.token == rec.share_token)).first()
    if not share:
        raise HTTPException(404, "Share not found")
    if share.password_hash:
        if not rec.session_token:
            raise HTTPException(401, "Password required")
        sess = db.exec(
            select(ShareSession)
            .where(ShareSession.session_token == rec.session_token)
            .where(ShareSession.share_token == share.token)
        ).first()
        if not sess or _as_utc(sess.expires_at) < now:
            raise HTTPException(401, "Session expired or invalid")
    base = get_base(share.location)
    share_root = (base / share.path).resolve()
    file_path = resolve_path(share_root, rec.path)
    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(404, "File not found")
    return rec, file_path


@router.get("/{token}/info")
def get_share_file_info(token: str, db: Session = Depends(get_session)):
    _, file_path = _resolve_token(token, db)
    return {"filename": file_path.name, "content_type": guess_media_type(file_path)}


@router.get("/{token}")
def open_share_file(token: str, db: Session = Depends(get_session)):
    rec, file_path = _resolve_token(token, db)
    if not rec.first_accessed_at:
        rec.first_accessed_at = datetime.now(timezone.utc)
        db.add(rec)
        db.commit()
    return inline_response(file_path, guess_media_type(file_path))
