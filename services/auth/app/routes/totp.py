import pyotp
from fastapi import APIRouter, Body, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlmodel import Session as DBSession, select

from config import RP_NAME
from database import get_session
from dependencies import current_recent_session, require_login
from models import PasskeyCredential, Session as SessionModel, User
from secrets_box import seal
from security import ExpiringDict, user_failures, verify_totp
from utils import record_event, say

router = APIRouter(prefix="/auth/account/totp")

# Keyed by `db_session.id` with bounded TTL and size so abandoned setups expire automatically.
_pending_totp_secrets = ExpiringDict(ttl=10 * 60, max_size=2000)


class TotpCodeBody(BaseModel):
    code: str = ""


@router.get("/status")
def totp_status(user: User = Depends(require_login)):
    return {"totp_enabled": user.totp_secret is not None}


@router.post("/setup/begin")
def totp_setup_begin(pair: tuple[SessionModel, User] = Depends(current_recent_session)):
    db_session, user = pair
    secret = pyotp.random_base32()
    _pending_totp_secrets.set(db_session.id, secret)
    uri = pyotp.TOTP(secret).provisioning_uri(name=user.email, issuer_name=RP_NAME)
    return {"secret": secret, "otpauth_uri": uri}


@router.post("/setup/complete")
def totp_setup_complete(
    body: TotpCodeBody,
    request: Request,
    pair: tuple[SessionModel, User] = Depends(current_recent_session),
    session: DBSession = Depends(get_session),
):
    db_session, user = pair
    secret = _pending_totp_secrets.get(db_session.id)
    if not secret:
        raise HTTPException(
            status_code=400,
            detail=say(user, "Two-step verification isn't being set up", "No hay configuración TOTP pendiente"),
        )

    user_key = f"user:{user.id}"
    user_failures.check(user_key)
    if not verify_totp(secret, body.code, user.id):
        user_failures.fail(user_key)
        raise HTTPException(status_code=401, detail=say(user, "Incorrect code", "Código incorrecto"))

    user_failures.reset(user_key)
    db_user = session.get(User, user.id)
    db_user.totp_secret = seal(secret)
    session.add(db_user)
    session.commit()
    _pending_totp_secrets.pop(db_session.id)
    record_event(request, user.id, "totp_enabled", "totp")

    return {"status": "TOTP configurado"}


@router.delete("")
def totp_disable(
    request: Request,
    body: TotpCodeBody | None = Body(default=None),
    pair: tuple[SessionModel, User] = Depends(current_recent_session),
    session: DBSession = Depends(get_session),
):
    """Turns off two-step verification. Requires a fresh step-up (`current_recent_session`) so
    disabling never collides with the 30-second TOTP anti-replay window, and refuses if the
    account has a password with no passkeys (which would leave it single-factor)."""
    _, user = pair
    if not user.totp_secret:
        raise HTTPException(
            status_code=400,
            detail=say(user, "Two-step verification isn't set up", "TOTP no está configurado"),
        )

    has_passkey = (
        session.exec(select(PasskeyCredential.id).where(PasskeyCredential.user_id == user.id)).first()
        is not None
    )
    if user.password_hash and not has_passkey:
        raise HTTPException(
            status_code=400,
            detail=say(
                user,
                "Add a passkey before turning off two-step verification: a password account must keep a second factor.",
                "Añade una passkey antes de desactivar la verificación en dos pasos: una cuenta con contraseña necesita un segundo factor.",
            ),
        )

    db_user = session.get(User, user.id)
    db_user.totp_secret = None
    session.add(db_user)
    session.commit()
    record_event(request, user.id, "totp_disabled", "totp")

    return {"status": "TOTP desactivado"}
