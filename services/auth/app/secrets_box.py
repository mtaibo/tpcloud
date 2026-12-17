"""Two-step verification secrets, encrypted at rest.

The key is a file of its own (TPCLOUD_TOTP_KEY_FILE, `<state>/keys/totp.key` on a host), never in the
database's folder: a copy of the database alone (a backup, a stolen disk image of that folder) has
no usable secrets. Backups keep the key apart from the dated copies (cli/src/backup.rs). Made here the
first time, readable by auth only.

Losing the key only means setting up two-step verification again: passkeys still work, and
`sudo tpcloud users reset-totp <email>` on the server clears an account's, which then sets it up at
its next password sign-in.
"""

import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

PREFIX = "fernet:"
_fernet: Fernet | None = None


def _key_file() -> Path:
    """The host's key (set by `tpcloud` for auth and its scripts). Without one (Docker), beside the
    database: never wherever the process happens to run, which would make a second key."""
    if os.environ.get("TPCLOUD_TOTP_KEY_FILE"):
        return Path(os.environ["TPCLOUD_TOTP_KEY_FILE"])
    url = os.environ.get("DATABASE_URL", "sqlite:///tpauth.db")
    db = Path(url.removeprefix("sqlite:///")) if url.startswith("sqlite:///") else Path("tpauth.db")
    return db.resolve().parent / "totp.key"


def _load() -> Fernet:
    global _fernet
    if _fernet is None:
        path = _key_file()
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                # Exclusive create, owner-only from the first byte.
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as f:
                    f.write(Fernet.generate_key())
            except FileExistsError:
                pass
        _fernet = Fernet(path.read_bytes().strip())
    return _fernet


def seal(secret: str) -> str:
    return PREFIX + _load().encrypt(secret.encode()).decode()


def unseal(stored: str | None) -> str | None:
    """The secret itself. A value from before encryption is returned as it is (init_db encrypts
    those); one this key can't open gives None, so no code is accepted for it."""
    if not stored:
        return None
    if not stored.startswith(PREFIX):
        return stored
    try:
        return _load().decrypt(stored[len(PREFIX):].encode()).decode()
    except InvalidToken:
        print("A two-step verification secret can't be opened with this server's key (restored without its key?)", flush=True)
        return None


def is_sealed(stored: str | None) -> bool:
    return bool(stored) and stored.startswith(PREFIX)
