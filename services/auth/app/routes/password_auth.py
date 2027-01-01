import pyotp
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlmodel import Session as DBSession, select

import lockout
from config import RP_NAME
from database import get_session
from dependencies import require_half_session
from models import PasskeyCredential, Session as SessionModel, User
from secrets_box import seal
from security import ExpiringDict, ip_failures, user_failures, verify_password, verify_totp
from sessions import complete_totp, start_session
from utils import get_client_ip, record_event

router = APIRouter(prefix="/auth/password")

# Wrong codes a half-signed-in session may try before it's thrown away and the password has to be
# entered again. Keyed by `db_session.id` (row id, never the raw token) with bounded TTL/size.
_TOTP_ATTEMPTS_PER_SESSION = lockout.MAX_FAILURES
_totp_attempts = ExpiringDict(ttl=15 * 60, max_size=5000)

# A secret offered to a half-signed-in session during initial enrollment, kept until its first code
# proves the authenticator app has it.
_enroll_secrets = ExpiringDict(ttl=15 * 60, max_size=5000)


class PasswordLoginBody(BaseModel):
    email: str = ""
    password: str = ""
    remember: bool = True


class CodeBody(BaseModel):
    code: str = ""


def _record_half_session_failure(db: DBSession, db_session: SessionModel) -> None:
    attempts = (_totp_attempts.get(db_session.id) or 0) + 1
    if attempts >= _TOTP_ATTEMPTS_PER_SESSION:
        _totp_attempts.pop(db_session.id)
        _enroll_secrets.pop(db_session.id)
        db.delete(db_session)
        db.commit()
        raise HTTPException(status_code=401, detail="Too many incorrect codes. Please sign in again.")
    _totp_attempts.set(db_session.id, attempts)


@router.post("/login")
def password_login(
    body: PasswordLoginBody,
    request: Request,
    background_tasks: BackgroundTasks,
    session: DBSession = Depends(get_session),
):
    email = body.email.strip().lower()
    password = body.password
    remember = bool(body.remember)

    if not email or not password:
        raise HTTPException(status_code=400, detail="Email and password are required.")

    ip = get_client_ip(request)
    ip_key = f"ip:{ip}"
    ip_failures.check(ip_key)

    user = session.exec(select(User).where(User.email == email)).first()
    # Three wrong passwords lock the account's password and codes for a day (lockout.py); counted
    # as the attempt starts, so a burst sent at once gets three tries between them.
    try:
        lockout.begin(session, user, email, lockout.PASSWORD)
    except lockout.Locked:
        ip_failures.done(ip_key)
        raise
    password_ok = verify_password(password, user.password_hash if user else None)
    if not user or not user.password_hash or not password_ok:
        ip_failures.fail(ip_key)
        just_locked = lockout.failed(session, user, email, lockout.PASSWORD)
        if user:
            record_event(request, user.id, "failed", "password", "Contraseña incorrecta")
            if just_locked:
                record_event(request, user.id, "locked", "password", "Tres contraseñas incorrectas: bloqueada un día")
        if just_locked:
            lockout.begin(session, user, email, lockout.PASSWORD)  # raises Locked, with its time
        raise HTTPException(status_code=401, detail="Incorrect email or password.")

    lockout.succeeded(session, user, email, lockout.PASSWORD)
    ip_failures.done(ip_key)

    # A password alone never signs in. If the account has no TOTP yet:
    # - Accounts that already have a passkey MUST sign in with their passkey and set up TOTP in
    #   Account → Security (otherwise a leaked password alone could enroll an attacker's TOTP).
    # - Password-only accounts (e.g. newly created) enroll TOTP right here (`/totp/enroll/*`),
    #   and that initial enrollment does NOT grant step-up (`reauth_at`).
    enroll = user.totp_secret is None
    if enroll:
        has_passkey = (
            session.exec(select(PasskeyCredential.id).where(PasskeyCredential.user_id == user.id)).first()
            is not None
        )
        if has_passkey:
            raise HTTPException(
                status_code=403,
                detail="This account uses a passkey. Sign in with your passkey and turn on two-step verification in Security before using a password.",
            )

    response = JSONResponse({"totp_required": True, "enroll": enroll})
    start_session(
        session,
        background_tasks,
        request,
        response,
        user,
        "password",
        remember,
        totp_pending=True,
        enroll=enroll,
    )
    return response


