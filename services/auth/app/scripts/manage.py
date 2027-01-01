"""Accounts from the server itself, for the `tpcloud` command: whoever can run it here already owns
the server, so no session is involved.

    python scripts/manage.py list                       one JSON object per line
    NEW_PASSWORD=... python scripts/manage.py add <email> [--admin]
    python scripts/manage.py reset-totp <email>     two-step verification set up again at next sign-in
    python scripts/manage.py unlock <email>         its password and codes work again (lockout.py)
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sqlmodel import Session as DBSession, select
from database import engine, init_db
from models import User
import lockout
from security import MAX_PASSWORD_BYTES, MIN_PASSWORD_LENGTH, hash_password


def list_users() -> None:
    with DBSession(engine) as session:
        for user in session.exec(select(User).order_by(User.id)).all():
            print(json.dumps({
                "email": user.email,
                "name": user.display_name,
                "admin": bool(user.is_admin),
                "totp": user.totp_secret is not None,
                "locked_until": lockout.status(user)["locked_until"],
            }))


def add_user(email: str, admin: bool) -> None:
    email = email.strip().lower()
    password = os.environ.get("NEW_PASSWORD", "")
    if "@" not in email:
        sys.exit("That doesn't look like an email.")
    if len(password) < MIN_PASSWORD_LENGTH:
        sys.exit(f"The password needs {MIN_PASSWORD_LENGTH} characters or more.")
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        sys.exit(f"The password can be at most {MAX_PASSWORD_BYTES} bytes long.")
    with DBSession(engine) as session:
        if session.exec(select(User).where(User.email == email)).first():
            sys.exit(f"{email} already has an account.")
        session.add(User(
            email=email,
            display_name=email.split("@")[0],
            password_hash=hash_password(password),
            is_admin=admin,
        ))
        session.commit()
    print(f"{email} can sign in now{' (admin)' if admin else ''}.")


def reset_totp(email: str) -> None:
    email = email.strip().lower()
    with DBSession(engine) as session:
        user = session.exec(select(User).where(User.email == email)).first()
        if not user:
            sys.exit(f"There's no account {email}")
        user.totp_secret = None
        session.add(user)
        # Whoever is signed in keeps going; a password sign-in now sets up a new code first.
        session.commit()
        print(f"Two-step verification removed from {email}: it's set up again at the next password sign-in")


def unlock(email: str) -> None:
    email = email.strip().lower()
    with DBSession(engine) as session:
        user = session.exec(select(User).where(User.email == email)).first()
        if not user:
            sys.exit(f"There's no account {email}")
        was = lockout.status(user)["locked_until"]
        lockout.unlock(session, user)
    print(f"{email}: its password and codes work again" + ("" if was else " (it wasn't locked)"))


if __name__ == "__main__":
    init_db()
    args = sys.argv[1:]
    if args[:1] == ["list"]:
        list_users()
    elif args[:1] == ["add"] and len(args) >= 2:
        add_user(args[1], "--admin" in args[2:])
    elif args[:1] == ["reset-totp"] and len(args) == 2:
        reset_totp(args[1])
    elif args[:1] == ["unlock"] and len(args) == 2:
        unlock(args[1])
    else:
        sys.exit(__doc__)
