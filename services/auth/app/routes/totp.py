import pyotp
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlmodel import Session as DBSession

from database import get_session
from dependencies import require_login, require_recent_auth
from config import RP_NAME
from models import User
from security import user_failures, verify_totp
from secrets_box import seal
from utils import record_event, say

router = APIRouter(prefix="/auth/account/totp")

_pending_totp_secrets: dict[int, str] = {}


@router.get("/status")
def totp_status(user: User = Depends(require_login)):
    return {"totp_enabled": user.totp_secret is not None}


@router.post("/setup/begin")
def totp_setup_begin(user: User = Depends(require_recent_auth)):
    secret = pyotp.random_base32()
    _pending_totp_secrets[user.id] = secret
    uri = pyotp.TOTP(secret).provisioning_uri(name=user.email, issuer_name=RP_NAME)
    return {"secret": secret, "otpauth_uri": uri}


@router.post("/setup/complete")
def totp_setup_complete(
    body: dict,
    request: Request,
    user: User = Depends(require_recent_auth),
    session: DBSession = Depends(get_session),
):
    secret = _pending_totp_secrets.get(user.id)
    if not secret:
        raise HTTPException(status_code=400, detail=say(user, "Two-step verification isn't being set up", "No hay configuración TOTP pendiente"))

    user_key = f"user:{user.id}"
    user_failures.check(user_key)
    if not verify_totp(secret, str(body.get("code", "")), user.id):
        user_failures.fail(user_key)
        raise HTTPException(status_code=401, detail=say(user, "Incorrect code", "Código incorrecto"))

    db_user = session.get(User, user.id)
    db_user.totp_secret = seal(secret)
    session.add(db_user)
    session.commit()
    del _pending_totp_secrets[user.id]
    record_event(request, user.id, "totp_enabled", "totp")

    return {"status": "TOTP configurado"}


@router.delete("")
def totp_disable(
    body: dict,
    request: Request,
    user: User = Depends(require_recent_auth),
    session: DBSession = Depends(get_session),
):
    if not user.totp_secret:
        raise HTTPException(status_code=400, detail=say(user, "Two-step verification isn't set up", "TOTP no está configurado"))

    user_key = f"user:{user.id}"
    user_failures.check(user_key)
    if not verify_totp(user.totp_secret, str(body.get("code", "")), user.id):
        user_failures.fail(user_key)
        raise HTTPException(status_code=401, detail=say(user, "Incorrect code", "Código incorrecto"))

    db_user = session.get(User, user.id)
    db_user.totp_secret = None
    session.add(db_user)
    session.commit()
    record_event(request, user.id, "totp_disabled", "totp")

    return {"status": "TOTP desactivado"}
