import re
import secrets
from typing import Optional

import bcrypt
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlmodel import Session, select

from app.auth import get_current_user
from app.database import get_session
from app.models import ShareLink
from app.routes.share_access import _invalidate_share_cache, _share_is_file, drop_share_sessions
from app.utils import PUBLIC_URL, check_access

router = APIRouter(prefix="/api/shares", tags=["shares"])

SLUG_RE = re.compile(r'^[a-zA-Z0-9_-]{1,64}$')


def _share_url(token: str) -> str:
    return f"{PUBLIC_URL}/share/{token}"


def _serialize(share: ShareLink) -> dict:
    return {
        "token": share.token,
        "url": _share_url(share.token),
        "location": share.location,
        "path": share.path,
        "hidden": share.hidden,
        "has_password": share.password_hash is not None,
        # Three wrong passwords: nobody gets in until the owner sets a new one.
        "locked": bool(share.locked),
        "editable": share.editable,
        "public": share.public,
        "created_at": share.created_at.isoformat(),
        "is_file": _share_is_file(share),
    }


class CreateShareBody(BaseModel):
    location: str
    path: str
    hidden: bool = False
    slug: Optional[str] = None
    password: Optional[str] = None
    editable: bool = False
    public: bool = False


class UpdateShareBody(BaseModel):
    password: Optional[str] = None
    clear_password: bool = False
    editable: Optional[bool] = None
    public: Optional[bool] = None


@router.get("")
async def list_shares(
    request: Request,
    path: Optional[str] = None,
    db: Session = Depends(get_session),
):
    user = await get_current_user(request)
    stmt = select(ShareLink).where(ShareLink.owner_email == user["email"])
    if path is not None:
        stmt = stmt.where(ShareLink.path == path)
    shares = db.exec(stmt).all()
    return [_serialize(s) for s in shares]


async def _require_recent_user(request: Request) -> dict:
    """Creating or widening a permanent share link requires recent step-up auth."""
    try:
        user = await get_current_user(request, fresh=True)
    except TypeError:
        user = await get_current_user(request)
    if user.get("home") or user.get("internal"):
        raise HTTPException(403, "Not allowed")
    if not user.get("recent_auth"):
        raise HTTPException(403, "reauth_required")
    return user


@router.post("")
async def create_share(
    request: Request,
    body: CreateShareBody,
    db: Session = Depends(get_session),
):
    user = await _require_recent_user(request)
    check_access(body.location, body.path, user["email"])

    if body.hidden or not body.slug:
        token = secrets.token_urlsafe(8)
        while db.exec(select(ShareLink).where(ShareLink.token == token)).first():
            token = secrets.token_urlsafe(8)
    else:
        token = body.slug.strip()
        if not SLUG_RE.match(token):
            raise HTTPException(400, "Slug must be 1–64 alphanumeric/dash/underscore characters")
        if db.exec(select(ShareLink).where(ShareLink.token == token)).first():
            raise HTTPException(409, "Slug already in use")

    password_hash = None
    if body.password:
        encoded = body.password.encode("utf-8")
        if len(encoded) > 72:
            raise HTTPException(400, "Password can be at most 72 bytes long")
        password_hash = bcrypt.hashpw(encoded, bcrypt.gensalt()).decode()

    share = ShareLink(
        token=token,
        location=body.location,
        path=body.path.strip("/"),
        owner_email=user["email"],
        hidden=body.hidden or not body.slug,
        password_hash=password_hash,
        editable=body.editable,
        public=body.public,
    )
    db.add(share)
    db.commit()
    db.refresh(share)
    return _serialize(share)


@router.patch("/{token}")
async def update_share(
    token: str,
    request: Request,
    body: UpdateShareBody,
    db: Session = Depends(get_session),
):
    widening = bool(body.editable is True or body.public is True or body.clear_password)
    user = await (_require_recent_user(request) if widening else get_current_user(request))
    share = db.exec(select(ShareLink).where(ShareLink.token == token)).first()
    if not share or share.owner_email != user["email"]:
        raise HTTPException(404, "Share not found")

    if body.clear_password or body.password:
        # Whoever got in with the old password has to know the new one.
        drop_share_sessions(db, token)
        # A new password (or none) opens a link that three wrong guesses locked.
        share.failed_attempts = 0
        share.locked = False
    if body.clear_password:
        share.password_hash = None
    elif body.password:
        encoded = body.password.encode("utf-8")
        if len(encoded) > 72:
            raise HTTPException(400, "Password can be at most 72 bytes long")
        share.password_hash = bcrypt.hashpw(encoded, bcrypt.gensalt()).decode()

    if body.editable is not None:
        share.editable = body.editable
    if body.public is not None:
        share.public = body.public

    db.add(share)
    db.commit()
    db.refresh(share)
    _invalidate_share_cache(token)
    return _serialize(share)


@router.delete("/{token}")
async def delete_share(
    token: str,
    request: Request,
    db: Session = Depends(get_session),
):
    user = await get_current_user(request)
    share = db.exec(select(ShareLink).where(ShareLink.token == token)).first()
    if not share or share.owner_email != user["email"]:
        raise HTTPException(404, "Share not found")
    drop_share_sessions(db, token)
    db.delete(share)
    db.commit()
    _invalidate_share_cache(token)
    return {"deleted": token}
