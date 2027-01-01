import base64
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session as DBSession, select

from database import get_session
from dependencies import current_recent_session, require_login, require_recent_auth
import lockout
from config import ORIGINS, RP_ID, RP_NAME, passkey_address_for, rp_id_for
from models import LoginEvent, PasskeyCredential, Session as SessionModel, User
from security import (
    ExpiringDict,
    hash_password,
    hash_token,
    session_token,
    user_failures,
    validate_new_password,
    verify_password,
)
from sessions import rotate_token, session_json
from utils import LANGUAGES, device_for_request, iso, record_event, say
import webauthn
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from webauthn.helpers import decode_credential_public_key, decoded_public_key_to_cryptography, options_to_json
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

router = APIRouter(prefix="/auth/account")

_pending_add_challenges = ExpiringDict(ttl=300)


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

def _spki(cose: str) -> str | None:
    """A passkey's public key in the usual format, for whatever else its owner wants to trust it."""
    try:
        key = decoded_public_key_to_cryptography(decode_credential_public_key(b64url_decode(cose)))
    except Exception:  # an unreadable one doesn't take the account page down
        return None
    return b64url_encode(key.public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo))

def b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


@router.get("/profile")
def get_profile(
    request: Request,
    user: User = Depends(require_login),
    session: DBSession = Depends(get_session),
):
    passkeys = session.exec(
        select(PasskeyCredential).where(PasskeyCredential.user_id == user.id)
    ).all()

    sessions = session.exec(
        select(SessionModel).where(
            SessionModel.user_id == user.id,
            SessionModel.expires_at > datetime.now(timezone.utc),
            SessionModel.totp_verified == True,  # noqa: E712
        )
    ).all()

    current_session_id = session_token(request)

    return {
        "id": user.id,
        "email": user.email,
        "display_name": user.display_name,
        "is_admin": user.is_admin,
        "has_password": user.password_hash is not None,
        "totp_enabled": user.totp_secret is not None,
        "failures_reviewed_at": iso(user.failures_reviewed_at),
        # Three wrong passwords or codes lock them for a day (lockout.py): the pages say so.
        "locked_until": lockout.status(user)["locked_until"],
        "language": user.language,
        # The name passkeys belong to, and the address to make and use them at when this page's
        # address can't (cloud.local on a network with a domain).
        "passkey_rp_id": rp_id_for(request.headers.get("host", "")),
        "passkey_address": passkey_address_for(request.headers.get("host", "")),
        "passkeys": [
            {
                "credential_id": p.credential_id,
                "device_name": p.device_name,
                "rp_id": p.rp_id or RP_ID,
                "public_key": _spki(p.public_key),
                "created_at": iso(p.created_at),
                "last_used_at": iso(p.last_used_at),
            }
            for p in passkeys
        ],
        "sessions": _newest_first([session_json(s, current_session_id) for s in sessions]),
    }


def _newest_first(sessions: list[dict]) -> list[dict]:
    """This session first, then the rest from the most recently used."""
    sessions.sort(key=lambda s: s["last_seen_at"] or "", reverse=True)
    sessions.sort(key=lambda s: not s["current"])
    return sessions


@router.get("/activity")
def activity(
    limit: int = 100,
    user: User = Depends(require_login),
    session: DBSession = Depends(get_session),
):
    events = session.exec(
        select(LoginEvent)
        .where(LoginEvent.user_id == user.id)
        .order_by(LoginEvent.at.desc())
        .limit(max(1, min(limit, 500)))
    ).all()
    return [
        {
            "id": e.id,
            "at": iso(e.at),
            "kind": e.kind,
            "method": e.method,
            "detail": e.detail,
            "ip_address": e.ip_address,
            "location": e.location,
            "device_info": e.device_info,
            "client_type": e.client_type,
        }
        for e in events
    ]


@router.post("/failures/reviewed")
def failures_reviewed(
    user: User = Depends(require_login),
    session: DBSession = Depends(get_session),
):
    """The owner says the failed sign-ins so far were theirs: the warning goes away everywhere
    until there's a new one."""
    user.failures_reviewed_at = datetime.now(timezone.utc)
    session.add(user)
    session.commit()
    return {"failures_reviewed_at": iso(user.failures_reviewed_at)}


