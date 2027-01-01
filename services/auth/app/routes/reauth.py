"""Proving who you are again, for the changes a stolen session alone mustn't make (adding a passkey,
changing the password or two-step verification, approving a sign-in, managing users and the host).

Those answer 403 `reauth_required` unless the session's owner proved who they are in the last few
minutes (dependencies.REAUTH_WINDOW). Then the page asks for a passkey or a code here, and tries again.
The password alone is offered only to an account with neither, so it can set one up.
"""

import base64
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlmodel import Session as DBSession, select
from webauthn import generate_authentication_options, verify_authentication_response
from webauthn.helpers import options_to_json
from webauthn.helpers.structs import PublicKeyCredentialDescriptor, UserVerificationRequirement

import lockout
from config import ORIGINS, RP_ID, rp_id_for
from database import get_session
from dependencies import current_session
from models import PasskeyCredential, Session as SessionModel, User
from security import ExpiringDict, user_failures, verify_password, verify_totp
from sessions import rotate_token
from utils import record_event

router = APIRouter(prefix="/auth/reauth")

# Keyed by the session's row: a challenge only that session asked for.
_challenges = ExpiringDict(ttl=300)


class TotpBody(BaseModel):
    code: str = ""


class PasswordBody(BaseModel):
    password: str = ""


def _b64url_decode(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def _passkeys(db: DBSession, user_id: int) -> list[PasskeyCredential]:
    return list(db.exec(select(PasskeyCredential).where(PasskeyCredential.user_id == user_id)).all())


def _methods(db: DBSession, user: User, host: str = "") -> dict:
    all_passkeys = _passkeys(db, user.id)
    rp_id = rp_id_for(host)
    passkey_here = any((c.rp_id or RP_ID) == rp_id for c in all_passkeys)
    totp = user.totp_secret is not None
    # Password-only step-up is offered ONLY if the user has neither ANY passkey nor TOTP.
    return {
        "passkey": passkey_here,
        "totp": totp,
        "password": not all_passkeys and not totp and user.password_hash is not None,
        # Codes and the password refused until then (lockout.py): a passkey still works.
        "locked_until": lockout.status(user)["locked_until"],
    }


def _done(db: DBSession, request: Request, db_session: SessionModel, how: str) -> Response:
    db_session.reauth_at = datetime.now(timezone.utc)
    response = JSONResponse({"status": "ok"})
    record_event(request, db_session.user_id, "reauth", how)
    rotate_token(db, request, response, db_session)
    return response


@router.get("/methods")
def methods(
    request: Request,
    db_session: SessionModel = Depends(current_session),
    db: DBSession = Depends(get_session),
):
    user = db.get(User, db_session.user_id)
    return _methods(db, user, request.headers.get("host", ""))


@router.post("/passkey/begin")
def passkey_begin(
    request: Request,
    db_session: SessionModel = Depends(current_session),
    db: DBSession = Depends(get_session),
):
    rp_id = rp_id_for(request.headers.get("host", ""))
    mine = [c for c in _passkeys(db, db_session.user_id) if (c.rp_id or RP_ID) == rp_id]
    if not mine:
        raise HTTPException(status_code=400, detail="No passkey for this account here.")
    options = generate_authentication_options(
        rp_id=rp_id,
        allow_credentials=[PublicKeyCredentialDescriptor(id=_b64url_decode(c.credential_id)) for c in mine],
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    _challenges.set(db_session.id, options.challenge)
    return Response(content=options_to_json(options), media_type="application/json")


@router.post("/passkey/complete")
def passkey_complete(
    request_body: dict,
    request: Request,
    db_session: SessionModel = Depends(current_session),
    db: DBSession = Depends(get_session),
):
    user_key = f"user:{db_session.user_id}"
    user_failures.check(user_key)
    challenge = _challenges.pop(db_session.id)
    if not challenge:
        raise HTTPException(status_code=400, detail="The request expired. Please try again.")
    # Only one of this account's own passkeys proves it's its owner.
    credential = next(
        (c for c in _passkeys(db, db_session.user_id) if c.credential_id == str(request_body.get("id", ""))),
        None,
    )
    if not credential:
        user_failures.fail(user_key)
        raise HTTPException(status_code=401, detail="That passkey isn't this account's.")
    try:
        verification = verify_authentication_response(
            credential=request_body,
            expected_challenge=challenge,
            expected_rp_id=credential.rp_id or RP_ID,
            expected_origin=ORIGINS,
            credential_public_key=_b64url_decode(credential.public_key),
            credential_current_sign_count=credential.sign_count or 0,
            require_user_verification=True,
        )
    except Exception:
        user_failures.fail(user_key)
        record_event(request, db_session.user_id, "failed", "passkey", "No se pudo confirmar la identidad")
        raise HTTPException(status_code=401, detail="Invalid credentials.")
    user_failures.reset(user_key)
    credential.last_used_at = datetime.now(timezone.utc)
    credential.sign_count = verification.new_sign_count
    db.add(credential)
    return _done(db, request, db_session, "passkey")


@router.post("/totp")
def totp(
    body: TotpBody,
    request: Request,
    db_session: SessionModel = Depends(current_session),
    db: DBSession = Depends(get_session),
):
    user = db.get(User, db_session.user_id)
    if not user.totp_secret:
        raise HTTPException(status_code=400, detail="Two-step verification isn't set up.")
    lockout.begin(db, user, user.email, lockout.CODE)
    if not verify_totp(user.totp_secret, body.code, user.id):
        record_event(request, user.id, "failed", "totp", "Código incorrecto al confirmar la identidad")
        if lockout.failed(db, user, user.email, lockout.CODE):
            record_event(request, user.id, "locked", "totp", "Tres códigos incorrectos: bloqueada un día")
            lockout.begin(db, user, user.email, lockout.CODE)  # raises Locked
        raise HTTPException(status_code=401, detail="Incorrect code.")
    lockout.succeeded(db, user, user.email, lockout.CODE)
    return _done(db, request, db_session, "totp")


@router.post("/password")
def password(
    body: PasswordBody,
    request: Request,
    db_session: SessionModel = Depends(current_session),
    db: DBSession = Depends(get_session),
):
    user = db.get(User, db_session.user_id)
    if not _methods(db, user, request.headers.get("host", ""))["password"]:
        raise HTTPException(status_code=400, detail="Use a passkey or a code.")
    lockout.begin(db, user, user.email, lockout.PASSWORD)
    if not verify_password(body.password, user.password_hash):
        record_event(request, user.id, "failed", "password", "Contraseña incorrecta al confirmar la identidad")
        if lockout.failed(db, user, user.email, lockout.PASSWORD):
            record_event(request, user.id, "locked", "password", "Tres contraseñas incorrectas: bloqueada un día")
            lockout.begin(db, user, user.email, lockout.PASSWORD)  # raises Locked
        raise HTTPException(status_code=401, detail="Incorrect password.")
    lockout.succeeded(db, user, user.email, lockout.PASSWORD)
    return _done(db, request, db_session, "password")
