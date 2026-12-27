"""The machines and their last report. The live state is in memory; the disk (often a Pi's SD card)
gets a machine's report at most once a minute, and at once when it says goodbye."""

import hashlib
import json
import os
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

TOKEN_PREFIX = "tpm_"
SAVE_EVERY = 60
# After a goodbye, a report already on its way doesn't bring the machine back.
BYE_HOLDS = 5


@dataclass
class Machine:
    id: str
    name: str
    token_hash: str
    created: float
    report: dict = field(default_factory=dict)
    seen: float | None = None
    bye: str | None = None
    bye_at: float | None = None
    saved: float = 0


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Machines:
    def __init__(self, folder: Path):
        folder.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(folder / "machines.db", check_same_thread=False, isolation_level=None)
        os.chmod(folder / "machines.db", 0o600)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS machines (id TEXT PRIMARY KEY, name TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE,"
            " created REAL NOT NULL, created_by TEXT NOT NULL, report TEXT NOT NULL DEFAULT '{}', seen REAL, bye TEXT, bye_at REAL)"
        )
        rows = self._db.execute("SELECT id, name, token_hash, created, report, seen, bye, bye_at FROM machines").fetchall()
        self._all = {r[0]: Machine(r[0], r[1], r[2], r[3], json.loads(r[4]), r[5], r[6], r[7]) for r in rows}

    def list(self) -> list[Machine]:
        with self._lock:
            return sorted(self._all.values(), key=lambda m: m.created)

    def get(self, machine_id: str) -> Machine | None:
        return self._all.get(machine_id)

    def add(self, name: str, by: str) -> tuple[Machine, str]:
        token = TOKEN_PREFIX + secrets.token_urlsafe(32)
        m = Machine(secrets.token_hex(8), name, hash_token(token), time.time())
        with self._lock:
            self._db.execute(
                "INSERT INTO machines (id, name, token_hash, created, created_by) VALUES (?, ?, ?, ?, ?)",
                (m.id, m.name, m.token_hash, m.created, by),
            )
            self._all[m.id] = m
        return m, token

    def rename(self, m: Machine, name: str) -> None:
        with self._lock:
            self._db.execute("UPDATE machines SET name = ? WHERE id = ?", (name, m.id))
            m.name = name

    def remove(self, m: Machine) -> None:
        with self._lock:
            self._db.execute("DELETE FROM machines WHERE id = ?", (m.id,))
            self._all.pop(m.id, None)

    def by_token(self, token: str) -> Machine | None:
        if not token.startswith(TOKEN_PREFIX):
            return None
        wanted = hash_token(token)
        with self._lock:
            return next((m for m in self._all.values() if secrets.compare_digest(m.token_hash, wanted)), None)

    def reported(self, m: Machine, report: dict) -> None:
        now = time.time()
        with self._lock:
            if m.bye_at and now - m.bye_at < BYE_HOLDS:
                return
            back = m.bye is not None
            m.report, m.seen, m.bye, m.bye_at = report, now, None, None
            if back or now - m.saved >= SAVE_EVERY:
                self._save(m)

    def left(self, m: Machine, reason: str) -> None:
        with self._lock:
            m.bye, m.bye_at = reason, time.time()
            self._save(m)

    def save_all(self) -> None:
        with self._lock:
            for m in self._all.values():
                self._save(m)

    def _save(self, m: Machine) -> None:
        self._db.execute(
            "UPDATE machines SET report = ?, seen = ?, bye = ?, bye_at = ? WHERE id = ?",
            (json.dumps(m.report), m.seen, m.bye, m.bye_at, m.id),
        )
        m.saved = time.time()
