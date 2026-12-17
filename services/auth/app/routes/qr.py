"""Signing in a browser by scanning a QR code with a device that's already signed in.

The browser asks for a request (`/start`) and shows its address as a QR code; only that browser
holds the secret to collect the session (a cookie). Whoever scans it sees which device is asking,
from where, and approves or denies it from their own session by picking the matching 2-digit number
(generated once with its two decoys at `/start`, never regenerated on GET); the browser polls until
then. A request lives two minutes and can be approved and collected at most once.
"""

import hashlib
import hmac
import secrets
import threading
import time
from dataclasses import dataclass, field

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlmodel import Session as DBSession

from config import PUBLIC_URL, QR_COOKIE
from database import get_session
from dependencies import current_recent_session, require_login
from models import Session as SessionModel, User
from security import ExpiringDict, FailureLimiter, clear_cookie, set_short_cookie
from sessions import start_session
from utils import device_for_request, get_client_ip, lookup_location, record_event, say

router = APIRouter(prefix="/auth/qr")

QR_LIFETIME = 120
# Once approved, the waiting browser has a short window to collect its session (never indefinite).
QR_COLLECT_GRACE = 30

# Starting a request needs no account, so it's capped per address.
_starts = FailureLimiter(limit=40, window_seconds=15 * 60)
_qr_lock = threading.Lock()


@dataclass
class QRRequest:
    secret_hash: str
    ip: str
    device: dict
    match: int
    choices: list[int]
    created: float = field(default_factory=time.time)
    approved_at: float | None = None
    status: str = "pending"  # pending | scanned | approved | denied
    location: str | None = None
    user_id: int | None = None
    approved_by: str | None = None
    remember: bool = True


_requests = ExpiringDict(ttl=QR_LIFETIME + QR_COLLECT_GRACE + 10, max_size=2000)


def _make_choices(match: int) -> list[int]:
    """The right number and two decoys, generated once at `/start` so repeated GETs can never
    intersect decoy sets to reveal `match`."""
    others: set[int] = set()
    while len(others) < 2:
        n = 10 + secrets.randbelow(90)
        if n != match:
            others.add(n)
    return sorted([match, *others])


def _is_expired(item: QRRequest, now: float) -> bool:
    if item.status == "approved":
        deadline = max(item.created + QR_LIFETIME, (item.approved_at or item.created) + QR_COLLECT_GRACE)
        return now > deadline
    return now - item.created > QR_LIFETIME


def _get_locked(request_id: str) -> QRRequest | None:
    """Caller must hold `_qr_lock`. Non-mutating lookup that enforces absolute expiry."""
    item = _requests.get(request_id)
    if item is None:
        return None
    if _is_expired(item, time.time()):
        _requests.pop(request_id)
        return None
    return item


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


@router.post("/start")
def start(request: Request):
    ip = get_client_ip(request)
    _starts.check(f"ip:{ip}")
    _starts.fail(f"ip:{ip}")

    request_id = secrets.token_urlsafe(16)
    secret = secrets.token_urlsafe(32)
    match = 10 + secrets.randbelow(90)
    choices = _make_choices(match)
    with _qr_lock:
        _requests.set(
            request_id,
            QRRequest(
                secret_hash=_hash(secret),
                ip=ip,
                device=device_for_request(request),
                match=match,
                choices=choices,
            ),
        )

    response = JSONResponse({
        "id": request_id,
        "url": f"{PUBLIC_URL}/accounts/approve/{request_id}",
        "expires_in": QR_LIFETIME,
        "match": match,
    })
    set_short_cookie(response, QR_COOKIE, f"{request_id}.{secret}", QR_LIFETIME + QR_COLLECT_GRACE)
    return response