@router.patch("/profile")
def update_profile(
    body: dict,
    user: User = Depends(require_login),
    session: DBSession = Depends(get_session),
):
    # Either field on its own: the name from Perfil, the language from Idioma.
    if "language" in body:
        if body["language"] not in LANGUAGES:
            raise HTTPException(status_code=400, detail=say(user, "Unknown language", "Idioma desconocido"))
        user.language = body["language"]
    if "display_name" in body:
        new_name = str(body.get("display_name") or "").strip()
        if not new_name:
            raise HTTPException(status_code=400, detail=say(user, "The name can't be empty", "El nombre no puede estar vacío"))
        user.display_name = new_name
    session.add(user)
    session.commit()
    return {"display_name": user.display_name, "language": user.language}


@router.patch("/password")
def change_password(
    body: dict,
    request: Request,
    pair: tuple[SessionModel, User] = Depends(current_recent_session),
    session: DBSession = Depends(get_session),
):
    db_session, user = pair
    raw_new = body.get("new_password")
    if not isinstance(raw_new, str):
        raw_new = ""
    new_password = validate_new_password(raw_new, user)

    if user.password_hash:
        lockout.begin(session, user, user.email, lockout.PASSWORD)
        raw_current = body.get("current_password")
        current_password = raw_current if isinstance(raw_current, str) else ""
        if not verify_password(current_password, user.password_hash):
            if lockout.failed(session, user, user.email, lockout.PASSWORD):
                record_event(request, user.id, "locked", "password", "Tres contraseñas incorrectas: bloqueada un día")
                lockout.begin(session, user, user.email, lockout.PASSWORD)  # raises Locked
            raise HTTPException(status_code=401, detail=say(user, "The current password is incorrect", "Contraseña actual incorrecta"))
        lockout.succeeded(session, user, user.email, lockout.PASSWORD)

    db_user = session.get(User, user.id)
    db_user.password_hash = hash_password(new_password)
    session.add(db_user)
    # Whoever knew the old password is signed out everywhere except here.
    current = db_session.session_id
    for s in session.exec(select(SessionModel).where(SessionModel.user_id == user.id)).all():
        if s.session_id != current:
            session.delete(s)
    session.commit()
    record_event(request, user.id, "password_changed", "password")

    response = JSONResponse({"status": "Contraseña actualizada"})
    rotate_token(session, request, response, db_session)
    return response


@router.delete("/passkey/{credential_id}")
def delete_passkey(
    credential_id: str,
    request: Request,
    user: User = Depends(require_recent_auth),
    session: DBSession = Depends(get_session),
):
    passkeys = session.exec(
        select(PasskeyCredential).where(PasskeyCredential.user_id == user.id)
    ).all()

    target = next((p for p in passkeys if p.credential_id == credential_id), None)
    if not target:
        raise HTTPException(status_code=404, detail=say(user, "Passkey not found", "Passkey no encontrada"))

    # Prevent lockout: require either a password or another passkey
    has_password = user.password_hash is not None
    if not has_password and len(passkeys) <= 1:
        raise HTTPException(status_code=400, detail=say(user, "You can't delete your only passkey without a password set", "No puedes eliminar tu única passkey sin tener contraseña configurada"))

    session.delete(target)
    session.commit()
    record_event(request, user.id, "passkey_removed", "passkey", target.device_name)
    return {"status": "deleted"}


@router.post("/passkey/add/begin")
def add_passkey_begin(
    request: Request,
    pair: tuple[SessionModel, User] = Depends(current_recent_session),
    session: DBSession = Depends(get_session),
):
    """A new passkey for the address this page is on (see config.rp_id_for)."""
    db_session, user = pair
    rp_id = rp_id_for(request.headers.get("host", ""))
    existing = [c for c in session.exec(select(PasskeyCredential).where(PasskeyCredential.user_id == user.id)).all() if (c.rp_id or RP_ID) == rp_id]
    options = webauthn.generate_registration_options(
        rp_id=rp_id,
        rp_name=RP_NAME,
        user_name=user.email,
        user_id=user.email.encode(),
        user_display_name=user.display_name,
        # Discoverable, so signing in with it doesn't need the email typed first.
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.REQUIRED,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
        exclude_credentials=[PublicKeyCredentialDescriptor(id=b64url_decode(c.credential_id)) for c in existing],
    )
    _pending_add_challenges.set(db_session.id, (options.challenge, rp_id))
    return Response(content=options_to_json(options), media_type="application/json")


