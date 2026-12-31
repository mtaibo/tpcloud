import json
import os
import socket
import time
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlmodel import Session as DBSession, select, func

from database import get_session
from dependencies import require_admin, require_recent_admin
from models import LoginEvent, PasskeyCredential, Session as SessionModel, User
from security import hash_password, validate_new_password
from sessions import session_json
from config import BUILD, VERSION
from utils import iso, record_event, say

router = APIRouter(prefix="/auth/admin")


class CreateUserBody(BaseModel):
    email: str = ""
    display_name: str = ""
    password: str = ""


@router.get("/users")
def list_users(
    admin: User = Depends(require_admin),
    session: DBSession = Depends(get_session),
):
    users = session.exec(select(User)).all()
    now = datetime.now(timezone.utc)
    result = []
    for u in users:
        passkey_count = session.exec(
            select(func.count()).where(PasskeyCredential.user_id == u.id)
        ).one()
        session_count = session.exec(
            select(func.count()).where(
                SessionModel.user_id == u.id,
                SessionModel.expires_at > now,
            )
        ).one()
        result.append({
            "id": u.id,
            "email": u.email,
            "display_name": u.display_name,
            "is_admin": u.is_admin,
            "has_password": u.password_hash is not None,
            "totp_enabled": u.totp_secret is not None,
            "created_at": iso(u.created_at),
            "passkey_count": passkey_count,
            "active_session_count": session_count,
        })
    return result


@router.post("/users")
def create_user(
    body: CreateUserBody,
    request: Request,
    admin: User = Depends(require_recent_admin),
    session: DBSession = Depends(get_session),
):
    email = body.email.strip().lower()
    display_name = body.display_name.strip()

    if not email:
        raise HTTPException(status_code=400, detail=say(admin, "An email is required", "Email requerido"))
    password = validate_new_password(body.password, admin)
    if not display_name:
        display_name = email.split("@")[0]

    existing = session.exec(select(User).where(User.email == email)).first()
    if existing:
        raise HTTPException(status_code=409, detail=say(admin, "There's already a user with that email", "Ya existe un usuario con ese email"))

    password_hash = hash_password(password)
    new_user = User(
        email=email,
        display_name=display_name,
        password_hash=password_hash,
        is_admin=False,
    )
    session.add(new_user)
    session.commit()
    session.refresh(new_user)
    record_event(request, admin.id, "admin_user_created", None, email)

    return {
        "id": new_user.id,
        "email": new_user.email,
        "display_name": new_user.display_name,
        "is_admin": new_user.is_admin,
    }


@router.patch("/users/{user_id}")
def toggle_admin(
    user_id: int,
    request: Request,
    admin: User = Depends(require_recent_admin),
    session: DBSession = Depends(get_session),
):
    if user_id == admin.id:
        raise HTTPException(status_code=400, detail=say(admin, "You can't change your own role", "No puedes cambiar tu propio rol"))
    user = session.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail=say(admin, "User not found", "Usuario no encontrado"))
    user.is_admin = not user.is_admin
    session.add(user)
    session.commit()
    record_event(request, admin.id, "admin_role_changed", None, f"{user.email}: admin={user.is_admin}")
    return {"id": user.id, "is_admin": user.is_admin}


@router.delete("/users/{user_id}")
def delete_user(
    user_id: int,
    request: Request,
    admin: User = Depends(require_recent_admin),
    session: DBSession = Depends(get_session),
):
    if user_id == admin.id:
        raise HTTPException(status_code=400, detail=say(admin, "You can't delete yourself", "No puedes eliminarte a ti mismo"))
    user = session.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail=say(admin, "User not found", "Usuario no encontrado"))
    deleted_email = user.email

    for p in session.exec(select(PasskeyCredential).where(PasskeyCredential.user_id == user_id)).all():
        session.delete(p)
    for s in session.exec(select(SessionModel).where(SessionModel.user_id == user_id)).all():
        session.delete(s)
    for e in session.exec(select(LoginEvent).where(LoginEvent.user_id == user_id)).all():
        session.delete(e)
    session.delete(user)
    session.commit()
    record_event(request, admin.id, "admin_user_deleted", None, deleted_email)
    return {"status": "eliminado"}