@router.get("/poll")
def poll(request: Request, background_tasks: BackgroundTasks, session: DBSession = Depends(get_session)):
    """The browser that showed the code asks how it's going; once approved, it gets its session
    atomically (at most once)."""
    raw = request.cookies.get(QR_COOKIE, "")
    request_id, _, secret = raw.partition(".")
    if not request_id:
        return {"status": "expired"}

    approved_item: QRRequest | None = None
    with _qr_lock:
        item = _get_locked(request_id)
        if not item or not hmac.compare_digest(item.secret_hash, _hash(secret)):
            return {"status": "expired"}
        if item.status != "approved":
            return {"status": item.status}
        # Consume atomically under lock so concurrent /poll requests can never mint two sessions.
        approved_item = _requests.pop(request_id)

    if not approved_item:
        return {"status": "expired"}
    user = session.get(User, approved_item.user_id)
    if not user:
        return {"status": "expired"}
    response = JSONResponse({"status": "approved"})
    # "Keep it signed in" was chosen on the phone that approved it, so this browser isn't asked.
    start_session(
        session,
        background_tasks,
        request,
        response,
        user,
        "qr",
        approved_item.remember,
        approved_by=approved_item.approved_by,
    )
    clear_cookie(response, QR_COOKIE)
    return response


@router.get("/{request_id}")
def details(request_id: str, user: User = Depends(require_login)):
    """What the person scanning sees before approving: which device asks, from where."""
    with _qr_lock:
        item = _get_locked(request_id)
        if not item or item.status in ("approved", "denied"):
            raise HTTPException(
                status_code=410,
                detail=say(
                    user,
                    "This code is no longer valid. Make a new one on the sign-in screen.",
                    "Este código ya no es válido. Genera otro en la pantalla de inicio de sesión.",
                ),
            )
        if item.status == "pending":
            item.status = "scanned"
        ip = item.ip
        location = item.location
        device = item.device
        created = item.created
        choices = list(item.choices)

    if location is None:
        location = lookup_location(ip)
        with _qr_lock:
            current = _get_locked(request_id)
            if current is not None and current.location is None:
                current.location = location

    return {
        "device": device,
        "ip_address": ip,
        "location": location,
        "created_at": created,
        "expires_in": max(0, int(QR_LIFETIME - (time.time() - created))),
        "account": {"email": user.email, "display_name": user.display_name},
        "choices": choices,
    }


@router.post("/{request_id}/approve")
def approve(
    request_id: str,
    request: Request,
    body: dict | None = Body(default=None),
    pair: tuple[SessionModel, User] = Depends(current_recent_session),
):
    approver, user = pair
    try:
        picked = int((body or {}).get("match"))
    except (TypeError, ValueError):
        picked = -1

    with _qr_lock:
        item = _get_locked(request_id)
        if not item or item.status in ("approved", "denied"):
            raise HTTPException(
                status_code=410,
                detail=say(
                    user,
                    "This code is no longer valid. Make a new one on the sign-in screen.",
                    "Este código ya no es válido. Genera otro en la pantalla de inicio de sesión.",
                ),
            )
        if picked != item.match:
            # A wrong number ends the request: guessing again needs a new code on the other screen.
            item.status = "denied"
            label = item.device["label"]
            where = item.location or item.ip
            record_event(request, user.id, "failed", "qr", f"Número equivocado al aprobar {label} ({where})")
            raise HTTPException(
                status_code=400,
                detail=say(
                    user,
                    "That isn't the number on the other screen. Make a new code there.",
                    "Ese no es el número de la otra pantalla. Genera otro código allí.",
                ),
            )
        item.remember = bool((body or {}).get("remember", True))
        item.status = "approved"
        item.approved_at = time.time()
        item.user_id = user.id
        item.approved_by = approver.device_info or device_for_request(request)["label"]
    return {"status": "approved"}


@router.post("/{request_id}/deny")
def deny(
    request_id: str,
    request: Request,
    user: User = Depends(require_login),
):
    with _qr_lock:
        item = _get_locked(request_id)
        if item and item.status != "approved":
            item.status = "denied"
            record_event(
                request,
                user.id,
                "failed",
                "qr",
                f"Rechazaste un inicio de sesión desde {item.device['label']} ({item.location or item.ip})",
            )
    return {"status": "denied"}