@router.post("/passkey/add/complete")
def add_passkey_complete(
    request_body: dict,
    request: Request,
    pair: tuple[SessionModel, User] = Depends(current_recent_session),
    session: DBSession = Depends(get_session),
):
    db_session, user = pair
    pending = _pending_add_challenges.pop(db_session.id)
    challenge, rp_id = pending if pending else (None, None)
    if not challenge:
        raise HTTPException(status_code=400, detail=say(user, "No passkey is being added", "No hay registro pendiente"))

    try:
        verification = webauthn.verify_registration_response(
            credential=request_body,
            expected_challenge=challenge,
            expected_rp_id=rp_id,
            expected_origin=ORIGINS,
            require_user_verification=True,
        )
    except Exception:
        raise HTTPException(status_code=400, detail=say(user, "The passkey couldn't be verified", "Verificación fallida"))

    credential = PasskeyCredential(
        user_id=user.id,
        credential_id=b64url_encode(verification.credential_id),
        public_key=b64url_encode(verification.credential_public_key),
        sign_count=verification.sign_count,
        device_name=(str(request_body.get("device_name") or "").strip() or device_for_request(request)["label"])[:100],
        rp_id=None if rp_id == RP_ID else rp_id,
    )
    session.add(credential)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(
            status_code=409,
            detail=say(user, "This passkey is already registered", "Esta passkey ya está registrada"),
        )
    record_event(request, user.id, "passkey_added", "passkey", credential.device_name)

    return {"status": "passkey añadida"}


DEVICE_KINDS = {"laptop", "computer", "phone", "tablet"}


@router.patch("/session/{session_row_id}")
def rename_session(
    session_row_id: int,
    body: dict,
    user: User = Depends(require_login),
    session: DBSession = Depends(get_session),
):
    """Your name for one of your devices («Work laptop»; empty takes it away) and what kind of
    device it is (laptop, computer, phone, tablet; empty goes back to the detected one). Each
    device is one session, so this is the session's."""
    db_session = session.exec(
        select(SessionModel).where(SessionModel.id == session_row_id, SessionModel.user_id == user.id)
    ).first()
    if not db_session:
        raise HTTPException(status_code=404, detail=say(user, "Session not found", "Sesión no encontrada"))
    if "name" in body:
        name = " ".join(str(body.get("name") or "").split())[:60]
        db_session.name = name or None
    if "kind" in body:
        kind = str(body.get("kind") or "")
        if kind and kind not in DEVICE_KINDS:
            raise HTTPException(status_code=400, detail=say(user, "Unknown kind of device", "Tipo de dispositivo desconocido"))
        db_session.kind = kind or None
    session.add(db_session)
    session.commit()
    return {"name": db_session.name, "kind": db_session.kind}


# Closing sessions is how the owner throws out whoever holds a stolen one, so it needs a recent proof
# of who they are: a stolen session alone can't sign its owner out everywhere else and keep itself.
@router.delete("/session/{session_row_id}")
def revoke_session(
    session_row_id: int,
    request: Request,
    pair: tuple[SessionModel, User] = Depends(current_recent_session),
    session: DBSession = Depends(get_session),
):
    _, user = pair
    db_session = session.exec(
        select(SessionModel).where(
            SessionModel.id == session_row_id,
            SessionModel.user_id == user.id,
        )
    ).first()

    if not db_session:
        raise HTTPException(status_code=404, detail=say(user, "Session not found", "Sesión no encontrada"))

    record_event(request, user.id, "revoked", db_session.auth_method, db_session.device_info)
    session.delete(db_session)
    session.commit()
    return {"status": "revocada"}


@router.delete("/sessions/others")
def revoke_other_sessions(
    request: Request,
    pair: tuple[SessionModel, User] = Depends(current_recent_session),
    session: DBSession = Depends(get_session),
):
    _, user = pair
    current = hash_token(session_token(request) or "")
    others = [
        s for s in session.exec(select(SessionModel).where(SessionModel.user_id == user.id)).all()
        if s.session_id != current
    ]
    for s in others:
        session.delete(s)
    session.commit()
    if others:
        record_event(request, user.id, "revoked", None, f"Cerraste las demás sesiones ({len(others)})")
    return {"revoked": len(others)}