@router.get("/sessions")
def list_sessions(
    admin: User = Depends(require_admin),
    session: DBSession = Depends(get_session),
):
    now = datetime.now(timezone.utc)
    sessions = session.exec(
        select(SessionModel).where(SessionModel.expires_at > now, SessionModel.totp_verified == True)  # noqa: E712
    ).all()
    result = []
    for s in sessions:
        user = session.get(User, s.user_id)
        result.append({
            **session_json(s),
            "user_id": s.user_id,
            "user_email": user.email if user else "—",
            "user_display_name": user.display_name if user else "—",
        })
    result.sort(key=lambda s: s["last_seen_at"] or "", reverse=True)
    return result


@router.delete("/sessions/{session_row_id}")
def revoke_session(
    session_row_id: int,
    request: Request,
    admin: User = Depends(require_recent_admin),
    session: DBSession = Depends(get_session),
):
    db_session = session.get(SessionModel, session_row_id)
    if not db_session:
        raise HTTPException(status_code=404, detail=say(admin, "Session not found", "Sesión no encontrada"))
    target_user_id = db_session.user_id
    target_device = db_session.device_info
    target_method = db_session.auth_method
    session.delete(db_session)
    session.commit()
    record_event(request, target_user_id, "revoked", target_method, f"Revocada por admin ({target_device})")
    return {"status": "revocada"}


# ── The host: its version, a newer one, and updating it from an app (`tpcloud` does the work) ──

_STATE_DIR = os.environ.get("TPCLOUD_STATE_DIR", "")
_UPDATING = {"checking", "downloading", "installing"}