@router.post("/totp/enroll/begin")
def enroll_begin(
    pair: tuple[SessionModel, User] = Depends(require_half_session),
    session: DBSession = Depends(get_session),
):
    db_session, user = pair
    if db_session.totp_verified or not db_session.pending_enrollment:
        raise HTTPException(status_code=400, detail="Nothing to set up.")
    if user.totp_secret:
        raise HTTPException(status_code=400, detail="Two-step verification is already set up.")
    has_passkey = (
        session.exec(select(PasskeyCredential.id).where(PasskeyCredential.user_id == user.id)).first()
        is not None
    )
    if has_passkey:
        raise HTTPException(status_code=403, detail="Set up two-step verification after signing in with your passkey.")
    secret = pyotp.random_base32()
    _enroll_secrets.set(db_session.id, secret)
    return {"secret": secret, "otpauth_uri": pyotp.TOTP(secret).provisioning_uri(name=user.email, issuer_name=RP_NAME)}


@router.post("/totp/enroll/complete")
def enroll_complete(
    body: CodeBody,
    request: Request,
    pair: tuple[SessionModel, User] = Depends(require_half_session),
    session: DBSession = Depends(get_session),
):
    db_session, user = pair
    secret = _enroll_secrets.get(db_session.id)
    if db_session.totp_verified or not db_session.pending_enrollment or not secret:
        raise HTTPException(status_code=400, detail="Nothing to set up.")
    if user.totp_secret:
        raise HTTPException(status_code=400, detail="Two-step verification is already set up.")
    has_passkey = (
        session.exec(select(PasskeyCredential.id).where(PasskeyCredential.user_id == user.id)).first()
        is not None
    )
    if has_passkey:
        raise HTTPException(status_code=403, detail="Set up two-step verification after signing in with your passkey.")
    user_key = f"user:{user.id}"
    user_failures.check(user_key)
    if not verify_totp(secret, body.code, user.id):
        user_failures.fail(user_key)
        _record_half_session_failure(session, db_session)
        raise HTTPException(status_code=401, detail="Incorrect code.")
    _totp_attempts.pop(db_session.id)
    user_failures.reset(user_key)
    _enroll_secrets.pop(db_session.id)
    user.totp_secret = seal(secret)
    session.add(user)
    session.commit()
    response = JSONResponse({"status": "ok"})
    # Initial enrollment does NOT grant step-up (`reauth_at = None`): sensitive changes still
    # require proving identity explicitly.
    complete_totp(session, request, response, db_session, grant_reauth=False)
    return response


@router.post("/totp/verify")
def verify_totp_code(
    body: CodeBody,
    request: Request,
    pair: tuple[SessionModel, User] = Depends(require_half_session),
    session: DBSession = Depends(get_session),
):
    db_session, user = pair
    if db_session.totp_verified:
        return {"status": "ok"}
    if db_session.pending_enrollment:
        raise HTTPException(status_code=400, detail="Two-step verification isn't set up yet.")
    if not user.totp_secret:
        raise HTTPException(status_code=400, detail="Two-step verification isn't set up.")

    lockout.begin(session, user, user.email, lockout.CODE)
    if not verify_totp(user.totp_secret, body.code, user.id):
        record_event(request, user.id, "failed", "password", "Código de verificación incorrecto")
        if lockout.failed(session, user, user.email, lockout.CODE):
            record_event(request, user.id, "locked", "totp", "Tres códigos incorrectos: bloqueada un día")
            session.delete(db_session)
            session.commit()
            lockout.begin(session, user, user.email, lockout.CODE)  # raises Locked, with its time
        _record_half_session_failure(session, db_session)
        raise HTTPException(status_code=401, detail="Incorrect code.")

    _totp_attempts.pop(db_session.id)
    lockout.succeeded(session, user, user.email, lockout.CODE)

    response = JSONResponse({"status": "ok"})
    complete_totp(session, request, response, db_session, grant_reauth=True)
    return response
