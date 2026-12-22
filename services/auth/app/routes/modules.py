"""External modules (cli/src/modules.rs): their cards for the dashboard and the apps, and the list
of accounts a module reads to give each person a user of its own (Jellyfin's, say).

The supervisor writes both files on every start: the cards (public: title, icon, path) and the
modules' keys (readable by auth's group only). A module asks for the accounts straight on
127.0.0.1 with its key; the gateway strips that header from anything coming from outside."""

import hmac
import json
import os

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlmodel import Session as DBSession, select

from database import get_session
from dependencies import require_internal_loopback
from models import User

router = APIRouter(prefix="/auth/modules")

CARDS_FILE = os.environ.get("TPCLOUD_EXTERNAL_MODULES_FILE", "")
KEYS_FILE = os.environ.get("TPCLOUD_MODULE_KEYS_FILE", "")
_CARD_FIELDS = ("name", "title", "description", "icon", "tint", "version", "path", "admin")


def _read_json(path: str):
    if not path:
        return None
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def external_modules(is_admin: bool = True) -> list[dict]:
    """The installed modules with a page, as the dashboard shows them (admin-only ones only to admins)."""
    cards = _read_json(CARDS_FILE)
    if not isinstance(cards, list):
        return []
    out = []
    for card in cards:
        if not isinstance(card, dict) or not isinstance(card.get("name"), str):
            continue
        if card.get("admin") and not is_admin:
            continue
        out.append({k: card.get(k) for k in _CARD_FIELDS})
    return out


def _module_for_key(key: str) -> str | None:
    keys = _read_json(KEYS_FILE)
    if not key or not isinstance(keys, dict):
        return None
    found = None
    for name, expected in keys.items():
        # Every key compared, in constant time, whatever matched first.
        if isinstance(expected, str) and expected and hmac.compare_digest(expected.encode(), key.encode()):
            found = name
    return found


@router.get("/users", dependencies=[Depends(require_internal_loopback)])
def users(request: Request, session: DBSession = Depends(get_session)):
    """Every account, for a module that keeps users of its own in step with TPCloud's."""
    module = _module_for_key(request.headers.get("x-tpcloud-module-key", ""))
    if not module:
        raise HTTPException(status_code=404)
    people = session.exec(select(User).order_by(User.id)).all()
    return {
        "module": module,
        "users": [
            {"id": u.id, "email": u.email, "display_name": u.display_name, "is_admin": u.is_admin, "language": u.language}
            for u in people
        ],
    }