def _read_json(name: str) -> dict | None:
    try:
        with open(os.path.join(_STATE_DIR, "run", name)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _newer(a: str, b: str) -> bool:
    def parts(v: str) -> list[int]:
        return [int(p) if p.isdigit() else 0 for p in v.split(".")]
    return parts(a) > parts(b)


def _module_updates(latest: dict) -> list[dict]:
    """The external modules with something newer (a release, or their folder's files), as the host
    last saw them. What it saw before one was updated or removed is history: only those still on
    that version count."""
    here = {m.get("name"): m.get("version") for m in _read_json("modules.json") or [] if isinstance(m, dict)}
    return [
        {k: m.get(k, "") for k in ("name", "title", "version", "build", "latest")}
        for m in latest.get("modules") or []
        if isinstance(m, dict) and here.get(m.get("name")) == m.get("version")
    ]


def _folder_modules(latest: dict) -> list[dict]:
    """The external modules the host installs from a folder of its own, with their repository: a
    computer that has its checkout can bring a newer one (`tpcloud update`, client/checkouts.rs)."""
    here = {m.get("name"): m.get("version") for m in _read_json("modules.json") or [] if isinstance(m, dict)}
    return [
        {k: m.get(k, "") for k in ("name", "title", "version", "repo", "folder")}
        for m in latest.get("folder_modules") or []
        if isinstance(m, dict) and here.get(m.get("name")) == m.get("version")
    ]


def _request(name: str) -> None:
    requests = os.path.join(_STATE_DIR, "requests")
    if not _STATE_DIR or not os.path.isdir(requests):
        raise HTTPException(status_code=501, detail="This server can't be updated from here (it isn't run by the tpcloud command).")
    with open(os.path.join(requests, name), "w"):
        pass


@router.get("/host")
def host(admin: User = Depends(require_admin)):
    """This server's version, the newest TPCloud the host found, and how an update is going."""
    latest = _read_json("latest.json") or {}
    update = _read_json("update.json")
    version = VERSION
    newest = latest.get("version")
    # The daily look may predate an update (it said 0.5.0 on a host already running 0.5.3):
    # what's running is never older than the newest.
    if version and (not newest or _newer(version, newest)):
        newest = version
    # Running the version it was installing: it's done (a version before 0.4.1 didn't say so).
    # Not with a local build here (the release replacing it can have its same number), nor while the
    # version before is still seeing whether this one works (cli/src/rollback.rs).
    if update and not BUILD and not update.get("checking") and update.get("state") == "installing" and update.get("detail") == version:
        update = {**update, "state": "done"}
    # A finished update that's already running is history, not news.
    if update and update.get("state") == "done" and update.get("detail") == version and time.time() - update.get("at", 0) > 600:
        update = None
    return {
        "version": version,
        "latest": newest,
        "checked": latest.get("checked"),
        # A local build gives way to the release with its own number (cli/src/update.rs, `wants`).
        "available": bool(latest.get("version") and version and (_newer(newest, version) or (BUILD and latest["version"] == version))),
        "build": BUILD,
        # Its external modules with something newer; the list being there says this host can update
        # them (POST /host/update?modules=true).
        "modules": _module_updates(latest),
        "folder_modules": _folder_modules(latest),
        "has_modules": bool(_read_json("modules.json")),
        "update": update,
        "can_update": bool(_STATE_DIR and os.path.isdir(os.path.join(_STATE_DIR, "requests"))),
        "can_manage": bool(_STATE_DIR and os.path.exists(_control_socket())),
    }


@router.post("/host/check")
def host_check(admin: User = Depends(require_admin)):
    """Look for a newer TPCloud now (the host checks once a day by itself)."""
    _request("check")
    return {"status": "checking"}


@router.post("/host/update")
def host_update(request: Request, modules: bool = False, admin: User = Depends(require_recent_admin)):
    """Update the host to the newest TPCloud: it downloads it, checks it against GitHub's checksum
    and installs it, restarting in a few seconds. With `modules`, its external modules too: only
    the installed ones, each from the repository the host has for it (nothing is named here)."""
    update = _read_json("update.json") or {}
    if update.get("state") in _UPDATING and time.time() - update.get("at", 0) < 900:
        raise HTTPException(status_code=409, detail="It's updating already.")
    _request("update-all" if modules else "update")
    record_event(request, admin.id, "admin_host_update")
    return {"status": "starting"}


# ── Managing the host: its state and settings, through the supervisor's control socket ──
#
# Auth runs as the unprivileged `tpcloud` user and can't change the host itself: it passes an
# admin's request to the supervisor (root) over run/control.sock, which checks and applies it with
# the same engine as the setup.

def _control_socket() -> str:
    return os.path.join(_STATE_DIR, "run", "control.sock")


def _control(op: str, timeout: float = 30, **fields) -> dict:
    if not _STATE_DIR or not os.path.exists(_control_socket()):
        raise HTTPException(status_code=501, detail="This server can't be managed from here (it isn't run by the tpcloud command).")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(_control_socket())
            s.sendall((json.dumps({"op": op, **fields}) + "\n").encode())
            data = b""
            while not data.endswith(b"\n"):
                chunk = s.recv(65536)
                if not chunk:
                    break
                data += chunk
    except OSError as e:
        raise HTTPException(status_code=503, detail=f"The host didn't answer ({e}).")
    try:
        answer = json.loads(data)
    except ValueError:
        raise HTTPException(status_code=502, detail="The host's answer couldn't be read.")
    if "error" in answer:
        raise HTTPException(status_code=400, detail=answer["error"])
    return answer


@router.get("/host/overview")
def host_overview(admin: User = Depends(require_admin)):
    """Everything about the host at a glance: addresses, processes, space, backups, version."""
    return _control("overview")


@router.get("/host/settings")
def host_settings(admin: User = Depends(require_admin)):
    """The host's settings as the setup's answers, and what the machine is like."""
    return _control("settings")


@router.post("/host/settings/check")
def host_settings_check(answers: dict, admin: User = Depends(require_admin)):
    """What's wrong with these settings, field by field (empty: they can be applied)."""
    return _control("check", answers=answers)


@router.post("/host/settings/apply")
def host_settings_apply(answers: dict, request: Request, admin: User = Depends(require_recent_admin)):
    """Applies the settings; the host restarts with them at the end (follow /settings/progress)."""
    result = _control("apply", answers=answers)
    record_event(request, admin.id, "admin_host_settings_apply")
    return result


@router.get("/host/settings/progress")
def host_settings_progress(admin: User = Depends(require_admin)):
    return _control("progress")


@router.post("/host/backup")
def host_backup(admin: User = Depends(require_recent_admin)):
    """A backup of TPCloud's own data now (into the backups folder). Like an update, it changes the
    host (a full disk, a restart): only for whoever proved who they are a moment ago."""
    return _control("backup")


@router.post("/host/renew-ca")
def host_renew_ca(request: Request, admin: User = Depends(require_recent_admin)):
    """A new certificate authority for the names at home, limited to local names; the host
    restarts with it (follow /settings/progress)."""
    result = _control("renew_ca")
    record_event(request, admin.id, "admin_host_renew_ca")
    return result
