from datetime import datetime, timezone

from fastapi import BackgroundTasks, Request, Response
from sqlmodel import Session as DBSession, delete, select

from models import Session as SessionModel, User
from security import SESSION_HEADER, hash_token, new_token, set_session_cookie
from utils import (
    PENDING_TOTP_DURATION,
    as_utc,
    cookie_lifetime,
    describe_device,
    detect_client_type,
    device_for_request,
    get_client_ip,
    iso,
    record_event,
    session_duration_for,
    update_session_location,
)


def delete_expired_sessions(db: DBSession) -> int:
    """Deletes every session past its expiry. An expired one is already refused everywhere and
    shown nowhere; its row only kept an old IP, device and place around. What happened stays in
    the account's activity (login_events), which keeps six months."""
    result = db.exec(delete(SessionModel).where(SessionModel.expires_at < datetime.now(timezone.utc)))
    db.commit()
    return result.rowcount or 0


def find_session(db: DBSession, token: str | None) -> SessionModel | None:
    """The session a token belongs to (looked up by its hash), whatever its state."""
    if not token:
        return None
    return db.exec(select(SessionModel).where(SessionModel.session_id == hash_token(token))).first()


def validate_active_session(
    db: DBSession,
    token: str | None,
    *,
    require_totp: bool = True,
) -> tuple[SessionModel, User] | None:
    """Single source of truth for checking whether a raw token maps to a live session whose
    account still exists. Never returns a session for a deleted user or an expired row."""
    db_session = find_session(db, token)
    if not db_session:
        return None
    if as_utc(db_session.expires_at) <= datetime.now(timezone.utc):
        return None
    if require_totp and not db_session.totp_verified:
        return None
    user = db.get(User, db_session.user_id)
    if not user:
        return None
    return db_session, user


def _hand_out(request: Request, response: Response, db_session: SessionModel, token: str, max_age: int | None) -> None:
    set_session_cookie(response, token, max_age)
    if db_session.client_type == "native":
        response.headers[SESSION_HEADER] = token


def rotate_token(db: DBSession, request: Request, response: Response, db_session: SessionModel) -> None:
    """A new token for the same session (same row, same device in Devices), whenever it gains
    something: completing the second factor, proving who it is again. One that leaked before is
    worth nothing afterwards, and a cookie someone else planted in the browser before it signed in
    never becomes a signed-in one.

    Browsers only: an app got its token straight in the answer to its own sign-in (no one could
    plant it), and the `tpcloud` command and older apps keep the first token they were given."""
    if db_session.client_type == "native":
        db.add(db_session)
        db.commit()
        return
    token = new_token()
    db_session.session_id = hash_token(token)
    db.add(db_session)
    db.commit()
    _hand_out(request, response, db_session, token, cookie_lifetime(db_session))


def start_session(
    db: DBSession,
    background_tasks: BackgroundTasks,
    request: Request,
    response: Response,
    user: User,
    method: str,
    remember: bool,
    totp_pending: bool = False,
    approved_by: str | None = None,
    enroll: bool = False,
) -> SessionModel:
    """Creates a session for whoever made this request and gives them its cookie. A password
    sign-in still waiting for its TOTP code gets ten minutes and only becomes a real session
    once the code is right (`complete_totp`); with `enroll`, once TOTP has been set up.

    A session someone signed in to themselves counts as a fresh proof of who they are (for the
    changes that need one); one approved from another device (QR) doesn't."""
    token = new_token()
    ip = get_client_ip(request)
    ua_string = request.headers.get("User-Agent", "")
    client_type = detect_client_type(request)
    now = datetime.now(timezone.utc)
    duration = PENDING_TOTP_DURATION if totp_pending else session_duration_for(client_type, remember)

    db_session = SessionModel(
        session_id=hash_token(token),
        user_id=user.id,
        expires_at=now + duration,
        ip_address=ip,
        user_agent=ua_string,
        totp_verified=not totp_pending,
        auth_method=method,
        device_info=device_for_request(request)["label"],
        location=ip,
        client_type=client_type,
        remember=remember,
        last_seen_at=now,
        last_ip=ip,
        approved_by=approved_by,
        pending_enrollment=enroll,
        reauth_at=None if (totp_pending or approved_by) else now,
    )
    db.add(db_session)
    db.commit()
    background_tasks.add_task(update_session_location, db_session.id, ip)
    if not totp_pending:
        record_event(request, user.id, "signin", method, approved_by)

    _hand_out(
        request, response, db_session, token,
        int(duration.total_seconds()) if totp_pending else cookie_lifetime(db_session),
    )
    return db_session


def complete_totp(
    db: DBSession,
    request: Request,
    response: Response,
    db_session: SessionModel,
    *,
    grant_reauth: bool = True,
) -> None:
    """Promotes a half-signed-in password session to a full session and rotates its token.
    `grant_reauth=False` is used for initial TOTP enrollment on password-only accounts so a
    first-time enrollment never grants free step-up privileges."""
    now = datetime.now(timezone.utc)
    db_session.totp_verified = True
    db_session.pending_enrollment = False
    db_session.reauth_at = now if grant_reauth else None
    db_session.expires_at = now + session_duration_for(db_session.client_type, db_session.remember)
    detail = "con código de verificación" if grant_reauth else "verificación en dos pasos configurada"
    record_event(request, db_session.user_id, "signin", "password", detail)
    rotate_token(db, request, response, db_session)


def session_json(s: SessionModel, current_token: str | None = None) -> dict:
    """Everything worth knowing about a session, for the person it belongs to (never its token)."""
    device = describe_device(s.user_agent, s.client_type, _platform_of(s))
    if s.kind:
        device = {**device, "detected_kind": device.get("kind"), "kind": s.kind}
    return {
        "id": s.id,
        "created_at": iso(s.created_at),
        "expires_at": iso(s.expires_at),
        "last_seen_at": iso(s.last_seen_at or s.created_at),
        "ip_address": s.ip_address,
        "last_ip": s.last_ip or s.ip_address,
        "device_info": s.device_info,
        "device": device,
        "user_agent": s.user_agent,
        "location": s.location,
        "auth_method": s.auth_method,
        "client_type": s.client_type,
        "remember": s.remember or s.client_type == "native",
        "approved_by": s.approved_by,
        "name": s.name,
        "current": current_token is not None and s.session_id == hash_token(current_token),
    }


def _platform_of(s: SessionModel) -> str | None:
    if s.client_type != "native":
        return None
    label = s.device_info or ""
    if label.startswith("tpcloud en"):
        return "cli"
    if label.endswith("Linux"):
        return "linux"
    return "macos" if label.endswith("Mac") else "ios" if label.endswith("iPhone") else None
